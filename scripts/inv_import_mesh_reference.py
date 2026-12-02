"""Autodesk Inventor headless mesh reference import (.stl, .obj, .3mf) and inspection engine.

1-to-1 functional parity with ``sw_import_mesh_reference.py`` adapted natively to
Autodesk Inventor 2021-2027 (Major 25-31) COM:
- Supports ``.stl``, ``.obj``, and ``.3mf`` mesh reference files (rejects ``.glb``/``.fbx``/``.blend``
  with conversion guidance, matching ``sw_import_mesh_reference.py``).
- Resolves TypeLib- and manifest-verified Inventor 2021 Import Translator Add-ins
  (STL Import ``{81CA7D27-2DBE-4058-8188-9136F85FC859}``,
  OBJ Import ``{C420F7E4-98FD-4A57-BC1E-04D1D683EFDF}``),
  ``PartComponentDefinition.ReferenceComponents.ImportedComponents``
  (``ImportedGenericComponentDefinition`` with ``ImportUnitsTypeEnum`` and
  ``ImportedModelGeometryTypeEnum``), and ``PartComponentDefinition.MeshFeatureSets.Add()``.
- All external measurements, bounding boxes, and datum offsets use MMGS ``mm``; every COM
  call explicitly converts ``mm <-> cm`` via ``mm_to_cm`` / ``cm_to_mm``.
- Extracts imported mesh bounding box (``min_mm``, ``max_mm``, ``size_mm``, ``center_mm``),
  facet/body/entity counts, optionally creates reverse-engineering reference work datums
  (center ``WorkPoint``, offset ``WorkPlanes``, and ``WorkAxes``), optionally saves `.ipt`
  strictly inside ``CAD-Workspace\\Inventor``, and optionally runs ``inv_review.run_review()``.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import struct
from pathlib import Path
from typing import Any

try:
    from inv_connect import (
        cm_to_mm,
        connect_inventor,
        ensure_inside_cad_workspace,
        get_com_item,
        inventor_transaction,
        iter_com_collection,
        mm_to_cm,
        silent_operation,
    )
    from inv_enums import (
        OBJ_IMPORT_TRANSLATOR_CLSID,
        STL_IMPORT_TRANSLATOR_CLSID,
        DocumentTypeEnum,
        IOMechanismEnum,
        ImportUnitsTypeEnum,
        ImportedAssemblyOrganizationTypeEnum,
        ImportedModelGeometryTypeEnum,
        STLExportUnitsEnum,
        document_type_name,
        import_units_type_name,
    )
    from inv_export import _set_nvm_option, find_translator_addin, save_document_as
    from inv_part import ensure_mmgs_units, new_metric_part
    from inv_review import run_review
    from inv_session import fit_active_view, resolve_work_plane
except ImportError:
    from .inv_connect import (  # type: ignore[no-redef]
        cm_to_mm,
        connect_inventor,
        ensure_inside_cad_workspace,
        get_com_item,
        inventor_transaction,
        iter_com_collection,
        mm_to_cm,
        silent_operation,
    )
    from .inv_enums import (  # type: ignore[no-redef]
        OBJ_IMPORT_TRANSLATOR_CLSID,
        STL_IMPORT_TRANSLATOR_CLSID,
        DocumentTypeEnum,
        IOMechanismEnum,
        ImportUnitsTypeEnum,
        ImportedAssemblyOrganizationTypeEnum,
        ImportedModelGeometryTypeEnum,
        STLExportUnitsEnum,
        document_type_name,
        import_units_type_name,
    )
    from .inv_export import _set_nvm_option, find_translator_addin, save_document_as  # type: ignore[no-redef]
    from .inv_part import ensure_mmgs_units, new_metric_part  # type: ignore[no-redef]
    from .inv_review import run_review  # type: ignore[no-redef]
    from .inv_session import fit_active_view, resolve_work_plane  # type: ignore[no-redef]


SUPPORTED_MESH_EXTENSIONS: frozenset[str] = frozenset({".stl", ".obj", ".3mf"})

# External unit string -> (ImportUnitsTypeEnum, STL/OBJ Translator numeric unit code, Translator string label)
MESH_UNIT_MAP: dict[str, tuple[int, int, str]] = {
    "mm": (int(ImportUnitsTypeEnum.kMillimeterUnitsType), int(STLExportUnitsEnum.kSTLUnitsMillimeter), "Millimeter"),
    "millimeter": (int(ImportUnitsTypeEnum.kMillimeterUnitsType), int(STLExportUnitsEnum.kSTLUnitsMillimeter), "Millimeter"),
    "cm": (int(ImportUnitsTypeEnum.kCentimeterUnitsType), int(STLExportUnitsEnum.kSTLUnitsCentimeter), "Centimeter"),
    "centimeter": (int(ImportUnitsTypeEnum.kCentimeterUnitsType), int(STLExportUnitsEnum.kSTLUnitsCentimeter), "Centimeter"),
    "m": (int(ImportUnitsTypeEnum.kMeterUnitsType), int(STLExportUnitsEnum.kSTLUnitsMeter), "Meter"),
    "meter": (int(ImportUnitsTypeEnum.kMeterUnitsType), int(STLExportUnitsEnum.kSTLUnitsMeter), "Meter"),
    "meters": (int(ImportUnitsTypeEnum.kMeterUnitsType), int(STLExportUnitsEnum.kSTLUnitsMeter), "Meter"),
    "in": (int(ImportUnitsTypeEnum.kInchUnitsType), int(STLExportUnitsEnum.kSTLUnitsInch), "Inch"),
    "inch": (int(ImportUnitsTypeEnum.kInchUnitsType), int(STLExportUnitsEnum.kSTLUnitsInch), "Inch"),
    "ft": (int(ImportUnitsTypeEnum.kFootUnitsType), int(STLExportUnitsEnum.kSTLUnitsFoot), "Foot"),
    "foot": (int(ImportUnitsTypeEnum.kFootUnitsType), int(STLExportUnitsEnum.kSTLUnitsFoot), "Foot"),
    "um": (int(ImportUnitsTypeEnum.kMicronUnitsType), int(STLExportUnitsEnum.kSTLUnitsMicron), "Micron"),
    "micron": (int(ImportUnitsTypeEnum.kMicronUnitsType), int(STLExportUnitsEnum.kSTLUnitsMicron), "Micron"),
    "source": (int(ImportUnitsTypeEnum.kSourceUnitsType), int(STLExportUnitsEnum.kSTLUnitsMillimeter), "Source"),
}

MESH_MODEL_TYPES: dict[str, int] = {
    "graphics": int(ImportedModelGeometryTypeEnum.kMeshesModelGeometryType),
    "mesh": int(ImportedModelGeometryTypeEnum.kMeshesModelGeometryType),
    "surface": int(ImportedModelGeometryTypeEnum.kSurfacesModelGeometryType)
    | int(ImportedModelGeometryTypeEnum.kMeshesModelGeometryType),
    "solid": int(ImportedModelGeometryTypeEnum.kSolidsModelGeometryType)
    | int(ImportedModelGeometryTypeEnum.kMeshesModelGeometryType),
}

_EXT_TO_IMPORT_CLSID: dict[str, str] = {
    ".stl": STL_IMPORT_TRANSLATOR_CLSID,
    ".obj": OBJ_IMPORT_TRANSLATOR_CLSID,
}


# ---------------------------------------------------------------------------
# Helpers: Unit Parsing, Source Mesh Header Probe, RangeBox Conversion
# ---------------------------------------------------------------------------


def _round(value: Any, digits: int = 6) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(num):
        return None
    r = round(num, digits)
    return 0.0 if r == 0.0 else r


def resolve_mesh_import_options(
    units: str = "mm",
    model_type: str = "graphics",
) -> dict[str, Any]:
    """Validate and resolve mesh import unit enums and geometry flags (mirrors sw_import_mesh_reference)."""
    unit_key = str(units or "mm").strip().lower()
    if unit_key not in MESH_UNIT_MAP:
        raise ValueError(f"Unsupported mesh units '{units}'. Supported: {sorted(MESH_UNIT_MAP.keys())}")
    type_key = str(model_type or "graphics").strip().lower()
    if type_key not in MESH_MODEL_TYPES:
        raise ValueError(f"Unsupported mesh model_type '{model_type}'. Supported: {sorted(MESH_MODEL_TYPES.keys())}")

    import_units_enum, translator_units_code, translator_units_label = MESH_UNIT_MAP[unit_key]
    geom_flags = MESH_MODEL_TYPES[type_key]
    return {
        "units": import_units_type_name(import_units_enum),
        "units_input": unit_key,
        "import_units_type_enum": import_units_enum,
        "translator_units_code": translator_units_code,
        "translator_units_label": translator_units_label,
        "model_type": type_key,
        "geometry_type_flags": geom_flags,
    }


def probe_source_mesh_stats(mesh_path: Path) -> dict[str, Any]:
    """Lightweight read-only header inspection for STL/OBJ/3MF source files (best effort)."""
    ext = mesh_path.suffix.lower()
    size_bytes = mesh_path.stat().st_size if mesh_path.is_file() else 0
    stats: dict[str, Any] = {
        "extension": ext,
        "size_bytes": size_bytes,
        "format_detail": ext.lstrip(".").upper(),
        "estimated_facets": None,
        "estimated_vertices": None,
    }
    if not mesh_path.is_file() or size_bytes == 0:
        return stats

    try:
        if ext == ".stl":
            with mesh_path.open("rb") as handle:
                header = handle.read(84)
            if len(header) == 84:
                tri_count = struct.unpack("<I", header[80:84])[0]
                expected_bin_size = 84 + tri_count * 50
                if expected_bin_size == size_bytes:
                    stats["format_detail"] = "STL (binary)"
                    stats["estimated_facets"] = int(tri_count)
                    return stats
            # Fall back to ASCII STL facet counting for modest files (<= 25 MB)
            if size_bytes <= 25 * 1024 * 1024:
                text = mesh_path.read_text(encoding="utf-8", errors="ignore")
                facets = sum(1 for line in text.splitlines() if line.lstrip().startswith("facet normal"))
                stats["format_detail"] = "STL (ASCII)"
                stats["estimated_facets"] = facets
        elif ext == ".obj" and size_bytes <= 25 * 1024 * 1024:
            verts = 0
            faces = 0
            with mesh_path.open("r", encoding="utf-8", errors="ignore") as handle:
                for line in handle:
                    stripped = line.lstrip()
                    if stripped.startswith("v "):
                        verts += 1
                    elif stripped.startswith("f "):
                        faces += 1
            stats["format_detail"] = "Wavefront OBJ"
            stats["estimated_vertices"] = verts
            stats["estimated_facets"] = faces
        elif ext == ".3mf":
            stats["format_detail"] = "3MF (OPC XML package)"
    except Exception:
        pass
    return stats


def _extract_box_mm(box: Any) -> dict[str, list[float]] | None:
    """Convert an Inventor Box (MinPoint/MaxPoint in cm) to MMGS mm min/max/size/center."""
    if box is None:
        return None
    pmin = getattr(box, "MinPoint", None)
    pmax = getattr(box, "MaxPoint", None)
    if pmin is None or pmax is None:
        return None
    try:
        # Explicit unit conversion: Inventor internal cm -> external MMGS mm (cm * 10.0)
        mn = [cm_to_mm(float(pmin.X)), cm_to_mm(float(pmin.Y)), cm_to_mm(float(pmin.Z))]
        mx = [cm_to_mm(float(pmax.X)), cm_to_mm(float(pmax.Y)), cm_to_mm(float(pmax.Z))]
    except Exception:
        return None
    if not all(math.isfinite(v) for v in mn + mx):
        return None
    size = [mx[i] - mn[i] for i in range(3)]
    center = [(mn[i] + mx[i]) / 2.0 for i in range(3)]
    return {
        "min_mm": [_round(v, 6) or 0.0 for v in mn],
        "max_mm": [_round(v, 6) or 0.0 for v in mx],
        "size_mm": [_round(v, 6) or 0.0 for v in size],
        "center_mm": [_round(v, 6) or 0.0 for v in center],
    }


def _merge_boxes(boxes: list[dict[str, list[float]]]) -> dict[str, list[float]] | None:
    """Compute union bounding box across a list of mm bounding-box dicts."""
    if not boxes:
        return None
    mn = [min(b["min_mm"][i] for b in boxes) for i in range(3)]
    mx = [max(b["max_mm"][i] for b in boxes) for i in range(3)]
    size = [mx[i] - mn[i] for i in range(3)]
    center = [(mn[i] + mx[i]) / 2.0 for i in range(3)]
    return {
        "min_mm": [_round(v, 6) or 0.0 for v in mn],
        "max_mm": [_round(v, 6) or 0.0 for v in mx],
        "size_mm": [_round(v, 6) or 0.0 for v in size],
        "center_mm": [_round(v, 6) or 0.0 for v in center],
    }


# ---------------------------------------------------------------------------
# Inspection & Reference Datum Creation
# ---------------------------------------------------------------------------


def inspect_mesh_reference(doc: Any) -> dict[str, Any]:
    """Read-only inspection of imported meshes, bodies, facet counts, and mm bounding box on a document."""
    if doc is None:
        raise RuntimeError("No active Autodesk Inventor document is open for mesh inspection.")

    doc_type = int(getattr(doc, "DocumentType", int(DocumentTypeEnum.kUnknownDocumentObject)))
    comp_def = getattr(doc, "ComponentDefinition", None)
    if comp_def is None:
        raise RuntimeError("Document does not expose ComponentDefinition.")

    mesh_sets_info: list[dict[str, Any]] = []
    collected_boxes: list[dict[str, list[float]]] = []
    total_mesh_features = 0
    total_mesh_entities = 0
    total_inventor_facets = 0
    total_inventor_vertices = 0

    mesh_sets = getattr(comp_def, "MeshFeatureSets", None)
    if mesh_sets is not None:
        for set_idx, mset in iter_com_collection(mesh_sets):
            set_box = _extract_box_mm(getattr(mset, "RangeBox", None))
            if set_box is not None:
                collected_boxes.append(set_box)
            feat_entries: list[dict[str, Any]] = []
            try:
                for f_idx, mfeat in iter_com_collection(mset):
                    total_mesh_features += 1
                    f_box = _extract_box_mm(getattr(mfeat, "RangeBox", None))
                    if f_box is not None and set_box is None:
                        collected_boxes.append(f_box)
                    ent_count = 0
                    feat_facets = 0
                    feat_verts = 0
                    entities = getattr(mfeat, "Entities", None)
                    if entities is not None:
                        for _e_idx, ent in iter_com_collection(entities):
                            ent_count += 1
                            total_mesh_entities += 1
                            idx_set = getattr(ent, "CoordinateIndexSet", None)
                            coord_set = getattr(ent, "CoordinateSet", None)
                            if idx_set is not None:
                                try:
                                    # Triangle mesh uses 3 indices per facet
                                    feat_facets += int(getattr(idx_set, "Count", 0) or 0) // 3
                                except Exception:
                                    pass
                            if coord_set is not None:
                                try:
                                    feat_verts += int(getattr(coord_set, "Count", 0) or 0)
                                except Exception:
                                    pass
                    total_inventor_facets += feat_facets
                    total_inventor_vertices += feat_verts
                    feat_entries.append(
                        {
                            "index": f_idx,
                            "name": str(getattr(mfeat, "Name", f"MeshFeature{f_idx}") or f"MeshFeature{f_idx}"),
                            "visible": bool(getattr(mfeat, "Visible", True)),
                            "suppressed": bool(getattr(mfeat, "Suppressed", False)),
                            "entity_count": ent_count,
                            "facet_count": feat_facets,
                            "vertex_count": feat_verts,
                            "bounding_box_mm": f_box,
                        }
                    )
            except Exception:
                pass
            mesh_sets_info.append(
                {
                    "index": set_idx,
                    "name": str(getattr(mset, "Name", f"MeshFeatureSet{set_idx}") or f"MeshFeatureSet{set_idx}"),
                    "visible": bool(getattr(mset, "Visible", True)),
                    "suppressed": bool(getattr(mset, "Suppressed", False)),
                    "feature_count": len(feat_entries),
                    "bounding_box_mm": set_box,
                    "features": feat_entries,
                }
            )

    solid_count = 0
    surface_count = 0
    bodies = getattr(comp_def, "SurfaceBodies", None)
    if bodies is not None:
        for _b_idx, body in iter_com_collection(bodies):
            is_solid = bool(getattr(body, "IsSolid", True))
            if is_solid:
                solid_count += 1
            else:
                surface_count += 1
            b_box = _extract_box_mm(getattr(body, "RangeBox", None))
            if b_box is not None:
                collected_boxes.append(b_box)

    # Also check ReferenceComponents.ImportedComponents (Part) or AssemblyComponentDefinition.ImportedComponents
    imported_components_info: list[dict[str, Any]] = []
    ref_comps = getattr(comp_def, "ReferenceComponents", None)
    imp_col = getattr(ref_comps, "ImportedComponents", None) if ref_comps is not None else getattr(comp_def, "ImportedComponents", None)
    if imp_col is not None:
        for c_idx, imp_comp in iter_com_collection(imp_col):
            imported_components_info.append(
                {
                    "index": c_idx,
                    "name": str(getattr(imp_comp, "Name", f"ImportedComponent{c_idx}") or f"ImportedComponent{c_idx}"),
                    "linked_to_file": bool(getattr(imp_comp, "LinkedToFile", False)),
                    "is_embedded": bool(getattr(imp_comp, "IsEmbedded", False)),
                }
            )

    overall_box = _merge_boxes(collected_boxes)
    if overall_box is None:
        overall_box = _extract_box_mm(getattr(comp_def, "RangeBox", None))

    has_mesh_or_body = bool(
        mesh_sets_info or imported_components_info or solid_count > 0 or surface_count > 0
    )

    return {
        "ok": True,
        "document_type": document_type_name(doc_type),
        "display_name": str(getattr(doc, "DisplayName", "") or ""),
        "full_file_name": str(getattr(doc, "FullFileName", "") or ""),
        "has_geometry": has_mesh_or_body,
        "mesh_feature_set_count": len(mesh_sets_info),
        "mesh_feature_count": total_mesh_features,
        "mesh_entity_count": total_mesh_entities,
        "inventor_facet_count": total_inventor_facets,
        "inventor_vertex_count": total_inventor_vertices,
        "solid_body_count": solid_count,
        "surface_body_count": surface_count,
        "imported_component_count": len(imported_components_info),
        "bounding_box_mm": overall_box,
        "center_mm": overall_box["center_mm"] if overall_box else None,
        "size_mm": overall_box["size_mm"] if overall_box else None,
        "mesh_feature_sets": mesh_sets_info,
        "imported_components": imported_components_info,
    }


def create_mesh_reference_datums(
    app: Any,
    doc: Any,
    bounding_box_mm: dict[str, list[float]] | None = None,
    *,
    prefix: str = "MeshRef",
    create_center_point: bool = True,
    create_center_planes: bool = True,
    create_center_axes: bool = True,
) -> dict[str, Any]:
    """Create reverse-engineering reference WorkPoint, WorkPlanes, and WorkAxes at mesh center.

    All bounding-box center coordinates in ``mm`` are explicitly converted to Inventor internal
    ``cm`` via ``mm_to_cm()``.
    """
    comp_def = getattr(doc, "ComponentDefinition", None)
    if comp_def is None:
        raise RuntimeError("Document does not expose ComponentDefinition for datum creation.")

    box = bounding_box_mm
    if box is None:
        inspected = inspect_mesh_reference(doc)
        box = inspected.get("bounding_box_mm")
    if box is None or not box.get("center_mm"):
        return {
            "ok": False,
            "created": [],
            "warning": "No valid bounding box found on imported mesh; skipped reference datum creation.",
        }

    cx_mm, cy_mm, cz_mm = [float(v) for v in box["center_mm"]]
    tg = app.TransientGeometry
    created: list[dict[str, Any]] = []

    with silent_operation(app), inventor_transaction(app, doc, "Create Mesh Reference Datums"):
        # Explicit unit conversion: external mm -> Inventor internal cm (mm / 10.0)
        center_pt_cm = tg.CreatePoint(mm_to_cm(cx_mm), mm_to_cm(cy_mm), mm_to_cm(cz_mm))

        if create_center_point:
            wp_col = getattr(comp_def, "WorkPoints", None)
            if wp_col is not None and callable(getattr(wp_col, "AddFixed", None)):
                wpt = wp_col.AddFixed(center_pt_cm, False)
                try:
                    wpt.Name = f"{prefix}_CenterPoint"
                except Exception:
                    pass
                created.append(
                    {
                        "kind": "work_point",
                        "name": str(getattr(wpt, "Name", f"{prefix}_CenterPoint")),
                        "position_mm": [_round(cx_mm, 4), _round(cy_mm, 4), _round(cz_mm, 4)],
                    }
                )

        if create_center_planes:
            wpl_col = getattr(comp_def, "WorkPlanes", None)
            if wpl_col is not None and callable(getattr(wpl_col, "AddByPlaneAndOffset", None)):
                plane_specs = [
                    ("YZ Plane", cx_mm, f"{prefix}_Center_YZ"),
                    ("XZ Plane", cy_mm, f"{prefix}_Center_XZ"),
                    ("XY Plane", cz_mm, f"{prefix}_Center_XY"),
                ]
                for origin_name, offset_mm, label in plane_specs:
                    base_plane = resolve_work_plane(comp_def, origin_name)
                    # Explicit unit conversion: external mm -> Inventor internal cm (mm / 10.0)
                    wpl = wpl_col.AddByPlaneAndOffset(base_plane, mm_to_cm(offset_mm), False)
                    try:
                        wpl.Name = label
                    except Exception:
                        pass
                    created.append(
                        {
                            "kind": "work_plane",
                            "name": str(getattr(wpl, "Name", label)),
                            "base_plane": origin_name,
                            "offset_mm": _round(offset_mm, 4),
                        }
                    )

        if create_center_axes:
            wax_col = getattr(comp_def, "WorkAxes", None)
            if wax_col is not None and callable(getattr(wax_col, "AddFixed", None)):
                for axis_label, vec in (("X", (1.0, 0.0, 0.0)), ("Y", (0.0, 1.0, 0.0)), ("Z", (0.0, 0.0, 1.0))):
                    uvec = tg.CreateUnitVector(*vec)
                    wax = wax_col.AddFixed(center_pt_cm, uvec, False)
                    try:
                        wax.Name = f"{prefix}_Axis_{axis_label}"
                    except Exception:
                        pass
                    created.append(
                        {
                            "kind": "work_axis",
                            "name": str(getattr(wax, "Name", f"{prefix}_Axis_{axis_label}")),
                            "direction": list(vec),
                        }
                    )

    return {
        "ok": True,
        "created_count": len(created),
        "created": created,
        "center_mm": [_round(cx_mm, 4), _round(cy_mm, 4), _round(cz_mm, 4)],
    }


# ---------------------------------------------------------------------------
# Main Mesh Reference Import Engine (Translator / ImportedComponents / MeshFeatureSets)
# ---------------------------------------------------------------------------


def _import_via_translator_addin(
    app: Any,
    mesh: Path,
    unit_cfg: dict[str, Any],
) -> tuple[Any | None, dict[str, Any]]:
    """Attempt headless import via verified STL/OBJ Import Translator Add-in."""
    ext = mesh.suffix.lower()
    clsid = _EXT_TO_IMPORT_CLSID.get(ext)
    if not clsid:
        return None, {
            "attempted": False,
            "reason": f"No dedicated Inventor 2021 Import Translator Add-in CLSID mapped for '{ext}'.",
        }

    addin, meta = find_translator_addin(app, clsid, activate=True)
    if addin is None:
        return None, {
            "attempted": True,
            "ok": False,
            "translator": meta,
            "error": meta.get("error", f"Import translator {clsid} unavailable."),
        }

    transient_objects = getattr(app, "TransientObjects", None)
    if transient_objects is None:
        return None, {"attempted": True, "ok": False, "error": "Application.TransientObjects unavailable."}

    context = transient_objects.CreateTranslationContext()
    context.Type = int(IOMechanismEnum.kFileBrowseIOMechanism)
    options = transient_objects.CreateNameValueMap()
    data_medium = transient_objects.CreateDataMedium()
    data_medium.FileName = str(mesh)

    has_opts_fn = getattr(addin, "HasOpenOptions", None)
    has_opts = bool(has_opts_fn(data_medium, context, options)) if callable(has_opts_fn) else True
    if has_opts:
        # Configure non-interactive import options (unit scaling + mesh/graphics preference)
        _set_nvm_option(options, "ImportUnits", int(unit_cfg["translator_units_code"]))
        _set_nvm_option(options, "Units", str(unit_cfg["translator_units_label"]))
        if unit_cfg["model_type"] in {"graphics", "mesh"}:
            _set_nvm_option(options, "ImportAsMesh", True)

    target_obj = addin.Open(data_medium, context, options, None)
    doc = target_obj if target_obj is not None else getattr(app, "ActiveDocument", None)
    return doc, {
        "attempted": True,
        "ok": doc is not None,
        "strategy": "translator_addin",
        "translator": meta,
        "has_open_options": has_opts,
    }


def _import_via_imported_components(
    app: Any,
    mesh: Path,
    unit_cfg: dict[str, Any],
    *,
    reference_model: bool = False,
) -> tuple[Any | None, dict[str, Any]]:
    """Create a fresh Metric .ipt and insert mesh via ReferenceComponents.ImportedComponents."""
    part_doc, _meta = new_metric_part(app, create_visible=True)
    if part_doc is None:
        raise RuntimeError("Failed to create target Metric PartDocument for ImportedComponents import.")
    ensure_mmgs_units(part_doc)
    comp_def = part_doc.ComponentDefinition
    ref_comps = getattr(comp_def, "ReferenceComponents", None)
    imp_comps = getattr(ref_comps, "ImportedComponents", None) if ref_comps is not None else None
    if imp_comps is None:
        return None, {"attempted": True, "ok": False, "error": "ReferenceComponents.ImportedComponents unavailable."}

    imp_def = imp_comps.CreateDefinition(str(mesh))
    if imp_def is None:
        return None, {"attempted": True, "ok": False, "error": "ImportedComponents.CreateDefinition returned None."}

    # Apply TypeLib-verified ImportedGenericComponentDefinition settings
    for attr, val in (
        ("ImportUnitsType", int(unit_cfg["import_units_type_enum"])),
        ("ImportedModelGeometryTypes", int(unit_cfg["geometry_type_flags"])),
        ("ImportedAssemblyOrganizationType", int(ImportedAssemblyOrganizationTypeEnum.kImportedAsMultibodyPart)),
        ("ReferenceModel", bool(reference_model)),
    ):
        try:
            setattr(imp_def, attr, val)
        except Exception:
            pass

    imp_comp = imp_comps.Add(imp_def)
    if imp_comp is None:
        return None, {"attempted": True, "ok": False, "error": "ImportedComponents.Add returned None."}

    return part_doc, {
        "attempted": True,
        "ok": True,
        "strategy": "imported_components",
        "imported_component_name": str(getattr(imp_comp, "Name", "") or ""),
        "reference_model": bool(reference_model),
        "import_units_type": unit_cfg["units"],
    }


def _import_via_mesh_feature_sets(
    app: Any,
    mesh: Path,
) -> tuple[Any | None, dict[str, Any]]:
    """Create a fresh Metric .ipt and insert mesh directly via PartComponentDefinition.MeshFeatureSets.Add."""
    part_doc, _meta = new_metric_part(app, create_visible=True)
    if part_doc is None:
        raise RuntimeError("Failed to create target Metric PartDocument for MeshFeatureSets import.")
    ensure_mmgs_units(part_doc)
    comp_def = part_doc.ComponentDefinition
    msets = getattr(comp_def, "MeshFeatureSets", None)
    if msets is None or not callable(getattr(msets, "Add", None)):
        return None, {"attempted": True, "ok": False, "error": "PartComponentDefinition.MeshFeatureSets.Add unavailable."}

    mset = msets.Add(str(mesh))
    if mset is None:
        return None, {"attempted": True, "ok": False, "error": "MeshFeatureSets.Add returned None."}

    return part_doc, {
        "attempted": True,
        "ok": True,
        "strategy": "mesh_feature_sets",
        "mesh_feature_set_name": str(getattr(mset, "Name", "") or ""),
    }


def import_mesh_reference(
    mesh_path: str | os.PathLike[str],
    output_ipt: str | os.PathLike[str] | None = None,
    *,
    app: Any = None,
    units: str = "mm",
    model_type: str = "graphics",
    import_strategy: str = "auto",
    reference_model: bool = False,
    create_reference_datums: bool = False,
    review_dir: str | os.PathLike[str] | None = None,
    overwrite: bool = True,
    allow_launch: bool = False,
    visible: bool = True,
    workspace_root: str | Path | None = None,
) -> dict[str, Any]:
    """Import an external mesh reference (.stl, .obj, .3mf) into Inventor 2021 headlessly.

    Args:
        mesh_path: Existing input mesh file path (``.stl``, ``.obj``, or ``.3mf``).
        output_ipt: Optional output ``.ipt`` path strictly inside ``CAD-Workspace\\Inventor``.
        app: Optional attached Inventor.Application COM object (attaches if None).
        units: Source mesh file units (default ``"mm"``; supports mm/cm/m/in/ft/um/source).
        model_type: ``"graphics"`` (default), ``"mesh"``, ``"surface"``, or ``"solid"``.
        import_strategy: ``"auto"`` (default), ``"translator"``, ``"imported_component"``, or
            ``"mesh_feature_set"``.
        reference_model: When using ``ImportedComponents``, link as AnyCAD reference model.
        create_reference_datums: Create center WorkPoint, offset WorkPlanes, and WorkAxes (mm -> cm).
        review_dir: Optional review directory inside ``CAD-Workspace\\Inventor`` for multi-angle PNGs + JSON report.
        overwrite: Allow overwriting ``output_ipt`` if it already exists.
        allow_launch: Allow launching Inventor if not running (when ``app`` is None).
        visible: Keep Inventor visible if launched.
        workspace_root: Optional override for CAD workspace root boundary (used in tests).
    """
    mesh = Path(os.path.expandvars(str(mesh_path))).expanduser().resolve()
    ext = mesh.suffix.lower()
    if ext not in SUPPORTED_MESH_EXTENSIONS:
        raise ValueError(
            f"Unsupported mesh format '{ext}'. Supported: .stl, .obj, .3mf. "
            "Convert GLB/FBX/BLEND to STL or OBJ first."
        )
    if not mesh.is_file():
        raise FileNotFoundError(f"Mesh file does not exist: {mesh}")

    strategy = str(import_strategy or "auto").strip().lower()
    if strategy not in {"auto", "translator", "imported_component", "mesh_feature_set"}:
        raise ValueError(
            "import_strategy must be 'auto', 'translator', 'imported_component', or 'mesh_feature_set'."
        )

    unit_cfg = resolve_mesh_import_options(units=units, model_type=model_type)
    source_stats = probe_source_mesh_stats(mesh)

    # Pre-validate workspace boundaries before touching Inventor COM
    ws_root = Path(workspace_root).expanduser().resolve() if workspace_root is not None else None
    resolved_output: Path | None = None
    if output_ipt is not None:
        resolved_output = ensure_inside_cad_workspace(
            Path(os.path.expandvars(str(output_ipt))).expanduser(),
            workspace_root=ws_root,
        )
        if resolved_output.suffix.lower() != ".ipt":
            raise ValueError(f"output_ipt must end with .ipt; got '{resolved_output.suffix}'.")

    resolved_review_dir: Path | None = None
    if review_dir is not None:
        resolved_review_dir = ensure_inside_cad_workspace(
            Path(os.path.expandvars(str(review_dir))).expanduser(),
            workspace_root=ws_root,
        )

    inv_app = app if app is not None else connect_inventor(allow_launch=allow_launch, visible=visible)
    sw_ver = getattr(inv_app, "SoftwareVersion", None)
    major = int(getattr(sw_ver, "Major", 25) or 25) if sw_ver is not None else 25

    attempts: list[dict[str, Any]] = []
    imported_doc: Any = None
    chosen_strategy: str | None = None

    with silent_operation(inv_app):
        order: list[str]
        if strategy == "auto":
            if ext in _EXT_TO_IMPORT_CLSID:
                order = ["translator", "imported_component", "mesh_feature_set"]
            else:
                # .3mf has no dedicated Inventor 2021 Translator CLSID; try ImportedComponents then MeshFeatureSets
                order = ["imported_component", "mesh_feature_set"]
        else:
            order = [strategy]

        for candidate in order:
            try:
                if candidate == "translator":
                    doc_cand, meta = _import_via_translator_addin(inv_app, mesh, unit_cfg)
                elif candidate == "imported_component":
                    doc_cand, meta = _import_via_imported_components(
                        inv_app,
                        mesh,
                        unit_cfg,
                        reference_model=reference_model,
                    )
                else:
                    doc_cand, meta = _import_via_mesh_feature_sets(inv_app, mesh)
                attempts.append(meta)
                if doc_cand is not None:
                    imported_doc = doc_cand
                    chosen_strategy = str(meta.get("strategy") or candidate)
                    break
            except Exception as exc:
                attempts.append({"strategy": candidate, "attempted": True, "ok": False, "error": str(exc)})

    if imported_doc is None:
        gap = None
        if ext == ".3mf":
            gap = {
                "capability_id": "mesh_import_3mf",
                "format": "3MF",
                "inventor_major": major,
                "status": "unsupported",
                "reason": (
                    f"Autodesk Inventor (Major {major}) could not natively import '{mesh.name}' (.3mf) "
                    "via ImportedComponents or MeshFeatureSets."
                ),
                "remediation": "Convert the .3mf file to binary .stl or .obj (in mm) and retry import_mesh_reference.",
            }
        return {
            "ok": False,
            "status": "unsupported" if gap is not None else "failed",
            "source": str(mesh),
            "source_stats": source_stats,
            "import_options": unit_cfg,
            "attempts": attempts,
            "capability_gap": gap,
            "error": (
                gap["reason"]
                if gap is not None
                else f"Failed to import mesh reference '{mesh.name}' using strategy '{strategy}'."
            ),
        }

    # Update, frame, and inspect imported mesh geometry
    try:
        imported_doc.Update2(True)
    except Exception:
        pass
    ensure_mmgs_units(imported_doc)
    fit_active_view(inv_app)

    inspection = inspect_mesh_reference(imported_doc)

    datum_report = None
    if create_reference_datums:
        datum_report = create_mesh_reference_datums(
            inv_app,
            imported_doc,
            bounding_box_mm=inspection.get("bounding_box_mm"),
        )

    save_result = None
    if resolved_output is not None:
        save_result = save_document_as(
            inv_app,
            resolved_output,
            doc=imported_doc,
            overwrite=overwrite,
            workspace_root=ws_root,
        )

    review_result = None
    if resolved_review_dir is not None:
        resolved_review_dir.mkdir(parents=True, exist_ok=True)
        expected = [str(mesh)]
        if save_result and save_result.get("output_path"):
            expected.insert(0, str(save_result["output_path"]))
        review_result = run_review(
            inv_app,
            imported_doc,
            output_dir=resolved_review_dir,
            basename=(resolved_output.stem if resolved_output else mesh.stem),
            expected_outputs=expected,
            workspace_root=ws_root,
        )

    result: dict[str, Any] = {
        "ok": True,
        "status": "review_required",
        "source": str(mesh),
        "source_size_bytes": source_stats["size_bytes"],
        "source_stats": source_stats,
        "import_options": unit_cfg,
        "import_strategy_used": chosen_strategy,
        "attempts": attempts,
        "opened": True,
        "title": inspection.get("display_name"),
        "document_type": inspection.get("document_type"),
        "mesh_inspection": inspection,
        "bounding_box_mm": inspection.get("bounding_box_mm"),
        "center_mm": inspection.get("center_mm"),
        "size_mm": inspection.get("size_mm"),
        "facet_count": inspection.get("inventor_facet_count") or source_stats.get("estimated_facets"),
        "body_counts": {
            "mesh_feature_sets": inspection.get("mesh_feature_set_count", 0),
            "mesh_features": inspection.get("mesh_feature_count", 0),
            "solid_bodies": inspection.get("solid_body_count", 0),
            "surface_bodies": inspection.get("surface_body_count", 0),
            "imported_components": inspection.get("imported_component_count", 0),
        },
        "limitations": [
            "Imported triangle meshes are visual/reverse-engineering references, not parametric Class-A B-Rep solids.",
            "Verify physical bounding-box dimensions in mm against source design intent to confirm unit scaling.",
        ],
    }
    if datum_report is not None:
        result["reference_datums"] = datum_report
    if save_result is not None:
        result["output_ipt"] = save_result.get("output_path")
        result["saved"] = bool(save_result.get("ok"))
        result["output_size_bytes"] = save_result.get("size_bytes", 0)
        result["save_result"] = save_result
    if review_result is not None:
        result["review_report"] = review_result.get("report_path")
        result["review_evaluation"] = review_result.get("evaluation")
        result["review_previews"] = review_result.get("previews")

    return result


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Import an STL/OBJ/3MF mesh reference model into Autodesk Inventor and optionally save as .ipt."
    )
    parser.add_argument("mesh_path", help="Input .stl, .obj, or .3mf mesh file path")
    parser.add_argument("--output-ipt", help="Optional output .ipt path inside CAD-Workspace\\Inventor")
    parser.add_argument("--review-dir", help="Optional visual review output directory inside CAD-Workspace\\Inventor")
    parser.add_argument("--units", default="mm", choices=sorted(MESH_UNIT_MAP.keys()))
    parser.add_argument(
        "--model-type",
        default="graphics",
        choices=sorted(MESH_MODEL_TYPES.keys()),
        help="Import mode: graphics/mesh (default), surface, or solid.",
    )
    parser.add_argument(
        "--strategy",
        default="auto",
        choices=["auto", "translator", "imported_component", "mesh_feature_set"],
    )
    parser.add_argument("--create-datums", action="store_true", help="Create center reference WorkPoint/Planes/Axes")
    parser.add_argument("--allow-launch", action="store_true", help="Launch Inventor if not already running")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    result = import_mesh_reference(
        args.mesh_path,
        output_ipt=args.output_ipt,
        units=args.units,
        model_type=args.model_type,
        import_strategy=args.strategy,
        create_reference_datums=args.create_datums,
        review_dir=args.review_dir,
        allow_launch=args.allow_launch,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("ok") else 1


__all__ = [
    "SUPPORTED_MESH_EXTENSIONS",
    "MESH_UNIT_MAP",
    "MESH_MODEL_TYPES",
    "resolve_mesh_import_options",
    "probe_source_mesh_stats",
    "inspect_mesh_reference",
    "create_mesh_reference_datums",
    "import_mesh_reference",
]


if __name__ == "__main__":
    raise SystemExit(main())
