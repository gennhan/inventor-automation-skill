"""Autodesk Inventor Material & Appearance Library, RGB Color, and Readback Verification.

1-to-1 enterprise port of ``sw_appearance.py`` adapted to Autodesk Inventor
(2021-2027, Major 25-31):
- Enumerates ``app.AssetLibraries``, ``app.ActiveMaterialLibrary``,
  ``app.ActiveAppearanceLibrary``, and document-local ``Assets`` / ``MaterialAssets`` /
  ``AppearanceAssets`` via strict 1-based ``iter_com_collection()``.
- Safe material assignment (``PartDocument.ActiveMaterial``): copies library assets into the
  document when needed (``Asset.CopyTo(doc, True)``), performs case-insensitive / fuzzy lookup
  with graceful warning + closest suggestions when an exact material is absent (never crashing
  an entire modeling pipeline unless ``strict=True``), and reads back material name and density.
- Safe appearance/color assignment on part, solid body, selected B-Rep faces (reusing
  ``inv_edge_select``), feature, or assembly occurrence via preset library appearances OR
  custom RGB (``0..255`` / ``0..1`` / ``#RRGGBB`` / preset color names) + optional
  transparency/glossiness through ``ColorAssetValue`` & ``TransientObjects.CreateColor``.
- Verified RGB readback on every assignment.
"""

from __future__ import annotations

import difflib
import math
import re
from typing import Any, Mapping, Sequence

try:
    from inv_connect import get_com_item, inventor_transaction, iter_com_collection
    from inv_edge_select import filter_faces, iter_model_faces, select_faces
    from inv_enums import (
        AppearanceSourceTypeEnum,
        AssetTypeEnum,
        AssetValueTypeEnum,
        DocumentTypeEnum,
        appearance_source_name,
        document_type_name,
    )
    from inv_measure import _extract_material_and_density
except ImportError:
    from .inv_connect import get_com_item, inventor_transaction, iter_com_collection  # type: ignore[no-redef]
    from .inv_edge_select import filter_faces, iter_model_faces, select_faces  # type: ignore[no-redef]
    from .inv_enums import (  # type: ignore[no-redef]
        AppearanceSourceTypeEnum,
        AssetTypeEnum,
        AssetValueTypeEnum,
        DocumentTypeEnum,
        appearance_source_name,
        document_type_name,
    )
    from .inv_measure import _extract_material_and_density  # type: ignore[no-redef]


# Full 1-to-1 preset color palette from sw_appearance.py plus common mechanical finishes
PRESET_COLORS: dict[str, str] = {
    "iron_red": "#8A0E0E",
    "armor_gold": "#D99A22",
    "dark_gunmetal": "#1F2328",
    "arc_blue": "#2AA8FF",
    "black": "#050505",
    "white": "#F2F2F2",
    "silver": "#BFC4C8",
    "aqua_blue": "#4FA6A8",
    "glass_tint": "#10232E",
    "signal_red": "#E31B35",
    "light_cyan": "#9DEBFF",
    "tire_black": "#111315",
    "graphite": "#33383D",
    # Mechanical engineering finishes
    "steel_gray": "#7E8790",
    "aluminum_silver": "#D0D5DA",
    "brass_gold": "#C9A23F",
    "copper": "#B87333",
    "anodized_blue": "#1B6AC9",
    "safety_yellow": "#F2C500",
    "safety_orange": "#E85D04",
    "machined_green": "#2E7D32",
}


# ---------------------------------------------------------------------------
# Color Normalization (1-to-1 with sw_appearance.py + 0..255 Inventor native)
# ---------------------------------------------------------------------------


def rgb01(color: str | Sequence[float]) -> tuple[float, float, float]:
    """Convert preset name, ``#RRGGBB``, 0..255 RGB, or 0..1 RGB into 0..1 floats."""
    if isinstance(color, str):
        key = color.strip()
        value = PRESET_COLORS.get(key.lower(), PRESET_COLORS.get(key, key)).strip()
        match = re.fullmatch(r"#?([0-9a-fA-F]{6})", value)
        if not match:
            raise ValueError(f"Unknown color: {color!r}")
        hex_value = match.group(1)
        return tuple(int(hex_value[i : i + 2], 16) / 255.0 for i in (0, 2, 4))  # type: ignore[return-value]

    if not isinstance(color, (list, tuple)) or len(color) != 3:
        raise ValueError("RGB color must contain 3 values")

    vals = [float(v) for v in color]
    if not all(math.isfinite(v) for v in vals) or min(vals) < 0.0:
        raise ValueError(f"RGB color channels must be finite and non-negative; got {color!r}")
    if max(vals) > 1.0:
        if max(vals) > 255.0:
            raise ValueError(f"RGB 0..255 channels must be <= 255; got {color!r}")
        return (vals[0] / 255.0, vals[1] / 255.0, vals[2] / 255.0)
    return (vals[0], vals[1], vals[2])


def rgb255(color: str | Sequence[float]) -> tuple[int, int, int]:
    """Convert any supported color representation into integer RGB channels (0..255)."""
    r, g, b = rgb01(color)
    return (
        max(0, min(255, int(round(r * 255.0)))),
        max(0, min(255, int(round(g * 255.0)))),
        max(0, min(255, int(round(b * 255.0)))),
    )


def _clamp01(name: str, val: float) -> float:
    num = float(val)
    if not math.isfinite(num) or num < 0.0 or num > 1.0:
        raise ValueError(f"{name} must be between 0.0 and 1.0; got {val!r}")
    return num


# ---------------------------------------------------------------------------
# Library & Document Asset Discovery
# ---------------------------------------------------------------------------


def _asset_label(asset: Any) -> str:
    dn = getattr(asset, "DisplayName", None)
    nm = getattr(asset, "Name", None)
    return str(dn or nm or "").strip()


def _copy_asset_to_doc(asset: Any, doc: Any) -> Any:
    """Copy a library Asset into a Document (trying 2-arg ReplaceExisting=True, then 1-arg)."""
    copy_fn = getattr(asset, "CopyTo", None)
    if not callable(copy_fn):
        return asset
    try:
        return copy_fn(doc, True)
    except TypeError:
        return copy_fn(doc)


def _search_assets_collection(
    collection: Any,
    query: str,
    *,
    source_label: str,
) -> tuple[Any | None, str | None, list[str]]:
    """Search an Assets collection by exact DisplayName/Name -> case-insensitive -> substring.

    Returns ``(matched_asset, match_kind, all_names)``.
    """
    if collection is None:
        return None, None, []

    q_raw = query.strip()
    q_low = q_raw.lower()
    all_names: list[str] = []
    exact_ci: Any | None = None
    partial: Any | None = None

    for _idx, asset in iter_com_collection(collection):
        dn = str(getattr(asset, "DisplayName", "") or "").strip()
        nm = str(getattr(asset, "Name", "") or "").strip()
        label = dn or nm
        if label:
            all_names.append(label)

        if dn == q_raw or nm == q_raw:
            return asset, f"exact({source_label})", all_names
        if exact_ci is None and (dn.lower() == q_low or nm.lower() == q_low):
            exact_ci = asset
        if partial is None and (q_low in dn.lower() or q_low in nm.lower()):
            partial = asset

    if exact_ci is not None:
        return exact_ci, f"case_insensitive({source_label})", all_names
    if partial is not None:
        return partial, f"substring({source_label})", all_names
    return None, None, all_names


def _ordered_libraries(
    app: Any,
    *,
    preferred_attr: str,
    library_name: str | None = None,
) -> list[tuple[str, Any]]:
    """Return ordered ``(library_display_name, AssetLibrary)`` pairs for lookup."""
    libs: list[tuple[str, Any]] = []
    seen_ids: set[int] = set()

    def _append(lib: Any) -> None:
        if lib is None or id(lib) in seen_ids:
            return
        seen_ids.add(id(lib))
        lname = str(getattr(lib, "DisplayName", "") or getattr(lib, "InternalName", "") or "Library")
        libs.append((lname, lib))

    all_libs = getattr(app, "AssetLibraries", None) if app is not None else None
    if library_name and all_libs is not None:
        target = library_name.strip().lower()
        for _idx, lib in iter_com_collection(all_libs):
            dn = str(getattr(lib, "DisplayName", "") or "").lower()
            iname = str(getattr(lib, "InternalName", "") or "").lower()
            if target in (dn, iname) or target in dn:
                _append(lib)

    if app is not None:
        _append(getattr(app, preferred_attr, None))

    if all_libs is not None:
        for _idx, lib in iter_com_collection(all_libs):
            _append(lib)

    return libs


def list_asset_libraries(
    app: Any,
    *,
    doc: Any = None,
    include_materials: bool = True,
    include_appearances: bool = True,
    filter_keyword: str | None = None,
    limit_per_library: int = 100,
) -> dict[str, Any]:
    """List available Inventor AssetLibraries and optional document-local Material/Appearance assets."""
    kw = str(filter_keyword or "").strip().lower()
    cap = max(1, int(limit_per_library))

    def _collect_names(col: Any) -> tuple[int, list[str]]:
        if col is None:
            return 0, []
        total = 0
        matched: list[str] = []
        for _idx, asset in iter_com_collection(col):
            total += 1
            label = _asset_label(asset)
            if not label:
                continue
            if kw and kw not in label.lower():
                continue
            if len(matched) < cap:
                matched.append(label)
        return total, matched

    libraries_out: list[dict[str, Any]] = []
    active_mat_lib = getattr(app, "ActiveMaterialLibrary", None) if app is not None else None
    active_app_lib = getattr(app, "ActiveAppearanceLibrary", None) if app is not None else None
    active_mat_name = str(getattr(active_mat_lib, "DisplayName", "") or "") if active_mat_lib else None
    active_app_name = str(getattr(active_app_lib, "DisplayName", "") or "") if active_app_lib else None

    libs_col = getattr(app, "AssetLibraries", None) if app is not None else None
    if libs_col is not None:
        for idx, lib in iter_com_collection(libs_col):
            entry: dict[str, Any] = {
                "index": idx,
                "display_name": str(getattr(lib, "DisplayName", "") or ""),
                "internal_name": str(getattr(lib, "InternalName", "") or ""),
                "full_file_name": str(getattr(lib, "FullFileName", "") or ""),
                "is_read_only": bool(getattr(lib, "IsReadOnly", True)),
            }
            if include_materials:
                m_total, m_names = _collect_names(getattr(lib, "MaterialAssets", None))
                entry["material_count"] = m_total
                entry["materials"] = m_names
            if include_appearances:
                a_total, a_names = _collect_names(getattr(lib, "AppearanceAssets", None))
                entry["appearance_count"] = a_total
                entry["appearances"] = a_names
            libraries_out.append(entry)

    doc_assets: dict[str, Any] | None = None
    if doc is not None:
        doc_assets = {"document_name": str(getattr(doc, "DisplayName", "") or "")}
        if include_materials:
            m_total, m_names = _collect_names(getattr(doc, "MaterialAssets", None))
            doc_assets["material_count"] = m_total
            doc_assets["materials"] = m_names
        if include_appearances:
            a_total, a_names = _collect_names(getattr(doc, "AppearanceAssets", None))
            doc_assets["appearance_count"] = a_total
            doc_assets["appearances"] = a_names

    return {
        "ok": True,
        "active_material_library": active_mat_name,
        "active_appearance_library": active_app_name,
        "library_count": len(libraries_out),
        "libraries": libraries_out,
        "document_assets": doc_assets,
        "filter_keyword": filter_keyword or None,
    }


# ---------------------------------------------------------------------------
# Material Assignment & Readback
# ---------------------------------------------------------------------------


def get_material(doc: Any) -> dict[str, Any]:
    """Read the active material name and physical density from a PartDocument."""
    comp_def = getattr(doc, "ComponentDefinition", None)
    info = _extract_material_and_density(doc, comp_def)
    return {
        "ok": True,
        "document_name": str(getattr(doc, "DisplayName", "") or ""),
        **info,
    }


def set_material(
    app: Any,
    doc: Any,
    material_name: str,
    *,
    library_name: str | None = None,
    strict: bool = False,
) -> dict[str, Any]:
    """Safely assign a material to a PartDocument, copying from AssetLibrary if needed.

    Performs exact -> case-insensitive -> substring lookup across ``doc.MaterialAssets`` and
    ``app.AssetLibraries``. When the requested material is absent and ``strict=False`` (default),
    returns a structured warning with closest available material suggestions rather than crashing
    a multi-step modeling workflow.
    """
    requested = str(material_name or "").strip()
    if not requested:
        raise ValueError("material_name cannot be empty.")

    doc_type = int(getattr(doc, "DocumentType", int(DocumentTypeEnum.kUnknownDocumentObject)))
    if doc_type != int(DocumentTypeEnum.kPartDocumentObject):
        raise RuntimeError(
            f"Material assignment requires a PartDocument (.ipt); got {document_type_name(doc_type)} ({doc_type})."
        )

    before = get_material(doc)
    all_candidates: list[str] = []

    # 1. Search document-local MaterialAssets first
    doc_mats = getattr(doc, "MaterialAssets", None)
    found_asset, match_kind, names = _search_assets_collection(
        doc_mats, requested, source_label="document"
    )
    all_candidates.extend(names)
    from_library = False
    source_library: str | None = None

    # 2. Search AssetLibraries (explicit library_name -> ActiveMaterialLibrary -> all libraries)
    if found_asset is None:
        for lib_label, lib in _ordered_libraries(
            app, preferred_attr="ActiveMaterialLibrary", library_name=library_name
        ):
            lib_mats = getattr(lib, "MaterialAssets", None)
            cand, kind, lib_names = _search_assets_collection(
                lib_mats, requested, source_label=lib_label
            )
            all_candidates.extend(lib_names)
            if cand is not None:
                found_asset = cand
                match_kind = kind
                from_library = True
                source_library = lib_label
                break

    if found_asset is None:
        unique_names = sorted(set(all_candidates), key=str.lower)
        suggestions = difflib.get_close_matches(requested, unique_names, n=8, cutoff=0.35)
        if not suggestions:
            suggestions = unique_names[:8]
        msg = (
            f"Material '{requested}' was not found in document or loaded Inventor Material Libraries."
        )
        if strict:
            raise LookupError(f"{msg} Closest candidates: {suggestions}")
        return {
            "ok": False,
            "status": "warn",
            "material_found": False,
            "requested_material": requested,
            "warning": msg,
            "suggested_materials": suggestions,
            "current_material": before,
        }

    copied_to_document = False

    def _assign() -> None:
        nonlocal copied_to_document
        local_asset = found_asset
        if from_library:
            local_asset = _copy_asset_to_doc(found_asset, doc)
            copied_to_document = True
        doc.ActiveMaterial = local_asset

    if app is not None and getattr(app, "TransactionManager", None) is not None:
        with inventor_transaction(app, doc, f"Assign Material: {requested}"):
            _assign()
    else:
        _assign()

    # Refresh mass properties after material change
    update2 = getattr(doc, "Update2", None)
    if callable(update2):
        try:
            update2(True)
        except Exception:
            pass

    after = get_material(doc)
    expected_label = _asset_label(found_asset)
    actual_label = str(after.get("material") or "")
    verified = bool(actual_label) and actual_label.lower() == expected_label.lower()

    return {
        "ok": verified,
        "status": "pass" if verified else "warn",
        "material_found": True,
        "requested_material": requested,
        "assigned_material": actual_label,
        "match_kind": match_kind,
        "source_library": source_library,
        "copied_to_document": copied_to_document,
        "verified": verified,
        "density_kg_m3": after.get("density_kg_m3"),
        "density_g_cm3": after.get("density_g_cm3"),
        "before": before,
        "after": after,
    }


# ---------------------------------------------------------------------------
# Appearance Asset Inspection, Custom RGB Creation & Verification
# ---------------------------------------------------------------------------


def _find_color_asset_value(asset: Any) -> Any | None:
    """Locate the primary diffuse ``ColorAssetValue`` inside an Inventor Appearance ``Asset``."""
    if asset is None:
        return None
    item_fn = getattr(asset, "Item", None)
    preferred_keys = (
        "generic_diffuse",
        "metal_color",
        "metallicpaint_base_color",
        "ceramic_color",
        "plasticvinyl_color",
        "wallpaint_color",
        "glazing_transmittance_color",
        "solidglass_transmittance_color",
        "color",
    )
    if callable(item_fn):
        for key in preferred_keys:
            try:
                val = item_fn(key)
                if val is not None:
                    return val
            except Exception:
                continue

    try:
        for _idx, val in iter_com_collection(asset):
            vtype = getattr(val, "ValueType", None)
            if vtype is not None and int(vtype) == int(AssetValueTypeEnum.kAssetValueTypeColor):
                return val
    except Exception:
        pass
    return None


def _find_float_asset_value(asset: Any, keys: Sequence[str]) -> Any | None:
    if asset is None:
        return None
    item_fn = getattr(asset, "Item", None)
    if callable(item_fn):
        for key in keys:
            try:
                val = item_fn(key)
                if val is not None:
                    return val
            except Exception:
                continue
    return None


def _read_asset_rgb_info(asset: Any) -> dict[str, Any]:
    """Read display name, RGB (0..255 and 0..1), opacity, transparency, and glossiness from an Asset."""
    if asset is None:
        return {
            "appearance_name": None,
            "internal_name": None,
            "rgb_255": None,
            "rgb_01": None,
            "hex": None,
            "opacity": None,
            "transparency": None,
            "glossiness": None,
        }

    rgb_255_val: tuple[int, int, int] | None = None
    rgb_01_val: tuple[float, float, float] | None = None
    hex_val: str | None = None
    opacity_val: float | None = None

    color_av = _find_color_asset_value(asset)
    if color_av is not None:
        color_obj = getattr(color_av, "Value", None)
        if color_obj is not None:
            try:
                r = int(getattr(color_obj, "Red"))
                g = int(getattr(color_obj, "Green"))
                b = int(getattr(color_obj, "Blue"))
                rgb_255_val = (r, g, b)
                rgb_01_val = (round(r / 255.0, 6), round(g / 255.0, 6), round(b / 255.0, 6))
                hex_val = f"#{r:02X}{g:02X}{b:02X}"
            except Exception:
                pass
            try:
                op = getattr(color_obj, "Opacity", None)
                if op is not None and math.isfinite(float(op)):
                    opacity_val = round(float(op), 6)
            except Exception:
                pass

    transp_av = _find_float_asset_value(asset, ("generic_transparency", "transparency"))
    transparency_val = None
    if transp_av is not None:
        try:
            transparency_val = round(float(getattr(transp_av, "Value")), 6)
        except Exception:
            pass

    gloss_av = _find_float_asset_value(asset, ("generic_glossiness", "glossiness"))
    glossiness_val = None
    if gloss_av is not None:
        try:
            glossiness_val = round(float(getattr(gloss_av, "Value")), 6)
        except Exception:
            pass

    return {
        "appearance_name": _asset_label(asset) or None,
        "internal_name": str(getattr(asset, "Name", "") or "") or None,
        "rgb_255": list(rgb_255_val) if rgb_255_val is not None else None,
        "rgb_01": list(rgb_01_val) if rgb_01_val is not None else None,
        "hex": hex_val,
        "opacity": opacity_val,
        "transparency": transparency_val,
        "glossiness": glossiness_val,
    }


def verify_appearance(
    target_obj: Any,
    color: str | Sequence[float],
    *,
    tolerance_255: int = 3,
    tolerance_01: float = 0.015,
) -> dict[str, Any]:
    """Read back RGB color from a document, body, face, feature, or occurrence and verify."""
    expected_255 = rgb255(color)
    expected_01 = rgb01(color)

    asset = getattr(target_obj, "ActiveAppearance", None)
    if asset is None:
        asset = getattr(target_obj, "Appearance", None)

    info = _read_asset_rgb_info(asset)
    actual_255 = info["rgb_255"]
    actual_01 = info["rgb_01"]

    max_err_255: int | None = None
    max_err_01: float | None = None
    ok = False
    if actual_255 is not None and actual_01 is not None:
        max_err_255 = max(abs(a - e) for a, e in zip(actual_255, expected_255))
        max_err_01 = round(max(abs(a - e) for a, e in zip(actual_01, expected_01)), 6)
        ok = max_err_255 <= int(tolerance_255) and max_err_01 <= float(tolerance_01)

    return {
        "ok": ok,
        "appearance_name": info["appearance_name"],
        "expected_rgb_255": list(expected_255),
        "actual_rgb_255": actual_255,
        "expected_rgb_01": [round(v, 6) for v in expected_01],
        "actual_rgb_01": actual_01,
        "max_error_255": max_err_255,
        "max_error_01": max_err_01,
    }


def create_or_update_color_appearance(
    app: Any,
    doc: Any,
    color: str | Sequence[float],
    *,
    display_name: str | None = None,
    transparency: float = 0.0,
    glossiness: float | None = None,
    reflectivity: float | None = None,
) -> Any:
    """Create or update a document-local Generic appearance Asset with custom RGB (0..255)."""
    r, g, b = rgb255(color)
    transp = _clamp01("transparency", transparency)
    opacity = round(1.0 - transp, 6)
    gloss = _clamp01("glossiness", glossiness) if glossiness is not None else None
    refl = _clamp01("reflectivity", reflectivity) if reflectivity is not None else None

    resolved_name = (
        str(display_name).strip()
        if display_name and str(display_name).strip()
        else f"CustomRGB_{r:02X}{g:02X}{b:02X}"
    )

    doc_apps = getattr(doc, "AppearanceAssets", None)
    asset, _kind, _names = _search_assets_collection(
        doc_apps, resolved_name, source_label="document"
    )

    if asset is None:
        assets_col = getattr(doc, "Assets", None)
        if assets_col is None:
            raise RuntimeError("Document does not expose Assets collection to create custom appearance.")
        # Verified TypeLib signature: Assets.Add(AssetType, LocalType, Reserved, DisplayName)
        asset = assets_col.Add(
            int(AssetTypeEnum.kAssetTypeAppearance),
            "Generic",
            "appearances",
            resolved_name,
        )

    to = getattr(app, "TransientObjects", None) if app is not None else None
    if to is None:
        raise RuntimeError("Application.TransientObjects is required to create Inventor Color.")

    try:
        color_obj = to.CreateColor(r, g, b, opacity)
    except TypeError:
        color_obj = to.CreateColor(r, g, b)
        try:
            color_obj.Opacity = opacity
        except Exception:
            pass

    color_av = _find_color_asset_value(asset)
    if color_av is None:
        raise RuntimeError(
            f"Appearance asset '{resolved_name}' does not expose a writable ColorAssetValue (generic_diffuse)."
        )
    color_av.Value = color_obj

    if transp > 0.0 or transparency == 0.0:
        t_av = _find_float_asset_value(asset, ("generic_transparency", "transparency"))
        if t_av is not None:
            try:
                t_av.Value = transp
            except Exception:
                pass

    if gloss is not None:
        g_av = _find_float_asset_value(asset, ("generic_glossiness", "glossiness"))
        if g_av is not None:
            try:
                g_av.Value = gloss
            except Exception:
                pass

    if refl is not None:
        r_av = _find_float_asset_value(asset, ("generic_reflectivity_at_0deg", "reflectivity"))
        if r_av is not None:
            try:
                r_av.Value = refl
            except Exception:
                pass

    return asset


def _resolve_target_objects(
    doc: Any,
    *,
    target: str = "part",
    body_index: int | None = None,
    face_spec: Mapping[str, Any] | None = None,
    feature_name: str | None = None,
    component_keyword: str | None = None,
) -> tuple[str, list[Any], list[str]]:
    """Resolve one or more COM target objects for appearance reading or writing."""
    tkey = str(target or "part").strip().lower()
    comp_def = getattr(doc, "ComponentDefinition", None)

    if tkey in {"part", "document"}:
        return "part", [doc], [str(getattr(doc, "DisplayName", "") or "ActiveDocument")]

    if tkey == "body":
        if comp_def is None:
            raise RuntimeError("Document has no ComponentDefinition for body appearance.")
        bodies = getattr(comp_def, "SurfaceBodies", None)
        if bodies is None or int(getattr(bodies, "Count", 0)) == 0:
            raise LookupError("No SurfaceBodies exist on active part.")
        idx = int(body_index) if body_index is not None else 1
        body = get_com_item(bodies, idx)
        return "body", [body], [str(getattr(body, "Name", f"Solid{idx}") or f"Solid{idx}")]

    if tkey in {"face", "faces"}:
        if not face_spec:
            raise ValueError("face_spec is required when target='face'.")
        descriptors, _errs = iter_model_faces(doc, body_index=body_index)
        matched, _rej = filter_faces(descriptors, **dict(face_spec))
        if not matched:
            raise LookupError(f"face_spec matched 0 faces: {face_spec!r}")
        faces = [item["face"] for item in matched if item.get("face") is not None]
        labels = [str(item.get("entity_id") or f"F{i + 1}") for i, item in enumerate(matched)]
        return "faces", faces, labels

    if tkey == "feature":
        if not feature_name or not str(feature_name).strip():
            raise ValueError("feature_name is required when target='feature'.")
        if comp_def is None:
            raise RuntimeError("Document has no ComponentDefinition for feature appearance.")
        feats = getattr(comp_def, "Features", None)
        if feats is None:
            raise RuntimeError("PartComponentDefinition has no Features collection.")
        target_name = str(feature_name).strip().lower()
        for _idx, feat in iter_com_collection(feats):
            fname = str(getattr(feat, "Name", "") or "")
            if fname.lower() == target_name:
                return "feature", [feat], [fname]
        raise LookupError(f"PartFeature '{feature_name}' not found.")

    if tkey in {"component", "occurrence"}:
        if not component_keyword or not str(component_keyword).strip():
            raise ValueError("component_keyword is required when target='component'.")
        doc_type = int(getattr(doc, "DocumentType", int(DocumentTypeEnum.kUnknownDocumentObject)))
        if doc_type != int(DocumentTypeEnum.kAssemblyDocumentObject):
            raise RuntimeError("Component appearance requires an active AssemblyDocument (.iam).")
        occs = getattr(comp_def, "Occurrences", None) if comp_def is not None else None
        if occs is None:
            raise RuntimeError("AssemblyComponentDefinition has no Occurrences collection.")
        kw = str(component_keyword).strip().lower()
        exact = None
        partial = None
        for _idx, occ in iter_com_collection(occs):
            oname = str(getattr(occ, "Name", "") or "")
            if oname.lower() == kw:
                exact = occ
                break
            if partial is None and kw in oname.lower():
                partial = occ
        chosen = exact or partial
        if chosen is None:
            raise LookupError(f"ComponentOccurrence matching '{component_keyword}' not found.")
        return "component", [chosen], [str(getattr(chosen, "Name", component_keyword) or component_keyword)]

    raise ValueError(
        f"Unsupported appearance target '{target}'. Expected: part, body, face, feature, or component."
    )


def get_appearance(
    doc: Any,
    *,
    target: str = "part",
    body_index: int | None = None,
    face_spec: Mapping[str, Any] | None = None,
    feature_name: str | None = None,
    component_keyword: str | None = None,
) -> dict[str, Any]:
    """Read appearance name, source type, RGB (0..255 / 0..1), and opacity for a target."""
    resolved_target, objects, labels = _resolve_target_objects(
        doc,
        target=target,
        body_index=body_index,
        face_spec=face_spec,
        feature_name=feature_name,
        component_keyword=component_keyword,
    )

    items: list[dict[str, Any]] = []
    for obj, label in zip(objects, labels):
        asset = getattr(obj, "ActiveAppearance", None) if resolved_target == "part" else getattr(obj, "Appearance", None)
        src_raw = getattr(obj, "AppearanceSourceType", None)
        src_label = appearance_source_name(int(src_raw)) if src_raw is not None else None
        rgb_info = _read_asset_rgb_info(asset)
        items.append(
            {
                "label": label,
                "appearance_source": src_label,
                **rgb_info,
            }
        )

    primary = items[0] if items else {}
    return {
        "ok": True,
        "target": resolved_target,
        "count": len(items),
        "appearance_name": primary.get("appearance_name"),
        "appearance_source": primary.get("appearance_source"),
        "rgb_255": primary.get("rgb_255"),
        "rgb_01": primary.get("rgb_01"),
        "hex": primary.get("hex"),
        "opacity": primary.get("opacity"),
        "transparency": primary.get("transparency"),
        "glossiness": primary.get("glossiness"),
        "items": items,
    }


def set_appearance(
    app: Any,
    doc: Any,
    *,
    color: str | Sequence[float] | None = None,
    appearance_name: str | None = None,
    target: str = "part",
    body_index: int | None = None,
    face_spec: Mapping[str, Any] | None = None,
    feature_name: str | None = None,
    component_keyword: str | None = None,
    transparency: float = 0.0,
    glossiness: float | None = None,
    reflectivity: float | None = None,
    library_name: str | None = None,
    display_name: str | None = None,
    strict: bool = False,
) -> dict[str, Any]:
    """Assign a preset library appearance OR custom RGB appearance to part/body/faces/feature/component.

    Verifies RGB or appearance-name readback on every mutated target inside an Inventor transaction.
    """
    if color is None and (appearance_name is None or not str(appearance_name).strip()):
        raise ValueError("Specify either 'color' (preset/#RRGGBB/RGB) or 'appearance_name'.")

    resolved_target, objects, labels = _resolve_target_objects(
        doc,
        target=target,
        body_index=body_index,
        face_spec=face_spec,
        feature_name=feature_name,
        component_keyword=component_keyword,
    )

    asset_to_apply: Any = None
    match_kind: str | None = None
    source_library: str | None = None
    copied_to_document = False
    mode = "custom_rgb" if color is not None else "library_preset"

    if mode == "library_preset":
        req_name = str(appearance_name).strip()
        all_candidates: list[str] = []
        doc_apps = getattr(doc, "AppearanceAssets", None)
        found, match_kind, names = _search_assets_collection(
            doc_apps, req_name, source_label="document"
        )
        all_candidates.extend(names)
        from_library = False

        if found is None:
            for lib_label, lib in _ordered_libraries(
                app, preferred_attr="ActiveAppearanceLibrary", library_name=library_name
            ):
                cand, kind, lib_names = _search_assets_collection(
                    getattr(lib, "AppearanceAssets", None), req_name, source_label=lib_label
                )
                all_candidates.extend(lib_names)
                if cand is not None:
                    found = cand
                    match_kind = kind
                    from_library = True
                    source_library = lib_label
                    break

        if found is None:
            unique = sorted(set(all_candidates), key=str.lower)
            suggestions = difflib.get_close_matches(req_name, unique, n=8, cutoff=0.35) or unique[:8]
            msg = f"Appearance '{req_name}' was not found in document or loaded Inventor Appearance Libraries."
            if strict:
                raise LookupError(f"{msg} Closest candidates: {suggestions}")
            return {
                "ok": False,
                "status": "warn",
                "appearance_found": False,
                "requested_appearance": req_name,
                "warning": msg,
                "suggested_appearances": suggestions,
            }

        def _apply_preset() -> None:
            nonlocal asset_to_apply, copied_to_document
            local_asset = found
            if from_library:
                local_asset = _copy_asset_to_doc(found, doc)
                copied_to_document = True
            asset_to_apply = local_asset
            for obj in objects:
                if resolved_target == "part":
                    obj.ActiveAppearance = local_asset
                else:
                    obj.Appearance = local_asset

        if app is not None and getattr(app, "TransactionManager", None) is not None:
            with inventor_transaction(app, doc, f"Set Appearance: {req_name}"):
                _apply_preset()
        else:
            _apply_preset()
    else:
        assert color is not None

        def _apply_color() -> None:
            nonlocal asset_to_apply
            asset_to_apply = create_or_update_color_appearance(
                app,
                doc,
                color,
                display_name=display_name,
                transparency=transparency,
                glossiness=glossiness,
                reflectivity=reflectivity,
            )
            for obj in objects:
                if resolved_target == "part":
                    obj.ActiveAppearance = asset_to_apply
                else:
                    obj.Appearance = asset_to_apply

        if app is not None and getattr(app, "TransactionManager", None) is not None:
            with inventor_transaction(app, doc, f"Set RGB Appearance ({resolved_target})"):
                _apply_color()
        else:
            _apply_color()

    # Mandatory readback verification across all targets
    verifications: list[dict[str, Any]] = []
    expected_name = _asset_label(asset_to_apply)
    for obj, label in zip(objects, labels):
        if mode == "custom_rgb":
            assert color is not None
            rep = verify_appearance(obj, color)
            rep["label"] = label
            verifications.append(rep)
        else:
            actual_asset = (
                getattr(obj, "ActiveAppearance", None)
                if resolved_target == "part"
                else getattr(obj, "Appearance", None)
            )
            info = _read_asset_rgb_info(actual_asset)
            actual_name = str(info.get("appearance_name") or "")
            verifications.append(
                {
                    "label": label,
                    "ok": bool(actual_name) and actual_name.lower() == expected_name.lower(),
                    "expected_appearance": expected_name,
                    "actual_appearance": actual_name,
                    "rgb_255": info.get("rgb_255"),
                    "hex": info.get("hex"),
                }
            )

    all_ok = bool(verifications) and all(item["ok"] for item in verifications)
    readback = _read_asset_rgb_info(asset_to_apply)
    return {
        "ok": all_ok,
        "status": "pass" if all_ok else "warn",
        "mode": mode,
        "target": resolved_target,
        "target_count": len(objects),
        "target_labels": labels,
        "appearance_name": readback["appearance_name"],
        "rgb_255": readback["rgb_255"],
        "rgb_01": readback["rgb_01"],
        "hex": readback["hex"],
        "opacity": readback["opacity"],
        "transparency": readback["transparency"],
        "glossiness": readback["glossiness"],
        "match_kind": match_kind,
        "source_library": source_library,
        "copied_to_document": copied_to_document,
        "verified": all_ok,
        "verifications": verifications,
    }


# ---------------------------------------------------------------------------
# Convenience Wrappers (1-to-1 parity with sw_appearance.py)
# ---------------------------------------------------------------------------


def set_document_appearance(
    app: Any,
    doc: Any,
    color: str | Sequence[float],
    **kwargs: Any,
) -> dict[str, Any]:
    """Set part/document-level RGB appearance and verify readback."""
    return set_appearance(app, doc, color=color, target="part", **kwargs)


def set_body_appearance(
    app: Any,
    doc: Any,
    color: str | Sequence[float],
    *,
    body_index: int = 1,
    **kwargs: Any,
) -> dict[str, Any]:
    """Set solid-body-level RGB appearance and verify readback."""
    return set_appearance(app, doc, color=color, target="body", body_index=body_index, **kwargs)


def set_face_appearance(
    app: Any,
    doc: Any,
    face_spec: Mapping[str, Any],
    color: str | Sequence[float],
    **kwargs: Any,
) -> dict[str, Any]:
    """Set face-level RGB appearance on faces selected via ``inv_edge_select`` and verify readback."""
    return set_appearance(app, doc, color=color, target="face", face_spec=face_spec, **kwargs)


def set_feature_appearance(
    app: Any,
    doc: Any,
    feature_name: str,
    color: str | Sequence[float],
    **kwargs: Any,
) -> dict[str, Any]:
    """Set feature-level RGB appearance and verify readback."""
    return set_appearance(app, doc, color=color, target="feature", feature_name=feature_name, **kwargs)


def set_component_appearance(
    app: Any,
    asm_doc: Any,
    component_keyword: str,
    color: str | Sequence[float],
    **kwargs: Any,
) -> dict[str, Any]:
    """Set assembly component occurrence RGB appearance and verify readback."""
    return set_appearance(
        app, asm_doc, color=color, target="component", component_keyword=component_keyword, **kwargs
    )


def apply_component_palette(
    app: Any,
    asm_doc: Any,
    assignments: Sequence[tuple[str, str | Sequence[float]]],
    *,
    strict: bool = True,
) -> list[dict[str, Any]]:
    """Batch-apply colors to assembly occurrences and verify readback on every entry."""
    reports: list[dict[str, Any]] = []
    for index, (component_keyword, color) in enumerate(assignments):
        report = set_component_appearance(app, asm_doc, component_keyword, color)
        report["index"] = index
        report["component_keyword"] = component_keyword
        report["color"] = color
        reports.append(report)
        if strict and not report["ok"]:
            raise RuntimeError(
                f"Component {index} ('{component_keyword}') appearance verification failed: {report}"
            )
    return reports


__all__ = [
    "PRESET_COLORS",
    "apply_component_palette",
    "create_or_update_color_appearance",
    "get_appearance",
    "get_material",
    "list_asset_libraries",
    "rgb01",
    "rgb255",
    "set_appearance",
    "set_body_appearance",
    "set_component_appearance",
    "set_document_appearance",
    "set_face_appearance",
    "set_feature_appearance",
    "set_material",
    "verify_appearance",
]
