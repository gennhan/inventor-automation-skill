"""Autodesk Inventor iProperties, Parameters/Equations, TCVN metadata, and Configuration/ModelStates management.

1-to-1 enterprise port of ``sw_document_data.py`` adapted to Autodesk Inventor
(2021-2027, Major 25-31):
- Standard iProperty sets verified via OLE/COM FormatIDs:
  * ``Inventor Summary Information`` (``{F29F85E0-4FF9-1068-AB91-08002B27B3D9}``)
  * ``Inventor Document Summary Information`` (``{D5CDD502-2E9C-101B-9397-08002B2CF9AE}``)
  * ``Design Tracking Properties`` (``{32853F0F-3444-11D1-9E93-0060B03C1CA6}``)
  * ``Inventor User Defined Properties`` (``{D5CDD505-2E9C-101B-9397-08002B2CF9AE}``)
- Vietnam TCVN / company drawing template metadata helpers feeding title blocks directly.
- Full ``UserParameters`` and ``ModelParameters`` read/create/update/delete with strict
  MMGS <-> database unit conversion (``cm <-> mm``, ``rad <-> deg``) and verified TypeLib
  ``UserParameters.AddByExpression(Name, Expression, UnitsSpecifier)`` argument order.
- Version-gated ``ModelStates`` (``Major >= 26``, Inventor 2022+) with safe ``Major 25``
  (Inventor 2021) fallback to ``RepresentationsManager`` (Design View & Level of Detail)
  and structured ``capability_gap()`` diagnostics — never crashing with ``AttributeError``.
"""

from __future__ import annotations

import datetime
import math
from collections.abc import Mapping, Sequence
from typing import Any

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
    from inv_enums import (
        HealthStatusEnum,
        ParameterTypeEnum,
        PROPERTY_SET_DESIGN_TRACKING_FMTID,
        PROPERTY_SET_DESIGN_TRACKING_NAME,
        PROPERTY_SET_DOC_SUMMARY_FMTID,
        PROPERTY_SET_DOC_SUMMARY_NAME,
        PROPERTY_SET_FORMAT_IDS,
        PROPERTY_SET_NAMES_BY_FMTID,
        PROPERTY_SET_SUMMARY_FMTID,
        PROPERTY_SET_SUMMARY_NAME,
        PROPERTY_SET_USER_DEFINED_FMTID,
        PROPERTY_SET_USER_DEFINED_NAME,
        UnitsTypeEnum,
        health_status_name,
        parameter_type_name,
        tolerance_type_name,
    )
    from core.capability import capability_gap, get_capability_status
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
    from .inv_enums import (  # type: ignore[no-redef]
        HealthStatusEnum,
        ParameterTypeEnum,
        PROPERTY_SET_DESIGN_TRACKING_FMTID,
        PROPERTY_SET_DESIGN_TRACKING_NAME,
        PROPERTY_SET_DOC_SUMMARY_FMTID,
        PROPERTY_SET_DOC_SUMMARY_NAME,
        PROPERTY_SET_FORMAT_IDS,
        PROPERTY_SET_NAMES_BY_FMTID,
        PROPERTY_SET_SUMMARY_FMTID,
        PROPERTY_SET_SUMMARY_NAME,
        PROPERTY_SET_USER_DEFINED_FMTID,
        PROPERTY_SET_USER_DEFINED_NAME,
        UnitsTypeEnum,
        health_status_name,
        parameter_type_name,
        tolerance_type_name,
    )
    from .core.capability import capability_gap, get_capability_status  # type: ignore[no-redef]


# Canonical alias map for standard Inventor iProperty Sets
PROPERTY_SET_ALIASES: dict[str, str] = {
    "summary": PROPERTY_SET_SUMMARY_NAME,
    "summary_information": PROPERTY_SET_SUMMARY_NAME,
    "inventor summary information": PROPERTY_SET_SUMMARY_NAME,
    PROPERTY_SET_SUMMARY_FMTID.lower(): PROPERTY_SET_SUMMARY_NAME,
    "doc_summary": PROPERTY_SET_DOC_SUMMARY_NAME,
    "document_summary": PROPERTY_SET_DOC_SUMMARY_NAME,
    "inventor document summary information": PROPERTY_SET_DOC_SUMMARY_NAME,
    PROPERTY_SET_DOC_SUMMARY_FMTID.lower(): PROPERTY_SET_DOC_SUMMARY_NAME,
    "design_tracking": PROPERTY_SET_DESIGN_TRACKING_NAME,
    "design tracking": PROPERTY_SET_DESIGN_TRACKING_NAME,
    "design tracking properties": PROPERTY_SET_DESIGN_TRACKING_NAME,
    "project": PROPERTY_SET_DESIGN_TRACKING_NAME,
    PROPERTY_SET_DESIGN_TRACKING_FMTID.lower(): PROPERTY_SET_DESIGN_TRACKING_NAME,
    "custom": PROPERTY_SET_USER_DEFINED_NAME,
    "user_defined": PROPERTY_SET_USER_DEFINED_NAME,
    "user defined": PROPERTY_SET_USER_DEFINED_NAME,
    "inventor user defined properties": PROPERTY_SET_USER_DEFINED_NAME,
    PROPERTY_SET_USER_DEFINED_FMTID.lower(): PROPERTY_SET_USER_DEFINED_NAME,
}

# Standard Inventor iProperty routing map (property name -> owning PropertySet name)
STANDARD_IPROPERTY_SET_MAP: dict[str, str] = {
    # Inventor Summary Information
    "Title": PROPERTY_SET_SUMMARY_NAME,
    "Subject": PROPERTY_SET_SUMMARY_NAME,
    "Author": PROPERTY_SET_SUMMARY_NAME,
    "Keywords": PROPERTY_SET_SUMMARY_NAME,
    "Comments": PROPERTY_SET_SUMMARY_NAME,
    "Last Saved By": PROPERTY_SET_SUMMARY_NAME,
    "Revision Number": PROPERTY_SET_SUMMARY_NAME,
    # Inventor Document Summary Information
    "Category": PROPERTY_SET_DOC_SUMMARY_NAME,
    "Manager": PROPERTY_SET_DOC_SUMMARY_NAME,
    "Company": PROPERTY_SET_DOC_SUMMARY_NAME,
    # Design Tracking Properties
    "Part Number": PROPERTY_SET_DESIGN_TRACKING_NAME,
    "Project": PROPERTY_SET_DESIGN_TRACKING_NAME,
    "Cost Center": PROPERTY_SET_DESIGN_TRACKING_NAME,
    "Checked By": PROPERTY_SET_DESIGN_TRACKING_NAME,
    "Date Checked": PROPERTY_SET_DESIGN_TRACKING_NAME,
    "Engr Approved By": PROPERTY_SET_DESIGN_TRACKING_NAME,
    "Engr Date Approved": PROPERTY_SET_DESIGN_TRACKING_NAME,
    "Description": PROPERTY_SET_DESIGN_TRACKING_NAME,
    "Designer": PROPERTY_SET_DESIGN_TRACKING_NAME,
    "Engineer": PROPERTY_SET_DESIGN_TRACKING_NAME,
    "Authority": PROPERTY_SET_DESIGN_TRACKING_NAME,
    "Material": PROPERTY_SET_DESIGN_TRACKING_NAME,
    "Stock Number": PROPERTY_SET_DESIGN_TRACKING_NAME,
    "Vendor": PROPERTY_SET_DESIGN_TRACKING_NAME,
    "Catalog Web Link": PROPERTY_SET_DESIGN_TRACKING_NAME,
    "Standard": PROPERTY_SET_DESIGN_TRACKING_NAME,
    "Manufacturer": PROPERTY_SET_DESIGN_TRACKING_NAME,
    "Part Property Revision Id": PROPERTY_SET_DESIGN_TRACKING_NAME,
}

_STANDARD_IPROPERTY_CI: dict[str, tuple[str, str]] = {
    name.lower(): (name, set_name) for name, set_name in STANDARD_IPROPERTY_SET_MAP.items()
}

# Vietnam TCVN / company drawing title-block convenience aliases
TCVN_FIELD_ALIASES: dict[str, tuple[str, str]] = {
    "part_number": ("Part Number", PROPERTY_SET_DESIGN_TRACKING_NAME),
    "part number": ("Part Number", PROPERTY_SET_DESIGN_TRACKING_NAME),
    "drawing_no": ("DrawingNo", PROPERTY_SET_USER_DEFINED_NAME),
    "drawingno": ("DrawingNo", PROPERTY_SET_USER_DEFINED_NAME),
    "title": ("Title", PROPERTY_SET_SUMMARY_NAME),
    "subject": ("Subject", PROPERTY_SET_SUMMARY_NAME),
    "description": ("Description", PROPERTY_SET_DESIGN_TRACKING_NAME),
    "designer": ("Designer", PROPERTY_SET_DESIGN_TRACKING_NAME),
    "author": ("Author", PROPERTY_SET_SUMMARY_NAME),
    "material": ("Material", PROPERTY_SET_DESIGN_TRACKING_NAME),
    "general_tolerance": ("GeneralTolerance", PROPERTY_SET_USER_DEFINED_NAME),
    "generaltolerance": ("GeneralTolerance", PROPERTY_SET_USER_DEFINED_NAME),
    "surface_roughness": ("SurfaceRoughness", PROPERTY_SET_USER_DEFINED_NAME),
    "surfaceroughness": ("SurfaceRoughness", PROPERTY_SET_USER_DEFINED_NAME),
    "standard": ("Standard", PROPERTY_SET_DESIGN_TRACKING_NAME),
    "revision_number": ("Revision Number", PROPERTY_SET_SUMMARY_NAME),
    "revision number": ("Revision Number", PROPERTY_SET_SUMMARY_NAME),
    "revision": ("Revision Number", PROPERTY_SET_SUMMARY_NAME),
    "project": ("Project", PROPERTY_SET_DESIGN_TRACKING_NAME),
    "company": ("Company", PROPERTY_SET_DOC_SUMMARY_NAME),
    "checked_by": ("Checked By", PROPERTY_SET_DESIGN_TRACKING_NAME),
    "approved_by": ("Engr Approved By", PROPERTY_SET_DESIGN_TRACKING_NAME),
    "heat_treatment": ("HeatTreatment", PROPERTY_SET_USER_DEFINED_NAME),
    "surface_finish": ("SurfaceFinish", PROPERTY_SET_USER_DEFINED_NAME),
}

PROPERTY_TYPES = frozenset({"auto", "text", "number", "double", "yes_no", "date"})

_UNIT_SPEC_MAP: dict[str, tuple[int, str]] = {
    "mm": (int(UnitsTypeEnum.kMillimeterLengthUnits), "length"),
    "cm": (int(UnitsTypeEnum.kCentimeterLengthUnits), "length"),
    "m": (int(UnitsTypeEnum.kMeterLengthUnits), "length"),
    "in": (int(UnitsTypeEnum.kInchLengthUnits), "length"),
    "deg": (int(UnitsTypeEnum.kDegreeAngleUnits), "angle"),
    "rad": (int(UnitsTypeEnum.kRadianAngleUnits), "angle"),
    "ul": (int(UnitsTypeEnum.kUnitlessUnits), "unitless"),
    "unitless": (int(UnitsTypeEnum.kUnitlessUnits), "unitless"),
    "kg": (int(UnitsTypeEnum.kKilogramMassUnits), "mass"),
    "g": (int(UnitsTypeEnum.kGramMassUnits), "mass"),
    "text": (int(UnitsTypeEnum.kTextUnits), "text"),
    "str": (int(UnitsTypeEnum.kTextUnits), "text"),
    "bool": (int(UnitsTypeEnum.kBooleanUnits), "boolean"),
    "boolean": (int(UnitsTypeEnum.kBooleanUnits), "boolean"),
}

_LENGTH_UNIT_LABELS = frozenset({"mm", "cm", "m", "in", "ft", "um", "micron", "mil"})
_ANGLE_UNIT_LABELS = frozenset({"deg", "rad", "grad", "degree", "radian"})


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


def _serialize_value(value: Any) -> Any:
    """Convert COM/datetime values to JSON-safe Python primitives."""
    if isinstance(value, (datetime.datetime, datetime.date)):
        return value.isoformat()
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def _coerce_property_value(raw_value: Any, property_type: str = "auto") -> Any:
    """Coerce a property value according to explicit or inferred type."""
    ptype = str(property_type or "auto").strip().lower()
    if ptype not in PROPERTY_TYPES:
        raise ValueError(
            f"Unsupported property_type '{property_type}'. Expected one of: {sorted(PROPERTY_TYPES)}."
        )

    if ptype == "auto":
        if isinstance(raw_value, (bool, int, float, datetime.datetime, datetime.date)):
            return raw_value
        return str(raw_value)

    if ptype == "text":
        return str(raw_value)

    if ptype == "number":
        if isinstance(raw_value, bool):
            return int(raw_value)
        return int(float(raw_value))

    if ptype == "double":
        val = float(raw_value)
        if not math.isfinite(val):
            raise ValueError(f"Double property value must be finite; got {raw_value!r}")
        return val

    if ptype == "yes_no":
        if isinstance(raw_value, bool):
            return raw_value
        text = str(raw_value).strip().lower()
        if text in {"1", "true", "yes", "y", "on"}:
            return True
        if text in {"0", "false", "no", "n", "off"}:
            return False
        raise ValueError(f"Cannot convert {raw_value!r} to boolean (yes_no).")

    if ptype == "date":
        if isinstance(raw_value, datetime.datetime):
            return raw_value
        if isinstance(raw_value, datetime.date):
            return datetime.datetime(raw_value.year, raw_value.month, raw_value.day)
        return datetime.datetime.fromisoformat(str(raw_value).strip())

    return str(raw_value)


def _save_doc_if_requested(doc: Any, app: Any, save: bool) -> bool:
    if not save:
        return True
    try:
        if app is not None:
            with silent_operation(app):
                doc.Save()
        else:
            doc.Save()
        return True
    except Exception:
        return False


def _update_doc(doc: Any) -> bool:
    update2 = getattr(doc, "Update2", None)
    if callable(update2):
        res = update2(True)
        return True if res is None else bool(res)
    update1 = getattr(doc, "Update", None)
    if callable(update1):
        update1()
        return True
    return True


# ---------------------------------------------------------------------------
# 1. iProperties (PropertySets / PropertySet / Property)
# ---------------------------------------------------------------------------


def _canonical_set_name(property_set: str) -> str:
    raw = str(property_set or "").strip()
    if not raw:
        return PROPERTY_SET_USER_DEFINED_NAME
    return PROPERTY_SET_ALIASES.get(raw.lower(), raw)


def _get_property_set(doc: Any, set_name_or_alias: str) -> tuple[Any, str, str]:
    """Resolve an Inventor ``PropertySet`` by display name, alias, or FormatID (InternalName)."""
    prop_sets = getattr(doc, "PropertySets", None)
    if prop_sets is None:
        raise RuntimeError("Document does not expose PropertySets.")

    canonical = _canonical_set_name(set_name_or_alias)
    target_fmtid = PROPERTY_SET_FORMAT_IDS.get(canonical, "").upper()

    # Try direct Item() lookup by canonical name or FormatID
    item_fn = getattr(prop_sets, "Item", None)
    if callable(item_fn):
        for key in (canonical, target_fmtid, set_name_or_alias):
            if not key:
                continue
            try:
                ps = item_fn(key)
                if ps is not None:
                    actual_name = str(getattr(ps, "Name", canonical) or canonical)
                    internal = str(getattr(ps, "InternalName", target_fmtid) or target_fmtid)
                    return ps, actual_name, internal
            except Exception:
                continue

    # Fallback: 1-based scan across PropertySets
    for _idx, ps in iter_com_collection(prop_sets):
        ps_name = str(getattr(ps, "Name", "") or "")
        ps_display = str(getattr(ps, "DisplayName", "") or "")
        ps_internal = str(getattr(ps, "InternalName", "") or "")
        if (
            ps_name.lower() == canonical.lower()
            or ps_display.lower() == canonical.lower()
            or (target_fmtid and ps_internal.upper() == target_fmtid)
        ):
            resolved_name = ps_name or PROPERTY_SET_NAMES_BY_FMTID.get(ps_internal.upper(), canonical)
            return ps, resolved_name, ps_internal

    raise LookupError(f"PropertySet '{set_name_or_alias}' not found on document.")


_SUMMARY_INFO_PROP_IDS: dict[str, int] = {
    "title": 2,
    "subject": 3,
    "author": 4,
    "keywords": 5,
    "comments": 6,
    "last saved by": 8,
    "revision number": 9,
}

_DESIGN_TRACKING_PROP_IDS: dict[str, int] = {
    "part number": 5,
    "project": 7,
    "material": 20,
    "description": 29,
    "stock number": 55,
}


def _find_property_in_set(prop_set: Any, prop_name: str) -> Any | None:
    """Find a Property inside a PropertySet (Item(name), 1-based scan, then ItemByPropId fallback)."""
    item_fn = getattr(prop_set, "Item", None)
    if callable(item_fn):
        try:
            prop = item_fn(prop_name)
            if prop is not None:
                return prop
        except Exception:
            pass

    target_lower = prop_name.lower()
    for _idx, prop in iter_com_collection(prop_set):
        pname = str(getattr(prop, "Name", "") or "")
        pdisp = str(getattr(prop, "DisplayName", "") or "")
        if pname.lower() == target_lower or pdisp.lower() == target_lower:
            return prop

    ps_name = str(getattr(prop_set, "Name", "") or "").lower()
    ps_internal = str(getattr(prop_set, "InternalName", "") or "").upper()
    prop_id: int | None = None
    if ps_name == PROPERTY_SET_SUMMARY_NAME.lower() or ps_internal == PROPERTY_SET_SUMMARY_FMTID:
        prop_id = _SUMMARY_INFO_PROP_IDS.get(target_lower)
    elif (
        ps_name == PROPERTY_SET_DESIGN_TRACKING_NAME.lower()
        or ps_internal == PROPERTY_SET_DESIGN_TRACKING_FMTID
    ):
        prop_id = _DESIGN_TRACKING_PROP_IDS.get(target_lower)

    if prop_id is not None:
        by_id_fn = getattr(prop_set, "ItemByPropId", None)
        if callable(by_id_fn):
            try:
                prop = by_id_fn(prop_id)
                if prop is not None:
                    return prop
            except Exception:
                pass
    return None


def _route_property_target(
    prop_name: str,
    property_set: str | None = None,
) -> tuple[str, str]:
    """Determine ``(resolved_property_name, target_property_set_name)``."""
    cleaned = str(prop_name or "").strip()
    if not cleaned:
        raise ValueError("Property name cannot be empty.")

    if property_set is not None and str(property_set).strip():
        return cleaned, _canonical_set_name(property_set)

    lowered = cleaned.lower()
    if lowered in _STANDARD_IPROPERTY_CI:
        return _STANDARD_IPROPERTY_CI[lowered]
    if lowered in TCVN_FIELD_ALIASES:
        return TCVN_FIELD_ALIASES[lowered]
    return cleaned, PROPERTY_SET_USER_DEFINED_NAME


def read_property(
    doc: Any,
    name: str,
    *,
    property_set: str | None = None,
) -> dict[str, Any]:
    """Read a single Inventor iProperty by name (auto-routing standard sets or custom)."""
    resolved_name, target_set_name = _route_property_target(name, property_set=property_set)
    try:
        ps, actual_set_name, internal_name = _get_property_set(doc, target_set_name)
    except LookupError as exc:
        return {
            "name": resolved_name,
            "requested_name": name,
            "property_set": target_set_name,
            "internal_name": PROPERTY_SET_FORMAT_IDS.get(target_set_name, ""),
            "exists": False,
            "value": None,
            "expression": None,
            "value_type": None,
            "error": str(exc),
        }

    prop = _find_property_in_set(ps, resolved_name)
    if prop is None:
        return {
            "name": resolved_name,
            "requested_name": name,
            "property_set": actual_set_name,
            "internal_name": internal_name,
            "exists": False,
            "value": None,
            "expression": None,
            "value_type": None,
        }

    raw_val = getattr(prop, "Value", None)
    expr = None
    try:
        expr = getattr(prop, "Expression", None)
    except Exception:
        expr = None

    return {
        "name": str(getattr(prop, "Name", resolved_name) or resolved_name),
        "requested_name": name,
        "property_set": actual_set_name,
        "internal_name": internal_name,
        "exists": True,
        "value": _serialize_value(raw_val),
        "expression": str(expr) if expr is not None else None,
        "value_type": type(raw_val).__name__ if raw_val is not None else "NoneType",
    }


def read_all_properties(
    doc: Any,
    *,
    property_sets: Sequence[str] | None = None,
    include_empty: bool = False,
) -> dict[str, Any]:
    """Read iProperties across all (or selected) Inventor PropertySets plus a TCVN summary."""
    prop_sets_col = getattr(doc, "PropertySets", None)
    if prop_sets_col is None:
        return {"ok": False, "property_sets": {}, "tcvn_summary": {}, "error": "Document does not expose PropertySets."}

    filter_canonical = (
        {_canonical_set_name(s).lower() for s in property_sets} if property_sets else None
    )
    sets_out: dict[str, dict[str, Any]] = {}
    flat_ci: dict[str, Any] = {}

    for _s_idx, ps in iter_com_collection(prop_sets_col):
        ps_name = str(getattr(ps, "Name", "") or "")
        ps_internal = str(getattr(ps, "InternalName", "") or "")
        canonical = ps_name or PROPERTY_SET_NAMES_BY_FMTID.get(ps_internal.upper(), f"PropertySet_{_s_idx}")
        if filter_canonical is not None and canonical.lower() not in filter_canonical:
            continue

        props_dict: dict[str, Any] = {}
        for _p_idx, prop in iter_com_collection(ps):
            pname = str(getattr(prop, "Name", "") or "")
            if not pname:
                continue
            try:
                raw_val = getattr(prop, "Value", None)
            except Exception:
                raw_val = None
            val = _serialize_value(raw_val)
            if not include_empty and (val is None or val == ""):
                continue
            props_dict[pname] = val
            flat_ci[pname.lower()] = val

        sets_out[canonical] = {
            "internal_name": ps_internal,
            "count": len(props_dict),
            "properties": props_dict,
        }

    tcvn_fields = (
        "Part Number",
        "DrawingNo",
        "Title",
        "Subject",
        "Description",
        "Designer",
        "Author",
        "Material",
        "GeneralTolerance",
        "SurfaceRoughness",
        "Standard",
        "Revision Number",
        "Project",
        "Company",
        "Checked By",
        "Engr Approved By",
    )
    tcvn_summary = {
        field: flat_ci.get(field.lower())
        for field in tcvn_fields
        if field.lower() in flat_ci
    }

    return {
        "ok": True,
        "document_name": str(getattr(doc, "DisplayName", "") or ""),
        "property_sets": sets_out,
        "tcvn_summary": tcvn_summary,
    }


def _values_match(expected: Any, actual: Any) -> bool:
    if expected == actual:
        return True
    if isinstance(expected, (int, float)) and not isinstance(expected, bool):
        try:
            return abs(float(expected) - float(actual)) <= 1e-6
        except (TypeError, ValueError):
            return False
    return str(expected) == str(actual)


def set_properties(
    doc: Any,
    properties: Mapping[str, Any],
    *,
    app: Any = None,
    property_set: str | None = None,
    property_type: str = "auto",
    save: bool = False,
) -> dict[str, Any]:
    """Write iProperties across standard or User Defined sets with mandatory readback verification.

    Uses verified Inventor COM signature ``PropertySet.Add(PropValue, Name)`` (value FIRST,
    name SECOND) when creating new entries in ``Inventor User Defined Properties``.
    """
    if not properties:
        raise ValueError("properties mapping cannot be empty.")
    ptype = str(property_type or "auto").strip().lower()
    if ptype not in PROPERTY_TYPES:
        raise ValueError(
            f"Unsupported property_type '{property_type}'. Expected one of: {sorted(PROPERTY_TYPES)}."
        )

    results: list[dict[str, Any]] = []

    def _apply() -> None:
        for raw_name, raw_value in properties.items():
            resolved_name, target_set_name = _route_property_target(
                str(raw_name), property_set=property_set
            )
            typed_value = _coerce_property_value(raw_value, ptype)
            ps, actual_set_name, _internal = _get_property_set(doc, target_set_name)

            existing = _find_property_in_set(ps, resolved_name)
            action = "updated"
            error_msg: str | None = None
            try:
                if existing is not None:
                    existing.Value = typed_value
                else:
                    if actual_set_name != PROPERTY_SET_USER_DEFINED_NAME:
                        raise RuntimeError(
                            f"Property '{resolved_name}' does not exist in standard set '{actual_set_name}'; "
                            f"new custom properties must be added to '{PROPERTY_SET_USER_DEFINED_NAME}'."
                        )
                    # Verified TypeLib signature: PropertySet.Add(PropValue, Name[, PropId])
                    ps.Add(typed_value, resolved_name)
                    action = "created"
            except Exception as exc:
                action = "failed"
                error_msg = str(exc)

            readback = read_property(doc, resolved_name, property_set=actual_set_name)
            expected_serial = _serialize_value(typed_value)
            verified = (
                error_msg is None
                and bool(readback.get("exists"))
                and _values_match(expected_serial, readback.get("value"))
            )
            entry: dict[str, Any] = {
                "name": resolved_name,
                "requested_name": str(raw_name),
                "property_set": actual_set_name,
                "action": action,
                "requested": expected_serial,
                "verified": verified,
                "readback": readback,
            }
            if error_msg is not None:
                entry["error"] = error_msg
            results.append(entry)

    if app is not None and getattr(app, "TransactionManager", None) is not None:
        with inventor_transaction(app, doc, "Set iProperties"):
            _apply()
    else:
        _apply()

    all_verified = all(item["verified"] for item in results)
    save_success = _save_doc_if_requested(doc, app, save) if (save and all_verified) else (not save)
    success = all_verified and save_success
    return {
        "ok": success,
        "success": success,
        "property_type": ptype,
        "properties": results,
        "save_requested": bool(save),
        "save_success": save_success,
    }


set_custom_properties = set_properties


def delete_property(
    doc: Any,
    name: str,
    *,
    app: Any = None,
    property_set: str = PROPERTY_SET_USER_DEFINED_NAME,
) -> dict[str, Any]:
    """Delete a custom iProperty from ``Inventor User Defined Properties`` with readback verification."""
    cleaned = str(name or "").strip()
    if not cleaned:
        raise ValueError("Property name cannot be empty.")

    target_set_name = _canonical_set_name(property_set)
    ps, actual_set_name, _internal = _get_property_set(doc, target_set_name)
    prop = _find_property_in_set(ps, cleaned)
    if prop is None:
        raise LookupError(f"Property '{cleaned}' not found in '{actual_set_name}'.")

    def _do_delete() -> None:
        prop.Delete()

    if app is not None and getattr(app, "TransactionManager", None) is not None:
        with inventor_transaction(app, doc, f"Delete iProperty: {cleaned}"):
            _do_delete()
    else:
        _do_delete()

    readback = read_property(doc, cleaned, property_set=actual_set_name)
    deleted = not bool(readback.get("exists"))
    return {
        "ok": deleted,
        "success": deleted,
        "name": cleaned,
        "property_set": actual_set_name,
        "deleted": deleted,
    }


def set_tcvn_metadata(
    doc: Any,
    *,
    app: Any = None,
    part_number: str | None = None,
    drawing_no: str | None = None,
    title: str | None = None,
    subject: str | None = None,
    description: str | None = None,
    designer: str | None = None,
    author: str | None = None,
    material: str | None = None,
    general_tolerance: str | None = None,
    surface_roughness: str | None = None,
    standard: str | None = None,
    revision_number: str | None = None,
    project: str | None = None,
    company: str | None = None,
    checked_by: str | None = None,
    approved_by: str | None = None,
    extra_custom: Mapping[str, Any] | None = None,
    save: bool = False,
) -> dict[str, Any]:
    """Populate standardized Vietnam TCVN / company drawing title-block iProperties with readback."""
    payload: dict[str, Any] = {}
    effective_subject = subject
    if effective_subject is None and title is not None:
        try:
            summary_ps, _actual, _internal = _get_property_set(doc, PROPERTY_SET_SUMMARY_NAME)
            if _find_property_in_set(summary_ps, "Subject") is not None:
                effective_subject = title
        except LookupError:
            pass
    field_map = {
        "Part Number": part_number,
        "DrawingNo": drawing_no,
        "Title": title,
        "Subject": effective_subject,
        "Description": description,
        "Designer": designer,
        "Author": author,
        "Material": material,
        "GeneralTolerance": general_tolerance,
        "SurfaceRoughness": surface_roughness,
        "Standard": standard,
        "Revision Number": revision_number,
        "Project": project,
        "Company": company,
        "Checked By": checked_by,
        "Engr Approved By": approved_by,
    }
    for key, val in field_map.items():
        if val is not None:
            payload[key] = val
    if extra_custom:
        for k, v in extra_custom.items():
            payload[str(k)] = v

    if not payload:
        raise ValueError("Provide at least one TCVN metadata field to set.")

    return set_properties(doc, payload, app=app, property_set=None, property_type="auto", save=save)


# ---------------------------------------------------------------------------
# 2. Parameters / Equations (UserParameters + ModelParameters)
# ---------------------------------------------------------------------------


def _normalize_parameter_value(raw_value: Any, units_str: str) -> tuple[Any, str]:
    """Convert raw Inventor COM Parameter.Value (database units) into MMGS display units."""
    u = str(units_str or "").strip().lower()
    if isinstance(raw_value, (bool, str)) or raw_value is None:
        return raw_value, (u or ("bool" if isinstance(raw_value, bool) else "text"))

    try:
        num = float(raw_value)
    except (TypeError, ValueError):
        return str(raw_value), u or "text"

    if u in _LENGTH_UNIT_LABELS:
        return _round(cm_to_mm(num), 6), "mm"
    if u in _ANGLE_UNIT_LABELS:
        return _round(rad_to_deg(num), 6), "deg"
    return _round(num, 6), (u or "ul")


def _extract_tolerance_metadata(param: Any, units_str: str) -> dict[str, Any] | None:
    tol = getattr(param, "Tolerance", None)
    if tol is None:
        return None
    try:
        ttype = int(getattr(tol, "ToleranceType", 31233))
    except Exception:
        return None

    u = str(units_str or "").strip().lower()
    is_length = u in _LENGTH_UNIT_LABELS
    is_angle = u in _ANGLE_UNIT_LABELS

    def _conv(raw: Any) -> float | None:
        if raw is None:
            return None
        try:
            val = float(raw)
        except (TypeError, ValueError):
            return None
        if not math.isfinite(val):
            return None
        if is_length:
            return _round(cm_to_mm(val), 6)
        if is_angle:
            return _round(rad_to_deg(val), 6)
        return _round(val, 6)

    return {
        "tolerance_type_code": ttype,
        "tolerance_type": tolerance_type_name(ttype),
        "upper": _conv(getattr(tol, "Upper", None)),
        "lower": _conv(getattr(tol, "Lower", None)),
        "units": "mm" if is_length else ("deg" if is_angle else (u or "ul")),
        "hole_tolerance": str(getattr(tol, "HoleTolerance", "") or ""),
        "shaft_tolerance": str(getattr(tol, "ShaftTolerance", "") or ""),
    }


def _describe_parameter(param: Any, *, include_tolerance: bool = True) -> dict[str, Any]:
    name = str(getattr(param, "Name", "") or "")
    ptype_raw = getattr(param, "ParameterType", int(ParameterTypeEnum.kModelParameter))
    try:
        ptype_code = int(ptype_raw)
    except (TypeError, ValueError):
        ptype_code = int(ParameterTypeEnum.kModelParameter)

    units_str = str(getattr(param, "Units", "") or "")
    expr = str(getattr(param, "Expression", "") or "")
    raw_val = getattr(param, "Value", None)
    value_mmgs, value_units = _normalize_parameter_value(raw_val, units_str)

    health_raw = getattr(param, "HealthStatus", int(HealthStatusEnum.kUpToDateHealth))
    try:
        health_code = int(health_raw)
    except (TypeError, ValueError):
        health_code = int(HealthStatusEnum.kUnknownHealth)

    entry: dict[str, Any] = {
        "name": name,
        "parameter_type_code": ptype_code,
        "parameter_type": parameter_type_name(ptype_code),
        "expression": expr,
        "value": value_mmgs,
        "value_units": value_units,
        "document_units": units_str,
        "comment": str(getattr(param, "Comment", "") or ""),
        "is_key": bool(getattr(param, "IsKey", False)),
        "exposed_as_property": bool(getattr(param, "ExposedAsProperty", False)),
        "in_use": bool(getattr(param, "InUse", False)),
        "health_status": health_status_name(health_code),
    }
    if include_tolerance:
        entry["tolerance"] = _extract_tolerance_metadata(param, units_str)
    return entry


def _find_parameter(params_col: Any, name: str) -> Any | None:
    cleaned = str(name or "").strip()
    if not cleaned:
        return None
    item_fn = getattr(params_col, "Item", None)
    if callable(item_fn):
        try:
            p = item_fn(cleaned)
            if p is not None:
                return p
        except Exception:
            pass

    matches: list[Any] = []
    lowered = cleaned.lower()
    for _idx, p in iter_com_collection(params_col):
        pname = str(getattr(p, "Name", "") or "")
        if pname == cleaned:
            return p
        if pname.lower() == lowered:
            matches.append(p)
    if len(matches) > 1:
        raise RuntimeError(f"Case-insensitive parameter match is ambiguous for '{cleaned}'.")
    return matches[0] if matches else None


def list_parameters(
    doc: Any,
    *,
    parameter_type: str = "all",
    include_tolerance: bool = True,
) -> dict[str, Any]:
    """List UserParameters, ModelParameters, ReferenceParameters, or all Parameters in MMGS."""
    comp_def = getattr(doc, "ComponentDefinition", None)
    if comp_def is None:
        return {"ok": False, "parameters": [], "count": 0, "error": "Document has no ComponentDefinition."}

    params = getattr(comp_def, "Parameters", None)
    if params is None:
        return {"ok": False, "parameters": [], "count": 0, "error": "ComponentDefinition has no Parameters."}

    filter_key = str(parameter_type or "all").strip().lower()
    if filter_key == "user":
        col = getattr(params, "UserParameters", None) or params
    elif filter_key == "model":
        col = getattr(params, "ModelParameters", None) or params
    elif filter_key == "reference":
        col = getattr(params, "ReferenceParameters", None) or params
    elif filter_key == "all":
        col = params
    else:
        raise ValueError(
            f"Unsupported parameter_type '{parameter_type}'. Expected one of: all, user, model, reference."
        )

    out: list[dict[str, Any]] = []
    for _idx, param in iter_com_collection(col):
        desc = _describe_parameter(param, include_tolerance=include_tolerance)
        if filter_key != "all" and col is params and desc["parameter_type"] != filter_key:
            continue
        out.append(desc)

    return {
        "ok": True,
        "document_name": str(getattr(doc, "DisplayName", "") or ""),
        "filter": filter_key,
        "count": len(out),
        "parameters": out,
    }


def set_parameter(
    doc: Any,
    name: str,
    *,
    value: Any = None,
    expression: str | None = None,
    units: str = "mm",
    app: Any = None,
    create_if_missing: bool = True,
    comment: str | None = None,
    is_key: bool | None = None,
    exposed_as_property: bool | None = None,
    update: bool = True,
    save: bool = False,
) -> dict[str, Any]:
    """Create or update an Inventor UserParameter/ModelParameter, run Update2(True), and verify readback."""
    cleaned = str(name or "").strip()
    if not cleaned:
        raise ValueError("Parameter name cannot be empty.")
    if value is None and (expression is None or not str(expression).strip()):
        raise ValueError("Provide either value or a non-empty expression.")

    unit_key = str(units or "mm").strip().lower()
    if unit_key not in _UNIT_SPEC_MAP:
        raise ValueError(
            f"Unsupported units '{units}'. Expected one of: {sorted(_UNIT_SPEC_MAP)}."
        )
    unit_enum, unit_kind = _UNIT_SPEC_MAP[unit_key]

    comp_def = getattr(doc, "ComponentDefinition", None)
    if comp_def is None:
        raise RuntimeError("Document does not expose ComponentDefinition.")
    params = getattr(comp_def, "Parameters", None)
    if params is None:
        raise RuntimeError("ComponentDefinition does not expose Parameters.")

    existing = _find_parameter(params, cleaned)
    before = _describe_parameter(existing) if existing is not None else None

    if existing is None and not create_if_missing:
        raise LookupError(f"Parameter '{cleaned}' not found and create_if_missing=False.")

    # Prepare expression and database-unit value
    resolved_expr: str | None = str(expression).strip() if expression is not None else None
    db_value: Any = value
    if value is not None:
        if unit_kind == "length":
            num = float(value)
            if not math.isfinite(num):
                raise ValueError(f"Parameter '{cleaned}' value must be finite; got {value!r}")
            db_value = mm_to_cm(num) if unit_key == "mm" else (num if unit_key == "cm" else num * 100.0 if unit_key == "m" else num * 2.54)
            if resolved_expr is None:
                resolved_expr = f"{num} {unit_key}"
        elif unit_kind == "angle":
            num = float(value)
            if not math.isfinite(num):
                raise ValueError(f"Parameter '{cleaned}' value must be finite; got {value!r}")
            db_value = deg_to_rad(num) if unit_key == "deg" else num
            if resolved_expr is None:
                resolved_expr = f"{num} {unit_key}"
        elif unit_kind in {"unitless", "mass"}:
            num = float(value)
            if not math.isfinite(num):
                raise ValueError(f"Parameter '{cleaned}' value must be finite; got {value!r}")
            db_value = num / 1000.0 if unit_key == "g" else num
            if resolved_expr is None:
                resolved_expr = f"{num} {unit_key}" if unit_kind == "mass" else f"{num}"
        elif unit_kind == "boolean":
            db_value = bool(value)
        else:
            db_value = str(value)

    action = "updated" if existing is not None else "created"
    target_param_holder: list[Any] = [existing]

    def _apply() -> None:
        param = target_param_holder[0]
        if param is None:
            user_params = getattr(params, "UserParameters", None)
            if user_params is None:
                raise RuntimeError("Parameters.UserParameters is unavailable.")
            # Verified TypeLib order: AddByExpression(Name, Expression, UnitsSpecifier)
            #                         AddByValue(Name, Value, UnitsSpecifier)
            if resolved_expr is not None and unit_kind not in {"text", "boolean"}:
                param = user_params.AddByExpression(cleaned, resolved_expr, unit_enum)
            else:
                param = user_params.AddByValue(cleaned, db_value, unit_enum)
            target_param_holder[0] = param
        else:
            if resolved_expr is not None and unit_kind not in {"text", "boolean"}:
                param.Expression = resolved_expr
            else:
                param.Value = db_value

        if comment is not None:
            param.Comment = str(comment)
        if is_key is not None:
            param.IsKey = bool(is_key)
        if exposed_as_property is not None:
            param.ExposedAsProperty = bool(exposed_as_property)

    if app is not None and getattr(app, "TransactionManager", None) is not None:
        with inventor_transaction(app, doc, f"Set Parameter: {cleaned}"):
            _apply()
    else:
        _apply()

    update_success = _update_doc(doc) if update else True
    refreshed = _find_parameter(params, cleaned) or target_param_holder[0]
    after = _describe_parameter(refreshed) if refreshed is not None else None

    health_ok = after is not None and after.get("health_status") not in {
        "in_error",
        "cannot_compute",
        "driver_lost",
        "inconsistent",
    }
    save_success = _save_doc_if_requested(doc, app, save) if (save and update_success and health_ok) else (not save)
    success = (after is not None) and update_success and health_ok and save_success

    return {
        "ok": success,
        "success": success,
        "action": action,
        "parameter": cleaned,
        "before": before,
        "after": after,
        "update_success": update_success,
        "save_requested": bool(save),
        "save_success": save_success,
    }


def update_dimension_mm(
    doc: Any,
    dimension_name: str,
    value_mm: float,
    *,
    app: Any = None,
    rebuild: bool = True,
    save: bool = False,
) -> dict[str, Any]:
    """Update an existing named length parameter/dimension in millimeters (sw_document_data parity)."""
    cleaned = str(dimension_name or "").strip()
    if not cleaned:
        raise ValueError("dimension_name cannot be empty.")
    if isinstance(value_mm, bool) or not isinstance(value_mm, (int, float)) or float(value_mm) <= 0.0:
        raise ValueError("value_mm must be a finite number greater than 0.")
    if not math.isfinite(float(value_mm)):
        raise ValueError("value_mm must be finite.")

    res = set_parameter(
        doc,
        cleaned,
        value=float(value_mm),
        units="mm",
        app=app,
        create_if_missing=False,
        update=rebuild,
        save=save,
    )
    return {
        "ok": res["ok"],
        "success": res["success"],
        "dimension": cleaned,
        "requested_mm": float(value_mm),
        "before_mm": res["before"]["value"] if res.get("before") else None,
        "after_mm": res["after"]["value"] if res.get("after") else None,
        "rebuild_success": res["update_success"],
        "save_requested": bool(save),
        "save_success": res["save_success"],
        "after": res.get("after"),
    }


def delete_parameter(
    doc: Any,
    name: str,
    *,
    app: Any = None,
    update: bool = True,
) -> dict[str, Any]:
    """Delete a UserParameter (refuses ModelParameters safely) and verify removal via readback."""
    cleaned = str(name or "").strip()
    if not cleaned:
        raise ValueError("Parameter name cannot be empty.")

    comp_def = getattr(doc, "ComponentDefinition", None)
    params = getattr(comp_def, "Parameters", None) if comp_def is not None else None
    if params is None:
        raise RuntimeError("Document does not expose ComponentDefinition.Parameters.")

    param = _find_parameter(params, cleaned)
    if param is None:
        raise LookupError(f"Parameter '{cleaned}' not found.")

    ptype = int(getattr(param, "ParameterType", int(ParameterTypeEnum.kModelParameter)))
    if ptype != int(ParameterTypeEnum.kUserParameter):
        raise ValueError(
            f"Refusing to delete non-user parameter '{cleaned}' ({parameter_type_name(ptype)}); "
            "only UserParameters may be deleted directly."
        )

    def _do_delete() -> None:
        param.Delete()

    if app is not None and getattr(app, "TransactionManager", None) is not None:
        with inventor_transaction(app, doc, f"Delete UserParameter: {cleaned}"):
            _do_delete()
    else:
        _do_delete()

    update_success = _update_doc(doc) if update else True
    still_exists = _find_parameter(params, cleaned) is not None
    success = (not still_exists) and update_success
    return {
        "ok": success,
        "success": success,
        "parameter": cleaned,
        "deleted": not still_exists,
        "update_success": update_success,
    }


# ---------------------------------------------------------------------------
# 3. Configurations / Variants (Major 25 RepresentationsManager vs Major >= 26 ModelStates)
# ---------------------------------------------------------------------------


def _detect_inventor_major(app: Any = None, doc: Any = None) -> int | None:
    for candidate_app in (app, getattr(doc, "Parent", None)):
        if candidate_app is None:
            continue
        sw_ver = getattr(candidate_app, "SoftwareVersion", None)
        if sw_ver is not None:
            major = getattr(sw_ver, "Major", None)
            if major is not None:
                try:
                    return int(major)
                except (TypeError, ValueError):
                    pass
    return None


def _has_model_states_api(comp_def: Any, major: int | None) -> bool:
    if major is not None and major < 26:
        return False
    return getattr(comp_def, "ModelStates", None) is not None


def _resolve_name_ci(names: Sequence[str], requested: str) -> str | None:
    matches = [str(n) for n in names if str(n).casefold() == requested.casefold()]
    if len(matches) > 1:
        raise RuntimeError(f"Case-insensitive match is not unique for '{requested}'.")
    return matches[0] if matches else None


def _read_rep_collection(rep_mgr: Any, collection_attr: str, active_attr: str) -> tuple[list[str], str]:
    names: list[str] = []
    col = getattr(rep_mgr, collection_attr, None)
    if col is not None:
        for _idx, item in iter_com_collection(col):
            names.append(str(getattr(item, "Name", "") or ""))
    active_obj = getattr(rep_mgr, active_attr, None)
    active_name = str(getattr(active_obj, "Name", "") or "") if active_obj is not None else ""
    return names, active_name


def inspect_configurations(doc: Any, *, app: Any = None) -> dict[str, Any]:
    """List ModelStates (Major >= 26) or RepresentationsManager views (Major 25 safe fallback).

    Never crashes with AttributeError on Inventor 2021 (Major 25) where ``ModelStates``
    does not exist in the TypeLib.
    """
    comp_def = getattr(doc, "ComponentDefinition", None)
    if comp_def is None:
        return {
            "ok": False,
            "status": "blocked",
            "configurations": [],
            "active_configuration": "",
            "error": "Document does not expose ComponentDefinition.",
        }

    major = _detect_inventor_major(app=app, doc=doc)
    cap_status = get_capability_status("model_states", major=major)
    supports_ms = _has_model_states_api(comp_def, major)

    model_states_names: list[str] = []
    active_model_state = ""
    if supports_ms:
        ms_col = getattr(comp_def, "ModelStates", None)
        if ms_col is not None:
            for _idx, ms in iter_com_collection(ms_col):
                model_states_names.append(str(getattr(ms, "Name", "") or ""))
        active_ms = getattr(comp_def, "ActiveModelState", None)
        active_model_state = str(getattr(active_ms, "Name", "") or "") if active_ms is not None else ""

    rep_mgr = getattr(comp_def, "RepresentationsManager", None)
    design_views: list[str] = []
    active_design_view = ""
    lod_names: list[str] = []
    active_lod = ""
    if rep_mgr is not None:
        design_views, active_design_view = _read_rep_collection(
            rep_mgr, "DesignViewRepresentations", "ActiveDesignViewRepresentation"
        )
        lod_names, active_lod = _read_rep_collection(
            rep_mgr, "LevelOfDetailRepresentations", "ActiveLevelOfDetailRepresentation"
        )

    if supports_ms:
        backend = "model_states"
        configs = model_states_names
        active_cfg = active_model_state
        gap = None
    else:
        backend = "representations_manager"
        configs = lod_names or design_views
        active_cfg = active_lod if lod_names else active_design_view
        gap = capability_gap(
            "model_states",
            reason=(
                f"ModelStates requires Autodesk Inventor 2022+ (Major >= 26); "
                f"detected Major={major if major is not None else '25 (API absent)'}. "
                "Using RepresentationsManager (Design View / Level of Detail) fallback."
            ),
        )

    return {
        "ok": True,
        "status": "pilot" if configs else "blocked",
        "backend": backend,
        "inventor_major": major,
        "model_states_supported": supports_ms,
        "model_states_capability": cap_status,
        "capability_gap": gap,
        "configurations": configs,
        "active_configuration": active_cfg,
        "model_states": model_states_names,
        "active_model_state": active_model_state,
        "design_views": design_views,
        "active_design_view": active_design_view,
        "level_of_details": lod_names,
        "active_level_of_detail": active_lod,
        "review_required": True,
        "limitations": [
            "Spreadsheet-driven iPart/iAssembly table authoring is not performed automatically.",
            "Dimensional, property, suppression, and geometric differences across variants require engineering review.",
        ],
    }


def _find_rep_item(collection: Any, target_name: str) -> Any | None:
    for _idx, item in iter_com_collection(collection):
        if str(getattr(item, "Name", "") or "").casefold() == target_name.casefold():
            return item
    return None


def activate_configuration(
    doc: Any,
    configuration_name: str,
    *,
    app: Any = None,
    scope: str = "auto",
    rebuild: bool = True,
    save: bool = False,
) -> dict[str, Any]:
    """Activate an existing ModelState (Major >= 26) or DesignView / LevelOfDetail (Major 25)."""
    requested = str(configuration_name or "").strip()
    if not requested:
        raise ValueError("configuration_name cannot be empty.")

    scope_key = str(scope or "auto").strip().lower()
    if scope_key not in {"auto", "model_state", "design_view", "level_of_detail"}:
        raise ValueError(
            f"Unsupported scope '{scope}'. Expected: auto, model_state, design_view, level_of_detail."
        )

    comp_def = getattr(doc, "ComponentDefinition", None)
    if comp_def is None:
        raise RuntimeError("Document does not expose ComponentDefinition.")

    major = _detect_inventor_major(app=app, doc=doc)
    supports_ms = _has_model_states_api(comp_def, major)

    if scope_key == "model_state" and not supports_ms:
        return {
            "ok": False,
            "success": False,
            "configuration": requested,
            "inventor_major": major,
            **capability_gap(
                "model_states",
                reason=(
                    f"Cannot activate ModelState '{requested}': ModelStates requires Inventor 2022+ "
                    f"(Major >= 26; detected Major={major}). Use scope='design_view' or 'level_of_detail' on Major 25."
                ),
            ),
        }

    if scope_key == "model_state" or (scope_key == "auto" and supports_ms):
        ms_col = comp_def.ModelStates
        names = [str(getattr(item, "Name", "") or "") for _i, item in iter_com_collection(ms_col)]
        resolved = _resolve_name_ci(names, requested)
        if resolved is None:
            raise LookupError(f"ModelState not found: {requested}")
        before = str(getattr(getattr(comp_def, "ActiveModelState", None), "Name", "") or "")
        target_obj = _find_rep_item(ms_col, resolved)
        if before != resolved and target_obj is not None:
            target_obj.Activate()
        after = str(getattr(getattr(comp_def, "ActiveModelState", None), "Name", "") or "")
        backend = "model_states"
    else:
        rep_mgr = getattr(comp_def, "RepresentationsManager", None)
        if rep_mgr is None:
            raise RuntimeError("ComponentDefinition does not expose RepresentationsManager.")

        # Choose LevelOfDetail or DesignView
        lod_col = getattr(rep_mgr, "LevelOfDetailRepresentations", None)
        dv_col = getattr(rep_mgr, "DesignViewRepresentations", None)

        use_lod = scope_key == "level_of_detail"
        if scope_key == "auto":
            lod_names = (
                [str(getattr(i, "Name", "") or "") for _, i in iter_com_collection(lod_col)]
                if lod_col is not None
                else []
            )
            use_lod = _resolve_name_ci(lod_names, requested) is not None

        if use_lod:
            if lod_col is None:
                raise RuntimeError("LevelOfDetailRepresentations is unavailable.")
            names, before = _read_rep_collection(
                rep_mgr, "LevelOfDetailRepresentations", "ActiveLevelOfDetailRepresentation"
            )
            resolved = _resolve_name_ci(names, requested)
            if resolved is None:
                raise LookupError(f"LevelOfDetailRepresentation not found: {requested}")
            target_obj = _find_rep_item(lod_col, resolved)
            if before != resolved and target_obj is not None:
                try:
                    target_obj.Activate(True)
                except TypeError:
                    target_obj.Activate()
            _after_names, after = _read_rep_collection(
                rep_mgr, "LevelOfDetailRepresentations", "ActiveLevelOfDetailRepresentation"
            )
            backend = "level_of_detail"
        else:
            if dv_col is None:
                raise RuntimeError("DesignViewRepresentations is unavailable.")
            names, before = _read_rep_collection(
                rep_mgr, "DesignViewRepresentations", "ActiveDesignViewRepresentation"
            )
            resolved = _resolve_name_ci(names, requested)
            if resolved is None:
                raise LookupError(f"DesignViewRepresentation not found: {requested}")
            target_obj = _find_rep_item(dv_col, resolved)
            if before != resolved and target_obj is not None:
                target_obj.Activate()
            _after_names, after = _read_rep_collection(
                rep_mgr, "DesignViewRepresentations", "ActiveDesignViewRepresentation"
            )
            backend = "design_view"

    readback_verified = after == resolved
    rebuild_success = _update_doc(doc) if (rebuild and readback_verified) else readback_verified
    save_success = (
        _save_doc_if_requested(doc, app, save)
        if (save and readback_verified and rebuild_success)
        else (not save)
    )
    success = readback_verified and rebuild_success and save_success

    return {
        "ok": success,
        "success": success,
        "backend": backend,
        "configuration": resolved,
        "requested_configuration": requested,
        "before": before,
        "after": after,
        "readback_verified": readback_verified,
        "rebuild_success": rebuild_success,
        "save_requested": bool(save),
        "save_success": save_success,
        "review_required": True,
    }


def create_configuration(
    doc: Any,
    configuration_name: str,
    *,
    app: Any = None,
    scope: str = "auto",
    if_exists: str = "reuse",
    activate: bool = True,
    rebuild: bool = True,
    save: bool = False,
) -> dict[str, Any]:
    """Create a ModelState (Major >= 26) or DesignView / LevelOfDetail (Major 25 safe fallback)."""
    requested = str(configuration_name or "").strip()
    if not requested:
        raise ValueError("configuration_name cannot be empty.")
    if if_exists not in {"reuse", "error"}:
        raise ValueError("if_exists only supports 'reuse' or 'error'.")

    scope_key = str(scope or "auto").strip().lower()
    if scope_key not in {"auto", "model_state", "design_view", "level_of_detail"}:
        raise ValueError(
            f"Unsupported scope '{scope}'. Expected: auto, model_state, design_view, level_of_detail."
        )

    comp_def = getattr(doc, "ComponentDefinition", None)
    if comp_def is None:
        raise RuntimeError("Document does not expose ComponentDefinition.")

    major = _detect_inventor_major(app=app, doc=doc)
    supports_ms = _has_model_states_api(comp_def, major)

    if scope_key == "model_state" and not supports_ms:
        return {
            "ok": False,
            "success": False,
            "configuration": requested,
            "inventor_major": major,
            **capability_gap(
                "model_states",
                reason=(
                    f"Cannot create ModelState '{requested}': ModelStates requires Inventor 2022+ "
                    f"(Major >= 26; detected Major={major}). Use scope='design_view' or 'level_of_detail' on Major 25."
                ),
            ),
        }

    if scope_key == "model_state" or (scope_key == "auto" and supports_ms):
        col = comp_def.ModelStates
        backend = "model_states"
        effective_scope = "model_state"
    else:
        rep_mgr = getattr(comp_def, "RepresentationsManager", None)
        if rep_mgr is None:
            raise RuntimeError("ComponentDefinition does not expose RepresentationsManager.")
        if scope_key == "level_of_detail":
            col = getattr(rep_mgr, "LevelOfDetailRepresentations", None)
            backend = "level_of_detail"
            effective_scope = "level_of_detail"
        else:
            col = getattr(rep_mgr, "DesignViewRepresentations", None)
            backend = "design_view"
            effective_scope = "design_view"
        if col is None:
            raise RuntimeError(f"RepresentationsManager collection for '{backend}' is unavailable.")

    before_names = [str(getattr(item, "Name", "") or "") for _i, item in iter_com_collection(col)]
    existing = _resolve_name_ci(before_names, requested)
    existed = existing is not None
    name = existing or requested
    if existed and if_exists == "error":
        raise FileExistsError(f"Configuration '{name}' already exists in {backend}.")

    if not existed:
        def _add() -> None:
            col.Add(name)

        if app is not None and getattr(app, "TransactionManager", None) is not None:
            with inventor_transaction(app, doc, f"Create {backend}: {name}"):
                _add()
        else:
            _add()

    after_names = [str(getattr(item, "Name", "") or "") for _i, item in iter_com_collection(col)]
    listed_name = _resolve_name_ci(after_names, name)
    listed = listed_name is not None
    name = listed_name or name

    activation = (
        activate_configuration(doc, name, app=app, scope=effective_scope, rebuild=rebuild, save=False)
        if (activate and listed)
        else None
    )
    if activation is not None:
        rebuild_success = bool(activation.get("rebuild_success"))
        active_verified = bool(activation.get("readback_verified"))
    else:
        rebuild_success = _update_doc(doc) if (rebuild and listed) else listed
        active_verified = True

    save_success = (
        _save_doc_if_requested(doc, app, save)
        if (save and listed and rebuild_success and active_verified)
        else (not save)
    )
    success = listed and rebuild_success and active_verified and save_success

    return {
        "ok": success,
        "success": success,
        "backend": backend,
        "configuration": name,
        "requested_configuration": requested,
        "created": not existed,
        "reused": existed,
        "listed_after_create": listed,
        "configurations_before": before_names,
        "configurations_after": after_names,
        "activation": activation,
        "save_requested": bool(save),
        "save_success": save_success,
        "review_required": True,
    }


# ---------------------------------------------------------------------------
# 4. Headless Browser DisplayName Synchronization (VBA / iLogic Ports)
# ---------------------------------------------------------------------------


def _read_text_property(doc: Any, name: str, property_set: str) -> str:
    info = read_property(doc, name, property_set=property_set)
    val = info.get("value")
    if val is None:
        return ""
    return str(val).strip()


def _deduplicate_docs(docs: Sequence[Any]) -> list[Any]:
    unique: list[Any] = []
    seen_ids: set[int] = set()
    seen_paths: set[str] = set()
    for d in docs:
        if d is None:
            continue
        obj_id = id(d)
        full_path = str(getattr(d, "FullFileName", "") or "").strip().lower()
        if obj_id in seen_ids or (full_path and full_path in seen_paths):
            continue
        seen_ids.add(obj_id)
        if full_path:
            seen_paths.add(full_path)
        unique.append(d)
    return unique


def sync_browser_display_names(
    app: Any,
    doc: Any = None,
    *,
    mode: str = "part_subject",
    rebuild: bool = False,
) -> dict[str, Any]:
    """Synchronize Inventor browser ``DisplayName`` values headlessly from model iProperties.

    Ports legacy VBA/iLogic utilities without UI dialogs:
    - ``mode="part_subject"`` (ports ``Sub Update_Browser.txt``): formats
      ``"<Part Number> (<Subject>)"`` (falling back gracefully to ``"<Part Number>"`` when
      ``Subject`` is empty) across target ``doc`` (plus its referenced documents, if any) or
      open ``app.Documents``.
    - ``mode="stock_part"`` (ports ``rules for assembly inventor.txt``): iterates
      ``AllReferencedDocuments`` on an assembly (or target ``doc`` directly when no referenced
      documents exist), sets ``DisplayName = "<Stock Number> - <Part Number>"``, and optionally
      calls ``Rebuild()`` when ``rebuild=True``.
    """
    mode_key = str(mode or "part_subject").strip().lower()
    if mode_key not in {"part_subject", "stock_part"}:
        raise ValueError(
            f"Unsupported browser display name sync mode '{mode}'. Expected 'part_subject' or 'stock_part'."
        )

    targets: list[Any] = []
    rebuild_target: Any = doc if doc is not None else getattr(app, "ActiveDocument", None)

    if mode_key == "part_subject":
        if doc is not None:
            targets.append(doc)
            all_refs = getattr(doc, "AllReferencedDocuments", None)
            if all_refs is not None and int(getattr(all_refs, "Count", 0)) > 0:
                for _idx, ref_doc in iter_com_collection(all_refs):
                    targets.append(ref_doc)
        else:
            docs_col = getattr(app, "Documents", None) if app is not None else None
            if docs_col is not None and int(getattr(docs_col, "Count", 0)) > 0:
                for _idx, open_doc in iter_com_collection(docs_col):
                    targets.append(open_doc)
            elif rebuild_target is not None:
                targets.append(rebuild_target)
        targets = _deduplicate_docs(targets)
        if not targets:
            raise RuntimeError(
                "No target or open Autodesk Inventor documents available for browser display name sync."
            )
    else:
        if rebuild_target is None:
            raise RuntimeError(
                "No target or active Autodesk Inventor document available for 'stock_part' browser sync."
            )
        all_refs = getattr(rebuild_target, "AllReferencedDocuments", None)
        if all_refs is not None and int(getattr(all_refs, "Count", 0)) > 0:
            for _idx, ref_doc in iter_com_collection(all_refs):
                targets.append(ref_doc)
            targets = _deduplicate_docs(targets)
        else:
            targets = [rebuild_target]

    entries: list[dict[str, Any]] = []
    errors: list[str] = []
    updated_count = 0
    unchanged_count = 0
    skipped_count = 0

    for target_doc in targets:
        old_name = str(getattr(target_doc, "DisplayName", "") or "")
        full_file_name = str(getattr(target_doc, "FullFileName", "") or "")
        part_number = _read_text_property(target_doc, "Part Number", PROPERTY_SET_DESIGN_TRACKING_NAME)

        if mode_key == "part_subject":
            subject = _read_text_property(target_doc, "Subject", PROPERTY_SET_SUMMARY_NAME)
            stock_number = ""
            if part_number and subject:
                new_name = f"{part_number} ({subject})"
            elif part_number:
                new_name = part_number
            elif subject:
                new_name = subject
            else:
                new_name = ""
            empty_reason = "Part Number and Subject are both empty."
        else:
            subject = ""
            stock_number = _read_text_property(
                target_doc, "Stock Number", PROPERTY_SET_DESIGN_TRACKING_NAME
            )
            if stock_number and part_number:
                new_name = f"{stock_number} - {part_number}"
            elif part_number:
                new_name = part_number
            elif stock_number:
                new_name = stock_number
            else:
                new_name = ""
            empty_reason = "Stock Number and Part Number are both empty."

        if not new_name:
            skipped_count += 1
            entries.append(
                {
                    "old_display_name": old_name,
                    "new_display_name": old_name,
                    "full_file_name": full_file_name,
                    "part_number": part_number,
                    "subject": subject if mode_key == "part_subject" else None,
                    "stock_number": stock_number if mode_key == "stock_part" else None,
                    "action": "skipped",
                    "reason": empty_reason,
                }
            )
            continue

        if old_name == new_name:
            unchanged_count += 1
            entries.append(
                {
                    "old_display_name": old_name,
                    "new_display_name": new_name,
                    "full_file_name": full_file_name,
                    "part_number": part_number,
                    "subject": subject if mode_key == "part_subject" else None,
                    "stock_number": stock_number if mode_key == "stock_part" else None,
                    "action": "unchanged",
                }
            )
            continue

        try:
            def _assign_display_name(d: Any = target_doc, val: str = new_name) -> None:
                d.DisplayName = val

            if app is not None and getattr(app, "TransactionManager", None) is not None:
                with inventor_transaction(app, target_doc, "Sync Browser DisplayName"):
                    _assign_display_name()
            else:
                _assign_display_name()

            readback_name = str(getattr(target_doc, "DisplayName", "") or "")
            updated_count += 1
            entries.append(
                {
                    "old_display_name": old_name,
                    "new_display_name": readback_name,
                    "full_file_name": full_file_name,
                    "part_number": part_number,
                    "subject": subject if mode_key == "part_subject" else None,
                    "stock_number": stock_number if mode_key == "stock_part" else None,
                    "action": "updated",
                    "verified": readback_name == new_name,
                }
            )
        except Exception as exc:
            msg = f"Failed to update DisplayName for '{old_name or full_file_name}': {exc}"
            errors.append(msg)
            entries.append(
                {
                    "old_display_name": old_name,
                    "new_display_name": old_name,
                    "full_file_name": full_file_name,
                    "action": "failed",
                    "error": str(exc),
                }
            )

    rebuild_executed = False
    if rebuild:
        rebuild_docs = [rebuild_target] if rebuild_target is not None else list(targets)
        for rdoc in _deduplicate_docs(rebuild_docs):
            try:
                rebuild_fn = getattr(rdoc, "Rebuild", None)
                if callable(rebuild_fn):
                    rebuild_fn()
                    rebuild_executed = True
                else:
                    if _update_doc(rdoc):
                        rebuild_executed = True
            except Exception as exc:
                errors.append(
                    f"Rebuild failed on '{getattr(rdoc, 'DisplayName', '')}': {exc}"
                )

    ok = len(errors) == 0
    return {
        "ok": ok,
        "status": "pass" if ok else "fail",
        "mode": mode_key,
        "processed_count": len(entries),
        "updated_count": updated_count,
        "unchanged_count": unchanged_count,
        "skipped_count": skipped_count,
        "error_count": len(errors),
        "rebuild_requested": bool(rebuild),
        "rebuild_executed": rebuild_executed,
        "documents": entries,
        "errors": errors,
    }


__all__ = [
    "PROPERTY_SET_ALIASES",
    "PROPERTY_TYPES",
    "STANDARD_IPROPERTY_SET_MAP",
    "TCVN_FIELD_ALIASES",
    "activate_configuration",
    "create_configuration",
    "delete_parameter",
    "delete_property",
    "inspect_configurations",
    "list_parameters",
    "read_all_properties",
    "read_property",
    "set_custom_properties",
    "set_parameter",
    "set_properties",
    "set_tcvn_metadata",
    "sync_browser_display_names",
    "update_dimension_mm",
]
