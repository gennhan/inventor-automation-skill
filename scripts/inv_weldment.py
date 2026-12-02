"""Autodesk Inventor Weldment Assembly, Structural Frame Member & Cut-List Engine.

1-to-1 functional port of ``sw_weldment.py`` adapted natively to Autodesk Inventor
(2021-2027, Major 25-31):
- Creates or converts native Weldment Assemblies (``.iam`` with TypeLib-verified
  Weldment SubType GUID ``{28EC8354-9024-440F-A8A2-0E0E55D635B0}`` or Metric
  ``Weldment (ISO).iam`` / ``Weldment.iam`` template resolution).
- Generates parametric structural frame members for 5 standard section families
  (``rectangular_tube`` / ``square_tube``, ``round_pipe``, ``angle_l``, ``channel_u`` /
  ``channel_c``, ``i_beam`` / ``h_beam``) along 3D skeleton path segments with explicit
  ``mm -> cm`` and ``deg -> rad`` conversions, miter/trim metadata, and 4x4 Matrix
  placement in the weldment assembly.
- Extracts grouped weldment cut-lists (profile designation, cut length in ``mm``,
  miter angles in ``deg``, material, quantity, total length, and unit/total mass in ``kg``)
  and exports UTF-8-SIG cut-list CSV strictly inside ``CAD-Workspace\\Inventor``.
- Inspects ``WeldmentComponentDefinition.Welds`` (``WeldBeads`` lengths ``cm -> mm``,
  ``CosmeticWelds`` areas ``cm^2 -> mm^2``), ``Preparations``, and ``Machining`` metadata.
- Reference standards: STV Mechanical Standard v1.1.0 ``E09`` (weld stress/sizing) & ``C06``
  (weld symbols on drawings); ZERO hardcoded standard tables.
"""

from __future__ import annotations

import csv
import hashlib
import math
import os
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

try:
    from inv_connect import (
        _find_named_file,
        _infer_inventor_year,
        _public_metric_fallback_dirs,
        _template_search_dirs,
        cm_to_mm,
        ensure_inside_cad_workspace,
        get_cad_workspace_root,
        inventor_transaction,
        iter_com_collection,
        mm_to_cm,
        resolve_metric_templates,
        silent_operation,
    )
    from inv_document_data import (
        PROPERTY_SET_DESIGN_TRACKING_NAME,
        PROPERTY_SET_USER_DEFINED_NAME,
        read_property,
        set_properties,
    )
    from inv_enums import (
        DocumentTypeEnum,
        ObjectTypeEnum,
        PartFeatureExtentDirectionEnum,
        PartFeatureOperationEnum,
        WELDMENT_ASSEMBLY_SUBTYPE_GUID,
        document_type_name,
        health_status_name,
    )
    from inv_part import ensure_mmgs_units
except ImportError:
    from .inv_connect import (  # type: ignore[no-redef]
        _find_named_file,
        _infer_inventor_year,
        _public_metric_fallback_dirs,
        _template_search_dirs,
        cm_to_mm,
        ensure_inside_cad_workspace,
        get_cad_workspace_root,
        inventor_transaction,
        iter_com_collection,
        mm_to_cm,
        resolve_metric_templates,
        silent_operation,
    )
    from .inv_document_data import (  # type: ignore[no-redef]
        PROPERTY_SET_DESIGN_TRACKING_NAME,
        PROPERTY_SET_USER_DEFINED_NAME,
        read_property,
        set_properties,
    )
    from .inv_enums import (  # type: ignore[no-redef]
        DocumentTypeEnum,
        ObjectTypeEnum,
        PartFeatureExtentDirectionEnum,
        PartFeatureOperationEnum,
        WELDMENT_ASSEMBLY_SUBTYPE_GUID,
        document_type_name,
        health_status_name,
    )
    from .inv_part import ensure_mmgs_units  # type: ignore[no-redef]


WELDMENT_TEMPLATE_CANDIDATES: tuple[str, ...] = (
    "Weldment (ISO).iam",
    "Weldment (DIN).iam",
    "Weldment (ANSI - mm).iam",
    "Weldment (BSI).iam",
    "Weldment (GB).iam",
    "Weldment (JIS).iam",
    "Weldment.iam",
)

PROFILE_TYPE_ALIASES: dict[str, str] = {
    "rectangular_tube": "rectangular_tube",
    "rect_tube": "rectangular_tube",
    "rhs": "rectangular_tube",
    "box": "rectangular_tube",
    "square_tube": "square_tube",
    "shs": "square_tube",
    "round_pipe": "round_pipe",
    "pipe": "round_pipe",
    "round_tube": "round_pipe",
    "chs": "round_pipe",
    "tube": "round_pipe",
    "angle_l": "angle_l",
    "l_angle": "angle_l",
    "angle": "angle_l",
    "equal_angle": "angle_l",
    "unequal_angle": "angle_l",
    "channel_u": "channel_u",
    "u_channel": "channel_u",
    "channel_c": "channel_u",
    "c_channel": "channel_u",
    "channel": "channel_u",
    "i_beam": "i_beam",
    "h_beam": "h_beam",
    "ibeam": "i_beam",
    "hbeam": "h_beam",
}

TRIM_TYPES: frozenset[str] = frozenset({"miter", "butt", "notch", "none"})


# ---------------------------------------------------------------------------
# Internal Numeric, Vector & Workspace Helpers
# ---------------------------------------------------------------------------


def _require_pos(name: str, value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a positive number; got {value!r}")
    num = float(value)
    if not math.isfinite(num) or num <= 0:
        raise ValueError(f"{name} must be finite and > 0; got {value!r}")
    return num


def _require_finite(name: str, value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number; got {value!r}")
    num = float(value)
    if not math.isfinite(num):
        raise ValueError(f"{name} must be finite; got {value!r}")
    return num


def _round(value: Any, digits: int = 4) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(num):
        return None
    res = round(num, digits)
    return 0.0 if res == 0.0 else res


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _resolve_workspace_path(
    target_path: str | Path,
    *,
    workspace_root: str | Path | None = None,
) -> Path:
    ws_root = (
        Path(workspace_root).expanduser().resolve()
        if workspace_root is not None
        else get_cad_workspace_root()
    )
    raw = Path(os.path.expandvars(str(target_path))).expanduser()
    return ensure_inside_cad_workspace(raw, workspace_root=ws_root)


def _normalize_vec(v: tuple[float, float, float]) -> tuple[float, float, float]:
    norm = math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])
    if norm <= 1e-12:
        raise ValueError("Cannot normalize zero-length vector.")
    return (v[0] / norm, v[1] / norm, v[2] / norm)


def _cross(a: tuple[float, float, float], b: tuple[float, float, float]) -> tuple[float, float, float]:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _build_segment_transform_matrix(
    app: Any,
    start_mm: Sequence[float],
    end_mm: Sequence[float],
) -> tuple[Any, float, list[float]]:
    """Build a 4x4 Inventor ``Matrix`` aligning local +Z along ``start_mm -> end_mm`` (``mm -> cm``)."""
    sx, sy, sz = (_require_finite("start_mm", c) for c in start_mm[:3])
    ex, ey, ez = (_require_finite("end_mm", c) for c in end_mm[:3])
    dx, dy, dz = ex - sx, ey - sy, ez - sz
    length_mm = math.sqrt(dx * dx + dy * dy + dz * dz)
    if length_mm <= 1e-6:
        raise ValueError(
            f"Structural member segment has zero length: start={start_mm}, end={end_mm}."
        )

    z_axis = _normalize_vec((dx, dy, dz))
    # Choose a stable reference up vector non-collinear with z_axis
    ref_up = (0.0, 0.0, 1.0) if abs(z_axis[2]) < 0.9 else (0.0, 1.0, 0.0)
    x_axis = _normalize_vec(_cross(ref_up, z_axis))
    y_axis = _normalize_vec(_cross(z_axis, x_axis))

    # Convert translation from external mm to Inventor internal cm (mm / 10.0)
    tx_cm = mm_to_cm(sx)
    ty_cm = mm_to_cm(sy)
    tz_cm = mm_to_cm(sz)

    cells = [
        x_axis[0], y_axis[0], z_axis[0], tx_cm,
        x_axis[1], y_axis[1], z_axis[1], ty_cm,
        x_axis[2], y_axis[2], z_axis[2], tz_cm,
        0.0, 0.0, 0.0, 1.0,
    ]

    tg = getattr(app, "TransientGeometry", None)
    if tg is None:
        raise RuntimeError("Inventor Application.TransientGeometry is required to build Matrix.")
    matrix = tg.CreateMatrix()
    put_data = getattr(matrix, "PutMatrixData", None)
    if callable(put_data):
        put_data(cells)
    else:
        origin = tg.CreatePoint(tx_cm, ty_cm, tz_cm)
        vx = tg.CreateVector(*x_axis)
        vy = tg.CreateVector(*y_axis)
        vz = tg.CreateVector(*z_axis)
        matrix.SetCoordinateSystem(origin, vx, vy, vz)

    return matrix, length_mm, cells


def _read_prop_safe(doc: Any, name: str, prop_set: str = PROPERTY_SET_USER_DEFINED_NAME) -> str:
    if doc is None:
        return ""
    try:
        res = read_property(doc, name, property_set=prop_set)
        if res.get("exists") and res.get("value") is not None:
            return str(res["value"]).strip()
    except Exception:
        pass
    return ""


# ---------------------------------------------------------------------------
# 1. Weldment SubType Check, Template Resolution & Creation / Conversion
# ---------------------------------------------------------------------------


def is_weldment_document(doc: Any) -> bool:
    """Return True if ``doc`` is an Autodesk Inventor Weldment AssemblyDocument."""
    if doc is None:
        return False
    doc_type = int(getattr(doc, "DocumentType", int(DocumentTypeEnum.kUnknownDocumentObject)))
    if doc_type != int(DocumentTypeEnum.kAssemblyDocumentObject):
        return False

    subtype_id = ""
    doc_sub = getattr(doc, "DocumentSubType", None)
    if doc_sub is not None:
        subtype_id = str(getattr(doc_sub, "DocumentSubTypeID", "") or "").strip()
    if not subtype_id:
        subtype_id = str(getattr(doc, "SubType", "") or "").strip()
    if subtype_id.upper() == WELDMENT_ASSEMBLY_SUBTYPE_GUID.upper():
        return True

    comp_def = getattr(doc, "ComponentDefinition", None)
    if comp_def is not None:
        comp_type = getattr(comp_def, "Type", None)
        if comp_type is not None and int(comp_type) == int(
            ObjectTypeEnum.kWeldmentComponentDefinitionObject
        ):
            return True
        if getattr(comp_def, "Welds", None) is not None:
            return True
    return False


def resolve_weldment_template(
    app: Any = None,
    templates_root: str | Path | None = None,
    *,
    allow_public_fallback: bool = True,
    public_templates_base: str | Path | None = None,
) -> dict[str, Any]:
    """Resolve Metric ``Weldment (ISO).iam`` / ``Weldment.iam`` template path."""
    root_path: Path | None = None
    if templates_root is not None:
        root_path = Path(os.path.expandvars(str(templates_root))).expanduser()
    elif app is not None:
        file_options = getattr(app, "FileOptions", None)
        raw = getattr(file_options, "TemplatesPath", None) if file_options is not None else None
        if raw:
            root_path = Path(str(raw))

    search_dirs = _template_search_dirs(root_path) if root_path is not None else []
    for candidate in WELDMENT_TEMPLATE_CANDIDATES:
        for directory in search_dirs:
            found = _find_named_file(directory, (candidate,))
            if found is not None:
                return {
                    "found": True,
                    "template_path": str(found),
                    "fallback_used": False,
                }

    if allow_public_fallback:
        year = _infer_inventor_year(app=app, templates_root=root_path)
        fallback_base = Path(public_templates_base) if public_templates_base is not None else None
        for directory in _public_metric_fallback_dirs(year, fallback_base):
            found = _find_named_file(directory, WELDMENT_TEMPLATE_CANDIDATES)
            if found is not None:
                return {
                    "found": True,
                    "template_path": str(found),
                    "fallback_used": True,
                }

    return {"found": False, "template_path": None, "fallback_used": False}


def create_weldment_assembly(
    app: Any,
    *,
    template_path: str | Path | None = None,
    convert_active: bool = False,
    weld_bead_material: str | None = None,
    create_visible: bool = True,
) -> tuple[Any, dict[str, Any]]:
    """Create a new Metric Weldment ``.iam`` or convert the active ``.iam`` via Weldment SubType GUID.

    Verified Autodesk Inventor Weldment Assembly SubType GUID:
    ``{28EC8354-9024-440F-A8A2-0E0E55D635B0}``.
    """
    warnings: list[str] = []
    chosen_template: str | None = None
    converted = False

    if convert_active:
        doc = getattr(app, "ActiveDocument", None)
        if doc is None:
            raise RuntimeError("No active AssemblyDocument (.iam) to convert to Weldment.")
        doc_type = int(getattr(doc, "DocumentType", int(DocumentTypeEnum.kUnknownDocumentObject)))
        if doc_type != int(DocumentTypeEnum.kAssemblyDocumentObject):
            raise RuntimeError(
                f"Active document must be an AssemblyDocument (.iam) to convert to Weldment; "
                f"got {document_type_name(doc_type)} ({doc_type})."
            )
        if not is_weldment_document(doc):
            with silent_operation(app):
                doc.SubType = WELDMENT_ASSEMBLY_SUBTYPE_GUID
            converted = True
        units = ensure_mmgs_units(doc)
    else:
        if template_path is not None and str(template_path).strip():
            resolved = Path(os.path.expandvars(str(template_path))).expanduser().resolve()
            if not resolved.is_file():
                raise FileNotFoundError(f"Requested weldment template not found: {resolved}")
            chosen_template = str(resolved)
        else:
            tpl = resolve_weldment_template(app)
            if tpl.get("found"):
                chosen_template = str(tpl["template_path"])
            else:
                # Fallback: create standard metric assembly and assign Weldment SubType GUID
                metric_tpls = resolve_metric_templates(app)
                asm_tpl = (metric_tpls.get("templates") or {}).get("assembly")
                if not asm_tpl:
                    raise FileNotFoundError(
                        "Neither Weldment.iam nor Standard (mm).iam template could be resolved."
                    )
                chosen_template = str(asm_tpl)
                warnings.append(
                    "Weldment (ISO).iam / Weldment.iam template not found; created from Metric "
                    "Assembly template and applied Weldment SubType GUID."
                )

        with silent_operation(app):
            doc = app.Documents.Add(
                int(DocumentTypeEnum.kAssemblyDocumentObject),
                chosen_template,
                bool(create_visible),
            )
        if not is_weldment_document(doc):
            with silent_operation(app):
                doc.SubType = WELDMENT_ASSEMBLY_SUBTYPE_GUID
            converted = True
        units = ensure_mmgs_units(doc)

    # Optional WeldBeadMaterial assignment
    applied_weld_material: str | None = None
    if weld_bead_material and str(weld_bead_material).strip():
        comp_def = getattr(doc, "ComponentDefinition", None)
        mat_assets = getattr(doc, "MaterialAssets", None)
        found_mat = None
        if mat_assets is not None:
            want = str(weld_bead_material).strip().lower()
            for _idx, asset in iter_com_collection(mat_assets):
                name = str(getattr(asset, "DisplayName", "") or getattr(asset, "Name", "") or "")
                if name.strip().lower() == want or want in name.strip().lower():
                    found_mat = asset
                    break
        if found_mat is not None and comp_def is not None and hasattr(comp_def, "WeldBeadMaterial"):
            try:
                comp_def.WeldBeadMaterial = found_mat
                applied_weld_material = str(
                    getattr(found_mat, "DisplayName", "") or getattr(found_mat, "Name", "")
                )
            except Exception as exc:
                warnings.append(f"Could not assign WeldBeadMaterial '{weld_bead_material}': {exc}")
        else:
            warnings.append(
                f"WeldBeadMaterial '{weld_bead_material}' not found in document MaterialAssets; left default."
            )

    is_weld = is_weldment_document(doc)
    meta = {
        "ok": is_weld,
        "document_type": "WeldmentAssembly" if is_weld else "Assembly",
        "is_weldment": is_weld,
        "subtype_guid": WELDMENT_ASSEMBLY_SUBTYPE_GUID,
        "converted_from_assembly": converted,
        "display_name": str(getattr(doc, "DisplayName", "") or ""),
        "full_file_name": str(getattr(doc, "FullFileName", "") or ""),
        "template_path": chosen_template,
        "weld_bead_material": applied_weld_material,
        "units": units,
        "warnings": warnings,
        "stv_references": ["E09 (Weld calculation/sizing)", "C06 (Weld drawing symbols)"],
    }
    return doc, meta


# ---------------------------------------------------------------------------
# 2. Parametric Structural Frame Profile Geometry & Member Builder
# ---------------------------------------------------------------------------


def compute_profile_section_geometry(
    profile_type: str,
    dimensions_mm: Mapping[str, Any],
) -> dict[str, Any]:
    """Validate structural profile parameters (mm) and compute exact 2D section contours & area."""
    if not isinstance(profile_type, str) or not profile_type.strip():
        raise ValueError("profile_type must be a non-empty string.")
    key = re.sub(r"[\s\-]+", "_", profile_type.strip().lower())
    canonical = PROFILE_TYPE_ALIASES.get(key)
    if canonical is None:
        supported = sorted(set(PROFILE_TYPE_ALIASES.values()))
        raise ValueError(f"Unsupported structural profile_type '{profile_type}'. Supported: {supported}.")

    dims = dict(dimensions_mm or {})

    if canonical in {"rectangular_tube", "square_tube"}:
        w = _require_pos("width_mm", dims.get("width_mm", dims.get("b_mm")))
        h = (
            w
            if canonical == "square_tube" and dims.get("height_mm", dims.get("h_mm")) is None
            else _require_pos("height_mm", dims.get("height_mm", dims.get("h_mm")))
        )
        t = _require_pos("wall_thickness_mm", dims.get("wall_thickness_mm", dims.get("thickness_mm", dims.get("t_mm"))))
        if 2.0 * t >= min(w, h):
            raise ValueError(
                f"wall_thickness_mm ({t}) must be strictly less than half of min(width_mm, height_mm) ({min(w, h) / 2.0})."
            )
        hw, hh = w / 2.0, h / 2.0
        ihw, ihh = hw - t, hh - t
        outer = [(-hw, -hh), (hw, -hh), (hw, hh), (-hw, hh)]
        inner = [(-ihw, -ihh), (ihw, -ihh), (ihw, ihh), (-ihw, ihh)]
        area = w * h - (w - 2.0 * t) * (h - 2.0 * t)
        prefix = "SHS" if canonical == "square_tube" else "RHS"
        designation = f"{prefix} {w:g}x{h:g}x{t:g}"
        return {
            "profile_type": canonical,
            "designation": designation,
            "dimensions_mm": {"width_mm": w, "height_mm": h, "wall_thickness_mm": t},
            "is_circular": False,
            "outer_loop_mm": outer,
            "inner_loop_mm": inner,
            "area_mm2": _round(area, 4),
        }

    if canonical == "round_pipe":
        od = _require_pos("outer_diameter_mm", dims.get("outer_diameter_mm", dims.get("diameter_mm", dims.get("od_mm"))))
        t = _require_pos("wall_thickness_mm", dims.get("wall_thickness_mm", dims.get("thickness_mm", dims.get("t_mm"))))
        if 2.0 * t >= od:
            raise ValueError(
                f"wall_thickness_mm ({t}) must be strictly less than outer_diameter_mm / 2 ({od / 2.0})."
            )
        id_mm = od - 2.0 * t
        area = (math.pi / 4.0) * (od * od - id_mm * id_mm)
        designation = f"PIPE OD{od:g}x{t:g}"
        return {
            "profile_type": canonical,
            "designation": designation,
            "dimensions_mm": {
                "outer_diameter_mm": od,
                "inner_diameter_mm": id_mm,
                "wall_thickness_mm": t,
            },
            "is_circular": True,
            "outer_radius_mm": od / 2.0,
            "inner_radius_mm": id_mm / 2.0,
            "outer_loop_mm": [],
            "inner_loop_mm": [],
            "area_mm2": _round(area, 4),
        }

    if canonical == "angle_l":
        a = _require_pos("leg_a_mm", dims.get("leg_a_mm", dims.get("width_mm", dims.get("a_mm"))))
        b = (
            a
            if dims.get("leg_b_mm", dims.get("height_mm", dims.get("b_mm"))) is None
            else _require_pos("leg_b_mm", dims.get("leg_b_mm", dims.get("height_mm", dims.get("b_mm"))))
        )
        t = _require_pos("thickness_mm", dims.get("thickness_mm", dims.get("wall_thickness_mm", dims.get("t_mm"))))
        if t >= min(a, b):
            raise ValueError(f"Angle thickness_mm ({t}) must be < min(leg_a_mm, leg_b_mm) ({min(a, b)}).")
        # Origin at heel (0, 0)
        outer = [(0.0, 0.0), (a, 0.0), (a, t), (t, t), (t, b), (0.0, b)]
        area = (a + b - t) * t
        designation = f"L{a:g}x{b:g}x{t:g}"
        return {
            "profile_type": canonical,
            "designation": designation,
            "dimensions_mm": {"leg_a_mm": a, "leg_b_mm": b, "thickness_mm": t},
            "is_circular": False,
            "outer_loop_mm": outer,
            "inner_loop_mm": [],
            "area_mm2": _round(area, 4),
        }

    if canonical == "channel_u":
        h = _require_pos("height_mm", dims.get("height_mm", dims.get("h_mm")))
        b = _require_pos("flange_width_mm", dims.get("flange_width_mm", dims.get("width_mm", dims.get("b_mm"))))
        tw = _require_pos("web_thickness_mm", dims.get("web_thickness_mm", dims.get("thickness_mm", dims.get("tw_mm"))))
        tf = _require_pos("flange_thickness_mm", dims.get("flange_thickness_mm", tw))
        if tw >= b or 2.0 * tf >= h:
            raise ValueError(
                f"Invalid U/C-channel thicknesses: web_thickness_mm ({tw}) must be < flange_width_mm ({b}) "
                f"and 2*flange_thickness_mm ({2*tf}) < height_mm ({h})."
            )
        hh = h / 2.0
        # Centered vertically around Y=0, web back along X=0
        outer = [
            (0.0, -hh),
            (b, -hh),
            (b, -hh + tf),
            (tw, -hh + tf),
            (tw, hh - tf),
            (b, hh - tf),
            (b, hh),
            (0.0, hh),
        ]
        area = h * tw + 2.0 * (b - tw) * tf
        designation = f"U{h:g}x{b:g}x{tw:g}"
        return {
            "profile_type": canonical,
            "designation": designation,
            "dimensions_mm": {
                "height_mm": h,
                "flange_width_mm": b,
                "web_thickness_mm": tw,
                "flange_thickness_mm": tf,
            },
            "is_circular": False,
            "outer_loop_mm": outer,
            "inner_loop_mm": [],
            "area_mm2": _round(area, 4),
        }

    # i_beam / h_beam
    h = _require_pos("height_mm", dims.get("height_mm", dims.get("h_mm")))
    b = _require_pos("flange_width_mm", dims.get("flange_width_mm", dims.get("width_mm", dims.get("b_mm"))))
    tw = _require_pos("web_thickness_mm", dims.get("web_thickness_mm", dims.get("thickness_mm", dims.get("tw_mm"))))
    tf = _require_pos("flange_thickness_mm", dims.get("flange_thickness_mm", tw))
    if tw >= b or 2.0 * tf >= h:
        raise ValueError(
            f"Invalid I/H-beam thicknesses: web_thickness_mm ({tw}) must be < flange_width_mm ({b}) "
            f"and 2*flange_thickness_mm ({2*tf}) < height_mm ({h})."
        )
    hb, hh, htw = b / 2.0, h / 2.0, tw / 2.0
    outer = [
        (-hb, -hh),
        (hb, -hh),
        (hb, -hh + tf),
        (htw, -hh + tf),
        (htw, hh - tf),
        (hb, hh - tf),
        (hb, hh),
        (-hb, hh),
        (-hb, hh - tf),
        (-htw, hh - tf),
        (-htw, -hh + tf),
        (-hb, -hh + tf),
    ]
    area = 2.0 * b * tf + (h - 2.0 * tf) * tw
    prefix = "H" if canonical == "h_beam" else "I"
    designation = f"{prefix}{h:g}x{b:g}x{tw:g}x{tf:g}"
    return {
        "profile_type": canonical,
        "designation": designation,
        "dimensions_mm": {
            "height_mm": h,
            "flange_width_mm": b,
            "web_thickness_mm": tw,
            "flange_thickness_mm": tf,
        },
        "is_circular": False,
        "outer_loop_mm": outer,
        "inner_loop_mm": [],
        "area_mm2": _round(area, 4),
    }


def _sketch_profile_on_plane(app: Any, sketch: Any, section: Mapping[str, Any]) -> int:
    """Draw structural profile closed loop(s) on ``sketch`` converting every coordinate ``mm -> cm``."""
    tg = getattr(app, "TransientGeometry", None)
    if tg is None:
        raise RuntimeError("Inventor Application.TransientGeometry is required.")
    entity_count = 0

    if section.get("is_circular"):
        circles = sketch.SketchCircles
        center = tg.CreatePoint2d(0.0, 0.0)
        # Convert outer & inner radii mm -> cm (mm / 10.0)
        circles.AddByCenterRadius(center, mm_to_cm(float(section["outer_radius_mm"])))
        entity_count += 1
        if section.get("inner_radius_mm"):
            circles.AddByCenterRadius(center, mm_to_cm(float(section["inner_radius_mm"])))
            entity_count += 1
        return entity_count

    lines = sketch.SketchLines
    for loop_key in ("outer_loop_mm", "inner_loop_mm"):
        pts = section.get(loop_key) or []
        if len(pts) < 3:
            continue
        # Convert every 2D profile vertex from external mm -> internal Inventor cm
        pts_cm = [tg.CreatePoint2d(mm_to_cm(x), mm_to_cm(y)) for x, y in pts]
        n = len(pts_cm)
        for idx in range(n):
            lines.AddByTwoPoints(pts_cm[idx], pts_cm[(idx + 1) % n])
            entity_count += 1
    return entity_count


def _extrude_profile_member(
    app: Any,
    part_doc: Any,
    section: Mapping[str, Any],
    length_mm: float,
    *,
    feature_name: str = "StructuralMember",
    operation: int = int(PartFeatureOperationEnum.kNewBodyOperation),
) -> Any:
    """Sketch a structural section on XY Plane and extrude along +Z by ``length_mm`` (``mm -> cm``)."""
    comp_def = getattr(part_doc, "ComponentDefinition", None)
    if comp_def is None:
        raise RuntimeError("PartDocument.ComponentDefinition is unavailable.")
    xy_plane = comp_def.WorkPlanes.Item(3)  # 1=YZ, 2=XZ, 3=XY (1-based)

    def _build() -> Any:
        sketch = comp_def.Sketches.Add(xy_plane)
        sketch.Name = f"{feature_name}_Profile"
        _sketch_profile_on_plane(app, sketch, section)
        profile = sketch.Profiles.AddForSolid()

        extrudes = comp_def.Features.ExtrudeFeatures
        length_cm = mm_to_cm(length_mm)  # mm -> Inventor internal cm (mm / 10.0)
        create_def = getattr(extrudes, "CreateExtrudeDefinition", None)
        if callable(create_def):
            defn = create_def(profile, int(operation))
            defn.SetDistanceExtent(
                length_cm,
                int(PartFeatureExtentDirectionEnum.kPositiveExtentDirection),
            )
            feat = extrudes.Add(defn)
        else:
            feat = extrudes.AddByDistanceExtent(
                profile,
                length_cm,
                int(PartFeatureExtentDirectionEnum.kPositiveExtentDirection),
                int(operation),
            )
        try:
            feat.Name = feature_name
        except Exception:
            pass
        return feat

    if getattr(app, "TransactionManager", None) is not None:
        with inventor_transaction(app, part_doc, f"Create {feature_name}"):
            feat = _build()
    else:
        feat = _build()

    update2 = getattr(part_doc, "Update2", None)
    if callable(update2):
        update2(True)
    return feat


def create_weldment_profile(
    app: Any,
    output_path: str | Path,
    *,
    profile_type: str,
    dimensions_mm: Mapping[str, Any],
    properties: Mapping[str, Any] | None = None,
    template_path: str | Path | None = None,
    workspace_root: str | Path | None = None,
) -> dict[str, Any]:
    """Create and save a reusable parametric structural profile ``.ipt`` strictly inside ``CAD-Workspace\\Inventor``.

    1-to-1 functional parity with ``sw_weldment.create_weldment_profile``.
    """
    section = compute_profile_section_geometry(profile_type, dimensions_mm)
    target = _resolve_workspace_path(output_path, workspace_root=workspace_root)
    if target.suffix.casefold() != ".ipt":
        raise ValueError("Inventor weldment profile output must use the .ipt extension.")
    target.parent.mkdir(parents=True, exist_ok=True)

    if template_path is not None and str(template_path).strip():
        chosen_tpl = str(Path(os.path.expandvars(str(template_path))).expanduser().resolve())
    else:
        tpl_info = resolve_metric_templates(app)
        chosen_tpl = (tpl_info.get("templates") or {}).get("part") or ""

    with silent_operation(app):
        part_doc = app.Documents.Add(int(DocumentTypeEnum.kPartDocumentObject), chosen_tpl, False)

    ensure_mmgs_units(part_doc)
    comp_def = part_doc.ComponentDefinition
    xy_plane = comp_def.WorkPlanes.Item(3)
    with inventor_transaction(app, part_doc, f"Create Profile {section['designation']}"):
        sketch = comp_def.Sketches.Add(xy_plane)
        sketch.Name = f"Profile_{section['profile_type']}"
        entity_count = _sketch_profile_on_plane(app, sketch, section)

    custom_props: dict[str, Any] = {
        "ProfileType": section["profile_type"],
        "ProfileDesignation": section["designation"],
        "CrossSectionAreaMm2": str(section["area_mm2"]),
        **dict(properties or {}),
    }
    set_properties(
        part_doc,
        custom_props,
        app=app,
        property_set=PROPERTY_SET_USER_DEFINED_NAME,
        save=False,
    )
    set_properties(
        part_doc,
        {"Description": section["designation"]},
        app=app,
        property_set=PROPERTY_SET_DESIGN_TRACKING_NAME,
        save=False,
    )

    with silent_operation(app):
        part_doc.SaveAs(str(target), False)
    close_fn = getattr(part_doc, "Close", None)
    if callable(close_fn):
        try:
            close_fn(True)
        except Exception:
            pass

    if not target.is_file() or target.stat().st_size == 0:
        raise RuntimeError(f"Weldment profile .ipt was not written to disk: {target}")

    return {
        "ok": True,
        "path": str(target),
        "profile_type": section["profile_type"],
        "designation": section["designation"],
        "area_mm2": section["area_mm2"],
        "sketch_entity_count": entity_count,
        "size_bytes": target.stat().st_size,
        "sha256": _sha256_file(target),
        "properties": custom_props,
    }


def create_structural_member(
    app: Any,
    doc: Any = None,
    *,
    profile_type: str,
    dimensions_mm: Mapping[str, Any],
    segments_mm: Sequence[Mapping[str, Any]],
    miter_start_deg: float = 0.0,
    miter_end_deg: float = 0.0,
    trim_type: str = "miter",
    material_name: str | None = None,
    member_name: str | None = None,
    output_dir: str | Path | None = None,
    place_in_assembly: bool = True,
    part_template_path: str | Path | None = None,
    workspace_root: str | Path | None = None,
) -> dict[str, Any]:
    """Generate parametric structural frame member(s) along 3D skeleton path segments (``mm -> cm``).

    Supports both:
    - Active Weldment / AssemblyDocument (``.iam``): creates a dedicated member ``.ipt``
      for each 3D segment (converting profile & extrusion length ``mm -> cm``), stamps
      cut-list metadata iProperties, saves strictly inside ``CAD-Workspace\\Inventor``,
      and places each member at its exact 3D segment origin & orientation via a 4x4 ``Matrix``.
    - Active PartDocument (``.ipt``): adds each structural member as a new solid body
      (``kNewBodyOperation``) with cut-list metadata iProperties.
    """
    target_doc = doc if doc is not None else getattr(app, "ActiveDocument", None)
    if target_doc is None:
        raise RuntimeError(
            "No active Autodesk Inventor Weldment/Assembly or Part document is open."
        )

    trim_key = str(trim_type or "miter").strip().lower()
    if trim_key not in TRIM_TYPES:
        raise ValueError(f"Unsupported trim_type '{trim_type}'. Supported: {sorted(TRIM_TYPES)}.")

    section = compute_profile_section_geometry(profile_type, dimensions_mm)
    if not isinstance(segments_mm, (list, tuple)) or not segments_mm:
        raise ValueError("segments_mm must be a non-empty list of 3D segment dicts ({start_mm, end_mm}).")

    # Pre-validate all segments before creating any files/features
    validated_segments: list[dict[str, Any]] = []
    for idx, seg in enumerate(segments_mm, start=1):
        if not isinstance(seg, Mapping):
            raise ValueError(f"segments_mm[{idx - 1}] must be a dict with 'start_mm' and 'end_mm'.")
        start = seg.get("start_mm")
        end = seg.get("end_mm")
        if not isinstance(start, (list, tuple)) or len(start) < 3 or not isinstance(end, (list, tuple)) or len(end) < 3:
            raise ValueError(f"segments_mm[{idx - 1}] requires 3D coordinates start_mm=[x,y,z] and end_mm=[x,y,z].")
        s_xyz = [_require_finite("start_mm", c) for c in start[:3]]
        e_xyz = [_require_finite("end_mm", c) for c in end[:3]]
        seg_len = math.dist(s_xyz, e_xyz)
        if seg_len <= 1e-6:
            raise ValueError(f"segments_mm[{idx - 1}] has zero length.")
        ms = _require_finite("miter_start_deg", seg.get("miter_start_deg", miter_start_deg))
        me = _require_finite("miter_end_deg", seg.get("miter_end_deg", miter_end_deg))
        if abs(ms) >= 85.0 or abs(me) >= 85.0:
            raise ValueError("Miter angles must be strictly within (-85, 85) degrees.")
        base_lbl = str(seg.get("name") or f"{member_name or section['profile_type']}_{idx:02d}").strip()
        validated_segments.append(
            {
                "index": idx,
                "name": base_lbl,
                "start_mm": s_xyz,
                "end_mm": e_xyz,
                "length_mm": seg_len,
                "miter_start_deg": ms,
                "miter_end_deg": me,
                "trim_type": str(seg.get("trim_type") or trim_key).strip().lower(),
            }
        )

    doc_type = int(getattr(target_doc, "DocumentType", int(DocumentTypeEnum.kUnknownDocumentObject)))
    members_created: list[dict[str, Any]] = []

    if doc_type == int(DocumentTypeEnum.kAssemblyDocumentObject):
        # Determine member save directory strictly inside CAD-Workspace\Inventor
        if output_dir is not None and str(output_dir).strip():
            member_dir = _resolve_workspace_path(output_dir, workspace_root=workspace_root)
        else:
            asm_full = str(getattr(target_doc, "FullFileName", "") or "").strip()
            if asm_full:
                member_dir = _resolve_workspace_path(
                    Path(asm_full).parent / "FrameMembers",
                    workspace_root=workspace_root,
                )
            else:
                member_dir = _resolve_workspace_path("FrameMembers", workspace_root=workspace_root)
        member_dir.mkdir(parents=True, exist_ok=True)

        if part_template_path is not None and str(part_template_path).strip():
            chosen_part_tpl = str(Path(os.path.expandvars(str(part_template_path))).expanduser().resolve())
        else:
            tpl_info = resolve_metric_templates(app)
            chosen_part_tpl = (tpl_info.get("templates") or {}).get("part") or ""

        asm_def = getattr(target_doc, "ComponentDefinition", None)
        occurrences = getattr(asm_def, "Occurrences", None) if asm_def is not None else None

        for seg in validated_segments:
            safe_stem = re.sub(r"[^A-Za-z0-9_\-]+", "_", seg["name"]).strip("_") or f"Member_{seg['index']:02d}"
            part_path = _resolve_workspace_path(member_dir / f"{safe_stem}.ipt", workspace_root=workspace_root)

            with silent_operation(app):
                part_doc = app.Documents.Add(int(DocumentTypeEnum.kPartDocumentObject), chosen_part_tpl, False)
            ensure_mmgs_units(part_doc)

            _extrude_profile_member(
                app,
                part_doc,
                section,
                seg["length_mm"],
                feature_name=safe_stem,
                operation=int(PartFeatureOperationEnum.kNewBodyOperation),
            )

            cut_props = {
                "ProfileType": section["profile_type"],
                "ProfileDesignation": section["designation"],
                "CutLengthMm": f"{seg['length_mm']:.3f}",
                "MiterStartDeg": f"{seg['miter_start_deg']:.2f}",
                "MiterEndDeg": f"{seg['miter_end_deg']:.2f}",
                "TrimType": seg["trim_type"],
                "CrossSectionAreaMm2": f"{section['area_mm2']:.4f}",
            }
            set_properties(
                part_doc,
                cut_props,
                app=app,
                property_set=PROPERTY_SET_USER_DEFINED_NAME,
                save=False,
            )
            dt_props: dict[str, Any] = {
                "Part Number": safe_stem,
                "Description": f"{section['designation']} L={seg['length_mm']:.1f}mm",
            }
            if material_name:
                dt_props["Material"] = str(material_name)
            set_properties(
                part_doc,
                dt_props,
                app=app,
                property_set=PROPERTY_SET_DESIGN_TRACKING_NAME,
                save=False,
            )

            with silent_operation(app):
                part_doc.SaveAs(str(part_path), False)

            occ_name = None
            matrix_cells: list[float] | None = None
            if place_in_assembly and occurrences is not None:
                matrix, _seg_len, matrix_cells = _build_segment_transform_matrix(
                    app, seg["start_mm"], seg["end_mm"]
                )

                def _place() -> Any:
                    occ = occurrences.Add(str(part_path), matrix)
                    try:
                        occ.Grounded = True
                    except Exception:
                        pass
                    return occ

                if getattr(app, "TransactionManager", None) is not None:
                    with inventor_transaction(app, target_doc, f"Place {safe_stem}"):
                        occ = _place()
                else:
                    occ = _place()
                occ_name = str(getattr(occ, "Name", safe_stem) or safe_stem)

            close_fn = getattr(part_doc, "Close", None)
            if callable(close_fn):
                try:
                    close_fn(True)
                except Exception:
                    pass

            members_created.append(
                {
                    "index": seg["index"],
                    "name": safe_stem,
                    "occurrence_name": occ_name,
                    "part_path": str(part_path),
                    "profile_type": section["profile_type"],
                    "designation": section["designation"],
                    "length_mm": _round(seg["length_mm"], 4),
                    "length_cm": _round(mm_to_cm(seg["length_mm"]), 6),
                    "start_mm": seg["start_mm"],
                    "end_mm": seg["end_mm"],
                    "miter_start_deg": seg["miter_start_deg"],
                    "miter_end_deg": seg["miter_end_deg"],
                    "trim_type": seg["trim_type"],
                    "area_mm2": section["area_mm2"],
                    "transform_cm": matrix_cells,
                }
            )

        update2 = getattr(target_doc, "Update2", None)
        if callable(update2):
            update2(True)

    elif doc_type == int(DocumentTypeEnum.kPartDocumentObject):
        for seg in validated_segments:
            safe_name = re.sub(r"[^A-Za-z0-9_\-]+", "_", seg["name"]).strip("_") or f"Member_{seg['index']:02d}"
            _extrude_profile_member(
                app,
                target_doc,
                section,
                seg["length_mm"],
                feature_name=safe_name,
                operation=int(PartFeatureOperationEnum.kNewBodyOperation),
            )
            members_created.append(
                {
                    "index": seg["index"],
                    "name": safe_name,
                    "profile_type": section["profile_type"],
                    "designation": section["designation"],
                    "length_mm": _round(seg["length_mm"], 4),
                    "length_cm": _round(mm_to_cm(seg["length_mm"]), 6),
                    "start_mm": seg["start_mm"],
                    "end_mm": seg["end_mm"],
                    "miter_start_deg": seg["miter_start_deg"],
                    "miter_end_deg": seg["miter_end_deg"],
                    "trim_type": seg["trim_type"],
                    "area_mm2": section["area_mm2"],
                }
            )
        set_properties(
            target_doc,
            {
                "ProfileType": section["profile_type"],
                "ProfileDesignation": section["designation"],
                "TrimType": trim_key,
            },
            app=app,
            property_set=PROPERTY_SET_USER_DEFINED_NAME,
            save=False,
        )
    else:
        raise RuntimeError(
            f"create_structural_member requires an Assembly/Weldment (.iam) or Part (.ipt); "
            f"got {document_type_name(doc_type)} ({doc_type})."
        )

    return {
        "ok": True,
        "document": str(getattr(target_doc, "DisplayName", "") or ""),
        "is_weldment": is_weldment_document(target_doc),
        "profile": section,
        "member_count": len(members_created),
        "total_length_mm": _round(sum(m["length_mm"] for m in members_created), 4),
        "members": members_created,
    }


# ---------------------------------------------------------------------------
# 3. Cut-List Extraction, Property Updates & CSV Export (sw_weldment parity)
# ---------------------------------------------------------------------------


def _range_box_spans_mm(box: Any) -> list[float] | None:
    if box is None:
        return None
    lo = getattr(box, "MinPoint", None)
    hi = getattr(box, "MaxPoint", None)
    if lo is None or hi is None:
        return None
    try:
        spans_cm = [
            abs(float(hi.X) - float(lo.X)),
            abs(float(hi.Y) - float(lo.Y)),
            abs(float(hi.Z) - float(lo.Z)),
        ]
    except Exception:
        return None
    if not all(math.isfinite(s) for s in spans_cm):
        return None
    # Convert Inventor cm -> MMGS mm (cm * 10.0)
    return [_round(cm_to_mm(s), 4) or 0.0 for s in spans_cm]


def _extract_mass_kg(obj_or_doc: Any) -> float | None:
    mp = getattr(obj_or_doc, "MassProperties", None)
    if mp is None:
        cd = getattr(obj_or_doc, "ComponentDefinition", None)
        mp = getattr(cd, "MassProperties", None) if cd is not None else None
    if mp is None:
        return None
    try:
        val = float(getattr(mp, "Mass", None))
        return _round(val, 6) if math.isfinite(val) else None
    except Exception:
        return None


def extract_cut_list(
    doc: Any,
    *,
    group_identical: bool = True,
) -> dict[str, Any]:
    """Extract structured weldment cut-list (profile, length in ``mm``, miters, material, qty, mass).

    1-to-1 parity with ``sw_weldment`` cut-list grouping: identical members sharing
    ``(profile_designation, length_mm, miter_start_deg, miter_end_deg, material)``
    are grouped with accurate ``quantity``, ``total_length_mm``, and ``total_mass_kg``.
    """
    if doc is None:
        raise RuntimeError("No active Autodesk Inventor document provided for cut-list extraction.")

    doc_type = int(getattr(doc, "DocumentType", int(DocumentTypeEnum.kUnknownDocumentObject)))
    comp_def = getattr(doc, "ComponentDefinition", None)
    if comp_def is None:
        raise RuntimeError("Document.ComponentDefinition is unavailable.")

    raw_members: list[dict[str, Any]] = []

    if doc_type == int(DocumentTypeEnum.kAssemblyDocumentObject):
        occurrences = getattr(comp_def, "Occurrences", None)
        if occurrences is not None:
            for _idx, occ in iter_com_collection(occurrences):
                if bool(getattr(occ, "Suppressed", False)):
                    continue
                occ_name = str(getattr(occ, "Name", "") or "")
                occ_def = getattr(occ, "Definition", None)
                ref_doc = getattr(occ_def, "Document", None) if occ_def is not None else None
                file_path = str(getattr(ref_doc, "FullFileName", "") or "")

                profile_type = _read_prop_safe(ref_doc, "ProfileType", PROPERTY_SET_USER_DEFINED_NAME)
                designation = (
                    _read_prop_safe(ref_doc, "ProfileDesignation", PROPERTY_SET_USER_DEFINED_NAME)
                    or _read_prop_safe(ref_doc, "Description", PROPERTY_SET_DESIGN_TRACKING_NAME)
                    or Path(file_path).stem
                    or occ_name
                )
                material = (
                    _read_prop_safe(ref_doc, "Material", PROPERTY_SET_DESIGN_TRACKING_NAME)
                    or str(getattr(getattr(ref_doc, "ActiveMaterial", None), "DisplayName", "") or "")
                )

                raw_len = _read_prop_safe(ref_doc, "CutLengthMm", PROPERTY_SET_USER_DEFINED_NAME)
                spans_mm = _range_box_spans_mm(getattr(occ, "RangeBox", None))
                if spans_mm is None and occ_def is not None:
                    spans_mm = _range_box_spans_mm(getattr(occ_def, "RangeBox", None))

                length_mm: float | None = None
                if raw_len:
                    try:
                        length_mm = _round(float(raw_len.replace(",", ".")), 4)
                    except ValueError:
                        length_mm = None
                if length_mm is None and spans_mm is not None:
                    length_mm = _round(max(spans_mm), 4)

                def _parse_deg(prop_key: str) -> float:
                    val = _read_prop_safe(ref_doc, prop_key, PROPERTY_SET_USER_DEFINED_NAME)
                    try:
                        return float(val.replace(",", ".")) if val else 0.0
                    except ValueError:
                        return 0.0

                miter_start = _parse_deg("MiterStartDeg")
                miter_end = _parse_deg("MiterEndDeg")
                trim = _read_prop_safe(ref_doc, "TrimType", PROPERTY_SET_USER_DEFINED_NAME) or "miter"
                unit_mass = _extract_mass_kg(occ)
                if unit_mass is None and ref_doc is not None:
                    unit_mass = _extract_mass_kg(ref_doc)

                raw_members.append(
                    {
                        "member_name": occ_name,
                        "file_path": file_path,
                        "profile_type": profile_type or "structural_member",
                        "profile_designation": designation,
                        "length_mm": length_mm or 0.0,
                        "miter_start_deg": _round(miter_start, 2) or 0.0,
                        "miter_end_deg": _round(miter_end, 2) or 0.0,
                        "trim_type": trim,
                        "material": material,
                        "unit_mass_kg": unit_mass,
                        "bounding_box_spans_mm": spans_mm,
                    }
                )
    elif doc_type == int(DocumentTypeEnum.kPartDocumentObject):
        bodies = getattr(comp_def, "SurfaceBodies", None)
        profile_type = _read_prop_safe(doc, "ProfileType", PROPERTY_SET_USER_DEFINED_NAME) or "solid_body"
        designation = (
            _read_prop_safe(doc, "ProfileDesignation", PROPERTY_SET_USER_DEFINED_NAME)
            or str(getattr(doc, "DisplayName", "") or "")
        )
        material = _read_prop_safe(doc, "Material", PROPERTY_SET_DESIGN_TRACKING_NAME)
        trim = _read_prop_safe(doc, "TrimType", PROPERTY_SET_USER_DEFINED_NAME) or "miter"
        if bodies is not None:
            for idx, body in iter_com_collection(bodies):
                spans_mm = _range_box_spans_mm(getattr(body, "RangeBox", None))
                length_mm = _round(max(spans_mm), 4) if spans_mm else 0.0
                raw_members.append(
                    {
                        "member_name": str(getattr(body, "Name", f"Solid{idx}") or f"Solid{idx}"),
                        "file_path": str(getattr(doc, "FullFileName", "") or ""),
                        "profile_type": profile_type,
                        "profile_designation": designation,
                        "length_mm": length_mm or 0.0,
                        "miter_start_deg": 0.0,
                        "miter_end_deg": 0.0,
                        "trim_type": trim,
                        "material": material,
                        "unit_mass_kg": None,
                        "bounding_box_spans_mm": spans_mm,
                    }
                )
    else:
        raise ValueError(
            f"Cut-list extraction supports Weldment/Assembly (.iam) and Part (.ipt); got {document_type_name(doc_type)}."
        )

    items: list[dict[str, Any]] = []
    if group_identical:
        grouped: dict[tuple[Any, ...], dict[str, Any]] = {}
        for m in raw_members:
            key = (
                str(m["profile_designation"]).casefold(),
                int(round(float(m["length_mm"]) * 1000.0)),  # micron grouping key (sw_weldment parity)
                int(round(float(m["miter_start_deg"]) * 100.0)),
                int(round(float(m["miter_end_deg"]) * 100.0)),
                str(m["material"]).casefold(),
            )
            if key in grouped:
                entry = grouped[key]
                entry["quantity"] += 1
                entry["member_names"].append(m["member_name"])
                entry["total_length_mm"] = _round(entry["length_mm"] * entry["quantity"], 4)
                if entry["unit_mass_kg"] is not None:
                    entry["total_mass_kg"] = _round(entry["unit_mass_kg"] * entry["quantity"], 6)
            else:
                unit_m = m["unit_mass_kg"]
                grouped[key] = {
                    "item": 0,
                    "profile_type": m["profile_type"],
                    "profile_designation": m["profile_designation"],
                    "length_mm": m["length_mm"],
                    "miter_start_deg": m["miter_start_deg"],
                    "miter_end_deg": m["miter_end_deg"],
                    "trim_type": m["trim_type"],
                    "material": m["material"],
                    "quantity": 1,
                    "total_length_mm": m["length_mm"],
                    "unit_mass_kg": unit_m,
                    "total_mass_kg": unit_m,
                    "member_names": [m["member_name"]],
                    "file_path": m["file_path"],
                }
        ordered = sorted(
            grouped.values(),
            key=lambda r: (str(r["profile_designation"]).casefold(), -float(r["length_mm"])),
        )
        for idx, row in enumerate(ordered, start=1):
            row["item"] = idx
            items.append(row)
    else:
        for idx, m in enumerate(raw_members, start=1):
            items.append(
                {
                    "item": idx,
                    "profile_type": m["profile_type"],
                    "profile_designation": m["profile_designation"],
                    "length_mm": m["length_mm"],
                    "miter_start_deg": m["miter_start_deg"],
                    "miter_end_deg": m["miter_end_deg"],
                    "trim_type": m["trim_type"],
                    "material": m["material"],
                    "quantity": 1,
                    "total_length_mm": m["length_mm"],
                    "unit_mass_kg": m["unit_mass_kg"],
                    "total_mass_kg": m["unit_mass_kg"],
                    "member_names": [m["member_name"]],
                    "file_path": m["file_path"],
                }
            )

    masses = [float(i["total_mass_kg"]) for i in items if i.get("total_mass_kg") is not None]
    return {
        "ok": True,
        "document": str(getattr(doc, "DisplayName", "") or ""),
        "is_weldment": is_weldment_document(doc),
        "grouped": bool(group_identical),
        "unique_item_count": len(items),
        "total_member_count": sum(int(i["quantity"]) for i in items),
        "total_length_mm": _round(sum(float(i["total_length_mm"]) for i in items), 4),
        "total_mass_kg": _round(sum(masses), 6) if masses else None,
        "items": items,
    }


def set_cut_list_properties(
    app: Any,
    doc: Any,
    properties: Mapping[str, Any],
) -> dict[str, Any]:
    """Write custom cut-list metadata properties across weldment member documents with readback."""
    if not properties:
        raise ValueError("Cut-list properties dictionary must not be empty.")
    target_doc = doc if doc is not None else getattr(app, "ActiveDocument", None)
    if target_doc is None:
        raise RuntimeError("No active document available for set_cut_list_properties.")

    doc_type = int(getattr(target_doc, "DocumentType", int(DocumentTypeEnum.kUnknownDocumentObject)))
    updated_targets: list[dict[str, Any]] = []

    if doc_type == int(DocumentTypeEnum.kAssemblyDocumentObject):
        comp_def = target_doc.ComponentDefinition
        seen_docs: set[int] = set()
        for _idx, occ in iter_com_collection(comp_def.Occurrences):
            occ_def = getattr(occ, "Definition", None)
            ref_doc = getattr(occ_def, "Document", None) if occ_def is not None else None
            if ref_doc is None or id(ref_doc) in seen_docs:
                continue
            seen_docs.add(id(ref_doc))
            res = set_properties(
                ref_doc,
                dict(properties),
                app=app,
                property_set=PROPERTY_SET_USER_DEFINED_NAME,
                save=False,
            )
            updated_targets.append(
                {
                    "document": str(getattr(ref_doc, "DisplayName", "") or ""),
                    "ok": bool(res.get("ok")),
                    "written_count": len(properties),
                }
            )
    else:
        res = set_properties(
            target_doc,
            dict(properties),
            app=app,
            property_set=PROPERTY_SET_USER_DEFINED_NAME,
            save=False,
        )
        updated_targets.append(
            {
                "document": str(getattr(target_doc, "DisplayName", "") or ""),
                "ok": bool(res.get("ok")),
                "written_count": len(properties),
            }
        )

    return {
        "ok": all(item["ok"] for item in updated_targets),
        "updated_count": len(updated_targets),
        "targets": updated_targets,
    }


def export_cut_list_csv(
    cut_list_result: Mapping[str, Any],
    output_path: str | Path,
    *,
    overwrite: bool = False,
    workspace_root: str | Path | None = None,
) -> dict[str, Any]:
    """Export weldment cut-list to UTF-8-SIG CSV strictly inside ``CAD-Workspace\\Inventor``."""
    target = _resolve_workspace_path(output_path, workspace_root=workspace_root)
    if target.exists() and not overwrite:
        raise FileExistsError(f"Cut-list CSV already exists and overwrite=False: {target}")
    target.parent.mkdir(parents=True, exist_ok=True)

    rows = list(cut_list_result.get("items") or ())
    columns = [
        "item",
        "profile_type",
        "profile_designation",
        "length_mm",
        "miter_start_deg",
        "miter_end_deg",
        "trim_type",
        "material",
        "quantity",
        "total_length_mm",
        "unit_mass_kg",
        "total_mass_kg",
        "member_names",
        "file_path",
    ]
    with target.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        for row in rows:
            serialized = {k: row.get(k, "") for k in columns}
            if isinstance(serialized.get("member_names"), list):
                serialized["member_names"] = "; ".join(str(n) for n in serialized["member_names"])
            writer.writerow(serialized)

    size_bytes = target.stat().st_size if target.is_file() else 0
    return {
        "ok": size_bytes > 0,
        "path": str(target),
        "row_count": len(rows),
        "size_bytes": size_bytes,
        "sha256": _sha256_file(target) if size_bytes > 0 else "",
    }


# ---------------------------------------------------------------------------
# 4. Weld Bead, Preparation & Machining Inspection (weldment_evidence parity)
# ---------------------------------------------------------------------------


def inspect_weldment(doc: Any) -> dict[str, Any]:
    """Inspect WeldmentComponentDefinition welds, preparations, machining, and cut-list metadata.

    1-to-1 functional parity with ``sw_weldment.weldment_evidence``.
    Converts all Inventor internal COM weld bead lengths (``cm`` -> ``mm``) and cosmetic weld
    areas (``cm^2`` -> ``mm^2``).
    """
    if doc is None:
        raise RuntimeError("No active Autodesk Inventor document provided for weldment inspection.")

    doc_type = int(getattr(doc, "DocumentType", int(DocumentTypeEnum.kUnknownDocumentObject)))
    comp_def = getattr(doc, "ComponentDefinition", None)
    weldment_flag = is_weldment_document(doc)

    weld_beads: list[dict[str, Any]] = []
    cosmetic_welds: list[dict[str, Any]] = []
    welds_available = False
    preparations_available = False
    machining_available = False
    weld_bead_material: str | None = None
    features_summary: list[dict[str, Any]] = []

    if comp_def is not None:
        wb_mat = getattr(comp_def, "WeldBeadMaterial", None)
        if wb_mat is not None:
            weld_bead_material = str(
                getattr(wb_mat, "DisplayName", "") or getattr(wb_mat, "Name", "") or ""
            ) or None

        welds = getattr(comp_def, "Welds", None)
        if welds is not None:
            welds_available = True
            beads_col = getattr(welds, "WeldBeads", None)
            if beads_col is not None:
                for idx, bead in iter_com_collection(beads_col):
                    raw_len_cm = getattr(bead, "BeadLength", None)
                    # Convert WeldBead.BeadLength from internal cm -> external mm
                    len_mm = _round(cm_to_mm(float(raw_len_cm)), 4) if raw_len_cm is not None else None
                    bead_faces = getattr(bead, "BeadFaces", None)
                    end_faces = getattr(bead, "EndFaces", None)
                    side_faces = getattr(bead, "SideFaces", None)
                    weld_beads.append(
                        {
                            "index": idx,
                            "name": str(getattr(bead, "Name", f"WeldBead_{idx}") or f"WeldBead_{idx}"),
                            "bead_length_mm": len_mm,
                            "weld_info": str(getattr(bead, "WeldInfo", "") or ""),
                            "bead_face_count": int(getattr(bead_faces, "Count", 0) or 0) if bead_faces is not None else 0,
                            "end_face_count": int(getattr(end_faces, "Count", 0) or 0) if end_faces is not None else 0,
                            "side_face_count": int(getattr(side_faces, "Count", 0) or 0) if side_faces is not None else 0,
                        }
                    )

            cosmetic_col = getattr(welds, "CosmeticWelds", None)
            if cosmetic_col is not None:
                for idx, cw in iter_com_collection(cosmetic_col):
                    defn = getattr(cw, "Definition", None)
                    raw_area_cm2 = getattr(defn, "Area", None) if defn is not None else None
                    # Convert CosmeticWeldDefinition.Area from cm^2 -> mm^2 (* 100.0)
                    area_mm2 = (
                        _round(float(raw_area_cm2) * 100.0, 4)
                        if raw_area_cm2 is not None and not isinstance(raw_area_cm2, bool)
                        else None
                    )
                    edges = getattr(cw, "Edges", None)
                    cosmetic_welds.append(
                        {
                            "index": idx,
                            "name": str(getattr(cw, "Name", f"CosmeticWeld_{idx}") or f"CosmeticWeld_{idx}"),
                            "weld_info": str(getattr(cw, "WeldInfo", "") or ""),
                            "area_mm2": area_mm2,
                            "edge_count": int(getattr(edges, "Count", 0) or 0) if edges is not None else 0,
                        }
                    )

        preparations_available = getattr(comp_def, "Preparations", None) is not None
        machining_available = getattr(comp_def, "Machining", None) is not None

        features = getattr(comp_def, "Features", None)
        if features is not None:
            try:
                for idx, feat in iter_com_collection(features):
                    hs = getattr(feat, "HealthStatus", None)
                    features_summary.append(
                        {
                            "index": idx,
                            "name": str(getattr(feat, "Name", f"Feature_{idx}") or f"Feature_{idx}"),
                            "suppressed": bool(getattr(feat, "Suppressed", False)),
                            "health_status": health_status_name(int(hs)) if hs is not None else "unknown",
                        }
                    )
            except Exception:
                pass

    cut_list = extract_cut_list(doc, group_identical=True)
    total_bead_len_mm = _round(
        sum(float(b["bead_length_mm"]) for b in weld_beads if b.get("bead_length_mm") is not None),
        4,
    )

    return {
        "ok": True,
        "document": str(getattr(doc, "DisplayName", "") or ""),
        "full_file_name": str(getattr(doc, "FullFileName", "") or ""),
        "document_type": document_type_name(doc_type),
        "is_weldment": weldment_flag,
        "subtype_guid": WELDMENT_ASSEMBLY_SUBTYPE_GUID if weldment_flag else None,
        "weld_bead_material": weld_bead_material,
        "welds_available": welds_available,
        "preparations_available": preparations_available,
        "machining_available": machining_available,
        "weld_bead_count": len(weld_beads),
        "total_weld_bead_length_mm": total_bead_len_mm,
        "weld_beads": weld_beads,
        "cosmetic_weld_count": len(cosmetic_welds),
        "cosmetic_welds": cosmetic_welds,
        "features": features_summary,
        "cut_list": cut_list,
        "has_structural_members": cut_list["total_member_count"] > 0,
        "stv_references": ["E09 (Weld calculation/sizing)", "C06 (Weld drawing symbols)"],
    }


weldment_evidence = inspect_weldment


__all__ = [
    "PROFILE_TYPE_ALIASES",
    "TRIM_TYPES",
    "WELDMENT_TEMPLATE_CANDIDATES",
    "compute_profile_section_geometry",
    "create_structural_member",
    "create_weldment_assembly",
    "create_weldment_profile",
    "export_cut_list_csv",
    "extract_cut_list",
    "inspect_weldment",
    "is_weldment_document",
    "resolve_weldment_template",
    "set_cut_list_properties",
    "weldment_evidence",
]
