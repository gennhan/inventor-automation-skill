"""Automated 2D Drawing QA, Layout Collision Detection, STV C10 Pre-Release Gate & PDF Audit.

Provides full functional parity with SolidWorks ``sw_drawing_review.py`` adapted natively to
Autodesk Inventor 2021-2027 (Major 25-31), the company template ``TTCN-Arial - Inventor 2021.idw``,
and strict STV Mechanical Standard v1.1.0 compliance (especially ``C10`` pre-release checklist):

1. **Geometric & Layout QA on ``.idw`` sheets (all normalized cleanly in ``mm``):**
   - View-to-view overlap detection (STV ``C03``).
   - View-to-border (``KV``) margin violation detection against actual ``Border.RangeBox`` or
     read-only STV ``C01`` margins (20/5 mm).
   - View-to-titleblock (``KTM`` / ``KTM BL`` / ``KTM BK``) collision detection (STV ``C01 §4``).
   - General-note / YCKT and Parts-List overlap detection.
2. **Standard & Metadata Compliance Audit aligned with STV ``C10``:**
   - First-Angle projection flag (``C10 B1`` ``[!]``).
   - Active standard ``TCVN`` and company ``KV`` border / title block presence (``C10 A2``).
   - Standard scale compliance against read-only STV ``C02`` scale catalog (``C10 A5``).
   - General tolerance presence (``TCVN 2263-1:2007-mk`` per ``A05`` / ``C10 D6`` ``[!]``) and
     blocking of disallowed ``ISO 2768-mK`` wording.
   - Required model-bound title-block iProperties (``<SUBJECT>``, ``<PART NUMBER>``,
     ``<MATERIAL>``, ``<MASS>`` per ``company_template_vba_spec.md §2.4`` & ``C10 A3/A4/G2``).
   - Comma-decimal convention check (``A01 §6.1`` / ``C10 D7``).
   - Assembly drawing checks (``C10 I1-I4``: Parts List and Balloons when ``KTM BL`` / assembly).
3. **PDF Visual & Text Audit (PyMuPDF / ``fitz`` when available, clean graceful degradation if absent):**
   - Page dimensions (``pt`` and ``mm``), vector text bounding-box overlap detection, font and
     UTF-8 Vietnamese glyph verification, blank-page detection, and optional PNG rasterization
     inside ``CAD-Workspace\\Inventor``.
4. **Scoring & Gate Verdict:**
   - Emits ``status`` (``"pass"`` | ``"warn"`` | ``"blocked"``), numeric ``score`` (0..100),
     categorized ``issues`` with STV clause references, C10 summary counts, and persists
     ``<basename>_drawing_review.json`` when ``output_dir`` or ``report_path`` is supplied.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sys
import unicodedata
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:
    from inv_connect import (
        cm_to_mm,
        ensure_inside_cad_workspace,
        get_com_item,
        iter_com_collection,
    )
    from inv_drawing_spec import (
        ACTIVE_BORDER_NAME,
        ACTIVE_STANDARD_NAME,
        FORBIDDEN_STANDARD_CODES,
        load_stv_drawing_scales,
        load_stv_paper_formats,
        load_stv_version,
    )
    from inv_enums import (
        DecimalMarkerTypeEnum,
        DocumentTypeEnum,
        PROPERTY_SET_DESIGN_TRACKING_FMTID,
        PROPERTY_SET_DESIGN_TRACKING_NAME,
        PROPERTY_SET_SUMMARY_FMTID,
        PROPERTY_SET_SUMMARY_NAME,
        PROPERTY_SET_USER_DEFINED_FMTID,
        PROPERTY_SET_USER_DEFINED_NAME,
        drawing_view_type_name,
    )
except ImportError:
    from .inv_connect import (  # type: ignore[no-redef]
        cm_to_mm,
        ensure_inside_cad_workspace,
        get_com_item,
        iter_com_collection,
    )
    from .inv_drawing_spec import (  # type: ignore[no-redef]
        ACTIVE_BORDER_NAME,
        ACTIVE_STANDARD_NAME,
        FORBIDDEN_STANDARD_CODES,
        load_stv_drawing_scales,
        load_stv_paper_formats,
        load_stv_version,
    )
    from .inv_enums import (  # type: ignore[no-redef]
        DecimalMarkerTypeEnum,
        DocumentTypeEnum,
        PROPERTY_SET_DESIGN_TRACKING_FMTID,
        PROPERTY_SET_DESIGN_TRACKING_NAME,
        PROPERTY_SET_SUMMARY_FMTID,
        PROPERTY_SET_SUMMARY_NAME,
        PROPERTY_SET_USER_DEFINED_FMTID,
        PROPERTY_SET_USER_DEFINED_NAME,
        drawing_view_type_name,
    )


_PT_TO_MM = 25.4 / 72.0
_TCVN_2263_RE = re.compile(r"TCVN\s*2263(?:[-–]\d+)?(?::\d{4})?(?:[-–][a-zA-Z]+)?", re.IGNORECASE)
_ISO_2768_RE = re.compile(r"ISO\s*2768\s*[-]\s*([fmcv])\s*([HKL])?", re.IGNORECASE)
_IT_GENERAL_RE = re.compile(r"(?:IT\s*1[2-7]|±\s*IT\d+/2)", re.IGNORECASE)
# Dot-decimal engineering number (e.g. "0.025", "12.5", "Ra 1.6") excluding codes like "TCVN 2.5" or "M8x1.25"
_DOT_DECIMAL_RE = re.compile(r"(?<![A-Za-z0-9_])(\d+\.\d+)(?![A-Za-z0-9_])")
_DOT_DECIMAL_EXEMPT_RE = re.compile(
    r"(?:TCVN\s+\d+\.\d+|ISO\s+\d+(?:-\d+)?(?:\.\d+)?|M\d+(?:[.,]\d+)?[xX\u00d7]\d+\.\d+|v\d+\.\d+|\.[A-Za-z]{2,4})",
    re.IGNORECASE,
)
_VIETNAMESE_DIACRITIC_RE = re.compile(
    r"[\u00c0-\u024f\u1e00-\u1eff]"
)
_BROKEN_GLYPH_RE = re.compile(r"[\ufffd\u25a1\u25af]")


# ---------------------------------------------------------------------------
# Internal Geometry (mm), COM Inspection & Property Helpers
# ---------------------------------------------------------------------------


def _safe_float(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        num = float(val)
        return num if math.isfinite(num) else None
    except (TypeError, ValueError):
        return None


def _safe_str(val: Any) -> str:
    if val is None:
        return ""
    return str(val).strip()


def _strip_xml(text: str) -> str:
    cleaned = re.sub(r"<Br\s*/?>", "\n", str(text or ""), flags=re.IGNORECASE)
    cleaned = re.sub(r"<[^>]+>", "", cleaned)
    return cleaned.strip()


def _range_box_cm_to_mm(range_box: Any) -> dict[str, float] | None:
    """Convert an Inventor ``Box2d`` (internal ``cm``) to a ``mm`` box dict."""
    if range_box is None:
        return None
    min_pt = getattr(range_box, "MinPoint", None)
    max_pt = getattr(range_box, "MaxPoint", None)
    if min_pt is None or max_pt is None:
        return None
    x0 = _safe_float(getattr(min_pt, "X", None))
    y0 = _safe_float(getattr(min_pt, "Y", None))
    x1 = _safe_float(getattr(max_pt, "X", None))
    y1 = _safe_float(getattr(max_pt, "Y", None))
    if None in (x0, y0, x1, y1):
        return None
    assert x0 is not None and y0 is not None and x1 is not None and y1 is not None
    return {
        "left": round(cm_to_mm(min(x0, x1)), 4),
        "bottom": round(cm_to_mm(min(y0, y1)), 4),
        "right": round(cm_to_mm(max(x0, x1)), 4),
        "top": round(cm_to_mm(max(y0, y1)), 4),
    }


def _boxes_overlap_mm(
    a: Mapping[str, float] | None,
    b: Mapping[str, float] | None,
    *,
    clearance_mm: float = 0.0,
) -> tuple[bool, float]:
    """Return ``(overlaps, overlap_area_mm2)`` between two ``mm`` rectangles.

    Positive ``clearance_mm`` requires a minimum gap; negative ``clearance_mm`` allows slight
    boundary tangency (e.g. a bottom-up Parts List resting directly on top of ``KTM BL``).
    """
    if not a or not b:
        return False, 0.0
    req = ("left", "bottom", "right", "top")
    if not all(k in a and k in b for k in req):
        return False, 0.0
    dx = min(float(a["right"]), float(b["right"])) - max(float(a["left"]), float(b["left"])) + clearance_mm
    dy = min(float(a["top"]), float(b["top"])) - max(float(a["bottom"]), float(b["bottom"])) + clearance_mm
    if dx > 1e-6 and dy > 1e-6:
        return True, round(dx * dy, 4)
    return False, 0.0


def _read_prop(doc: Any, set_name: str, fmtid: str, prop_id: int | None, prop_name: str) -> str:
    if doc is None:
        return ""
    prop_sets = getattr(doc, "PropertySets", None)
    if prop_sets is None:
        return ""
    target_ps = None
    item_fn = getattr(prop_sets, "Item", None)
    if callable(item_fn):
        for key in (fmtid, set_name):
            try:
                ps = item_fn(key)
                if ps is not None:
                    target_ps = ps
                    break
            except Exception:
                continue
    if target_ps is None:
        try:
            for _idx, ps in iter_com_collection(prop_sets):
                if (
                    _safe_str(getattr(ps, "Name", "")).lower() == set_name.lower()
                    or _safe_str(getattr(ps, "InternalName", "")).upper() == fmtid.upper()
                ):
                    target_ps = ps
                    break
        except Exception:
            return ""
    if target_ps is None:
        return ""

    if prop_id is not None and callable(getattr(target_ps, "ItemByPropId", None)):
        try:
            prop = target_ps.ItemByPropId(prop_id)
            if prop is not None and getattr(prop, "Value", None) is not None:
                return _safe_str(prop.Value)
        except Exception:
            pass
    try:
        prop = target_ps.Item(prop_name)
        if prop is not None and getattr(prop, "Value", None) is not None:
            return _safe_str(prop.Value)
    except Exception:
        pass
    return ""


def _read_model_mass_kg(model_doc: Any) -> float | None:
    if model_doc is None:
        return None
    comp_def = getattr(model_doc, "ComponentDefinition", None)
    mp = getattr(comp_def, "MassProperties", None) if comp_def is not None else None
    if mp is not None:
        mass = _safe_float(getattr(mp, "Mass", None))
        if mass is not None:
            return round(mass, 6)
    raw_prop = _read_prop(
        model_doc,
        PROPERTY_SET_DESIGN_TRACKING_NAME,
        PROPERTY_SET_DESIGN_TRACKING_FMTID,
        None,
        "Mass",
    )
    if raw_prop:
        m = re.search(r"\d+(?:[.,]\d+)?", raw_prop)
        if m:
            return float(m.group(0).replace(",", "."))
    return None


def _is_standard_stv_scale(scale_val: float, *, allow_extended: bool = True) -> bool:
    catalog = load_stv_drawing_scales()
    series = catalog["extended_tcvn"] if allow_extended else catalog["preferred"]
    return any(math.isclose(scale_val, float(item["value"]), rel_tol=1e-4, abs_tol=1e-6) for item in series)


def _find_dot_decimal_violations(texts: Sequence[str]) -> list[str]:
    """Detect engineering numbers formatted with dot decimals instead of TCVN comma decimals."""
    hits: list[str] = []
    for raw in texts:
        cleaned = _DOT_DECIMAL_EXEMPT_RE.sub(" ", _strip_xml(str(raw or "")))
        for m in _DOT_DECIMAL_RE.finditer(cleaned):
            tok = m.group(1)
            if tok not in hits:
                hits.append(tok)
    return hits


def _sha256_file(path: Path) -> str | None:
    if not path.is_file():
        return None
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------------------
# 1. Live Drawing COM Structure Snapshot (Normalized Strictly in mm)
# ---------------------------------------------------------------------------


def inspect_drawing_structure_mm(
    dwg_doc: Any,
    *,
    sheet_name: str | None = None,
) -> dict[str, Any]:
    """Read an Autodesk Inventor ``DrawingDocument`` into a normalized ``mm`` inspection payload."""
    styles_mgr = getattr(dwg_doc, "StylesManager", None)
    active_std = getattr(styles_mgr, "ActiveStandardStyle", None) if styles_mgr is not None else None
    std_name = _safe_str(getattr(active_std, "Name", "")) if active_std is not None else ""
    first_angle = getattr(active_std, "FirstAngleProjection", None) if active_std is not None else None
    dec_marker = getattr(active_std, "DecimalMarkerType", None) if active_std is not None else None

    sheets_col = getattr(dwg_doc, "Sheets", None)
    if sheets_col is None or int(getattr(sheets_col, "Count", 0)) == 0:
        raise RuntimeError("DrawingDocument contains no sheets.")

    target_sheets: list[Any] = []
    for _idx, sh in iter_com_collection(sheets_col):
        sname = _safe_str(getattr(sh, "Name", ""))
        if not sheet_name or sname.lower() == sheet_name.strip().lower() or sname.lower().startswith(sheet_name.strip().lower()):
            target_sheets.append(sh)
    if not target_sheets:
        raise LookupError(f"Sheet '{sheet_name}' not found in DrawingDocument.")

    stv_c01 = load_stv_paper_formats()
    c01_margins = stv_c01["margins_mm"]
    c01_tb = stv_c01["title_block_mm"]

    sheets_data: list[dict[str, Any]] = []
    first_model_doc: Any = None

    for sh in target_sheets:
        sname = _safe_str(getattr(sh, "Name", "Sheet"))
        width_mm = round(cm_to_mm(float(getattr(sh, "Width", 0.0) or 0.0)), 4)
        height_mm = round(cm_to_mm(float(getattr(sh, "Height", 0.0) or 0.0)), 4)

        # Border ("KV") box in mm
        border = getattr(sh, "Border", None)
        border_def = getattr(border, "Definition", None) if border is not None else None
        border_name = _safe_str(getattr(border_def, "Name", None) or getattr(border, "Name", "")) or None
        border_box_mm = _range_box_cm_to_mm(getattr(border, "RangeBox", None)) if border is not None else None
        if border_box_mm is None and width_mm > 0 and height_mm > 0:
            border_box_mm = {
                "left": float(c01_margins["left"]),
                "bottom": float(c01_margins["bottom"]),
                "right": round(width_mm - float(c01_margins["right"]), 4),
                "top": round(height_mm - float(c01_margins["top"]), 4),
            }

        # TitleBlock ("KTM" / "KTM BL" / "KTM BK") box in mm
        tb = getattr(sh, "TitleBlock", None)
        tb_def = getattr(tb, "Definition", None) if tb is not None else None
        tb_name = _safe_str(getattr(tb_def, "Name", None) or getattr(tb, "Name", "")) or None
        tb_box_mm = _range_box_cm_to_mm(getattr(tb, "RangeBox", None)) if tb is not None else None
        if tb_box_mm is None and tb is not None and width_mm > 0 and height_mm > 0:
            tb_right = border_box_mm["right"] if border_box_mm else width_mm - float(c01_margins["right"])
            tb_bottom = border_box_mm["bottom"] if border_box_mm else float(c01_margins["bottom"])
            tb_box_mm = {
                "left": round(max(float(c01_margins["left"]), tb_right - float(c01_tb["width"])), 4),
                "bottom": tb_bottom,
                "right": tb_right,
                "top": round(tb_bottom + float(c01_tb["height"]), 4),
            }

        # Views (cm -> mm)
        views_list: list[dict[str, Any]] = []
        views_col = getattr(sh, "DrawingViews", None)
        if views_col is not None:
            for _vidx, view in iter_com_collection(views_col):
                vname = _safe_str(getattr(view, "Name", ""))
                v_left = _safe_float(getattr(view, "Left", None))
                v_top = _safe_float(getattr(view, "Top", None))
                v_w = _safe_float(getattr(view, "Width", None))
                v_h = _safe_float(getattr(view, "Height", None))
                vbox_mm = None
                if None not in (v_left, v_top, v_w, v_h):
                    assert v_left is not None and v_top is not None and v_w is not None and v_h is not None
                    l_mm = cm_to_mm(v_left)
                    t_mm = cm_to_mm(v_top)
                    w_mm = cm_to_mm(v_w)
                    h_mm = cm_to_mm(v_h)
                    vbox_mm = {
                        "left": round(l_mm, 4),
                        "bottom": round(t_mm - h_mm, 4),
                        "right": round(l_mm + w_mm, 4),
                        "top": round(t_mm, 4),
                    }
                scale_val = _safe_float(getattr(view, "Scale", None))
                vtype = getattr(view, "ViewType", None)
                ref_desc = getattr(view, "ReferencedDocumentDescriptor", None)
                ref_doc = getattr(ref_desc, "ReferencedDocument", None) if ref_desc is not None else None
                if first_model_doc is None and ref_doc is not None:
                    first_model_doc = ref_doc
                views_list.append(
                    {
                        "name": vname,
                        "view_type": drawing_view_type_name(int(vtype)) if vtype is not None else None,
                        "scale": scale_val,
                        "scale_string": _safe_str(getattr(view, "ScaleString", "")),
                        "box_mm": vbox_mm,
                    }
                )

        # Notes (GeneralNotes & LeaderNotes)
        notes_list: list[dict[str, Any]] = []
        dnotes = getattr(sh, "DrawingNotes", None)
        if dnotes is not None:
            for attr, nkind in (("GeneralNotes", "general_note"), ("LeaderNotes", "leader_note")):
                ncol = getattr(dnotes, attr, None)
                if ncol is None:
                    continue
                for nidx, note in iter_com_collection(ncol):
                    raw_text = _safe_str(getattr(note, "Text", None) or getattr(note, "FormattedText", ""))
                    plain = _strip_xml(raw_text)
                    nbox_mm = _range_box_cm_to_mm(getattr(note, "RangeBox", None))
                    notes_list.append(
                        {
                            "index": nidx,
                            "kind": nkind,
                            "text": plain,
                            "box_mm": nbox_mm,
                        }
                    )

        # PartsLists
        parts_lists_data: list[dict[str, Any]] = []
        pl_col = getattr(sh, "PartsLists", None)
        if pl_col is not None:
            for pidx, pl in iter_com_collection(pl_col):
                pbox_mm = _range_box_cm_to_mm(getattr(pl, "RangeBox", None))
                rows_col = getattr(pl, "PartsListRows", None)
                cols_col = getattr(pl, "PartsListColumns", None)
                parts_lists_data.append(
                    {
                        "index": pidx,
                        "title": _safe_str(getattr(pl, "Title", "")),
                        "row_count": int(getattr(rows_col, "Count", 0)) if rows_col is not None else 0,
                        "column_count": int(getattr(cols_col, "Count", 0)) if cols_col is not None else 0,
                        "box_mm": pbox_mm,
                    }
                )

        # Dimensions, Balloons, FCFs, SurfaceTextures counts & dimension text
        dim_texts: list[str] = []
        dims_col = getattr(sh, "DrawingDimensions", None)
        dim_count = 0
        overridden_dim_count = 0
        if dims_col is not None:
            for _didx, dim in iter_com_collection(dims_col):
                dim_count += 1
                if getattr(dim, "ModelValueOverridden", False):
                    overridden_dim_count += 1
                dt = getattr(dim, "Text", None)
                tval = _safe_str(getattr(dt, "Text", None) or getattr(dt, "FormattedText", "") if dt is not None else "")
                if tval:
                    dim_texts.append(_strip_xml(tval))

        balloons_col = getattr(sh, "Balloons", None)
        balloon_count = int(getattr(balloons_col, "Count", 0)) if balloons_col is not None else 0
        fcf_col = getattr(sh, "FeatureControlFrames", None)
        fcf_count = int(getattr(fcf_col, "Count", 0)) if fcf_col is not None else 0
        surf_col = getattr(sh, "SurfaceTextureSymbols", None)
        surf_count = int(getattr(surf_col, "Count", 0)) if surf_col is not None else 0
        surface_textures: list[dict[str, Any]] = []
        if surf_col is not None:
            for st_idx, st_sym in iter_com_collection(surf_col):
                pos_obj = getattr(st_sym, "Position", None)
                if pos_obj is None:
                    leader = getattr(st_sym, "Leader", None)
                    nodes = getattr(leader, "AllNodes", None) if leader is not None else None
                    if nodes is not None and int(getattr(nodes, "Count", 0) or 0) > 0:
                        first_node = get_com_item(nodes, 1)
                        pos_obj = getattr(first_node, "Position", None)
                px_mm = round(cm_to_mm(float(pos_obj.X)), 4) if (pos_obj is not None and hasattr(pos_obj, "X")) else None
                py_mm = round(cm_to_mm(float(pos_obj.Y)), 4) if (pos_obj is not None and hasattr(pos_obj, "Y")) else None
                is_majority = bool(getattr(st_sym, "Majority", False))
                max_rough = _safe_str(getattr(st_sym, "MaximumRoughness", ""))
                st_box_mm: dict[str, float] | None = None
                if px_mm is not None and py_mm is not None:
                    # Conservative STV B03 symbol envelope around anchor point (mm):
                    # majority symbols include trailing '(√)' (~28 mm width, ~12 mm height).
                    right_span = 28.0 if is_majority else 12.0
                    st_box_mm = {
                        "left": round(px_mm - 4.0, 4),
                        "bottom": round(py_mm - 2.0, 4),
                        "right": round(px_mm + right_span, 4),
                        "top": round(py_mm + 12.0, 4),
                    }
                surface_textures.append(
                    {
                        "index": st_idx,
                        "majority": is_majority,
                        "maximum_roughness": max_rough,
                        "position_mm": [px_mm, py_mm] if (px_mm is not None and py_mm is not None) else None,
                        "box_mm": st_box_mm,
                    }
                )

        sheets_data.append(
            {
                "name": sname,
                "width_mm": width_mm,
                "height_mm": height_mm,
                "border_name": border_name,
                "border_box_mm": border_box_mm,
                "title_block_name": tb_name,
                "title_block_box_mm": tb_box_mm,
                "views": views_list,
                "notes": notes_list,
                "parts_lists": parts_lists_data,
                "dimension_count": dim_count,
                "overridden_dimension_count": overridden_dim_count,
                "dimension_texts": dim_texts,
                "balloon_count": balloon_count,
                "fcf_count": fcf_count,
                "surface_texture_count": surf_count,
                "surface_textures": surface_textures,
            }
        )

    # Model-bound title block iProperties (company_template_vba_spec.md §2.4)
    model_doc_type = getattr(first_model_doc, "DocumentType", None) if first_model_doc is not None else None
    is_assembly = (
        int(model_doc_type) == int(DocumentTypeEnum.kAssemblyDocumentObject)
        if model_doc_type is not None
        else any("ktm bl" in (s.get("title_block_name") or "").lower() for s in sheets_data)
    )
    prop_source = first_model_doc if first_model_doc is not None else dwg_doc
    model_props = {
        "Subject": _read_prop(prop_source, PROPERTY_SET_SUMMARY_NAME, PROPERTY_SET_SUMMARY_FMTID, 3, "Subject"),
        "Title": _read_prop(prop_source, PROPERTY_SET_SUMMARY_NAME, PROPERTY_SET_SUMMARY_FMTID, 2, "Title"),
        "Part Number": _read_prop(
            prop_source, PROPERTY_SET_DESIGN_TRACKING_NAME, PROPERTY_SET_DESIGN_TRACKING_FMTID, 5, "Part Number"
        ),
        "Material": _read_prop(
            prop_source, PROPERTY_SET_DESIGN_TRACKING_NAME, PROPERTY_SET_DESIGN_TRACKING_FMTID, 20, "Material"
        ),
        "Project": _read_prop(
            prop_source, PROPERTY_SET_DESIGN_TRACKING_NAME, PROPERTY_SET_DESIGN_TRACKING_FMTID, 7, "Project"
        ),
        "Description": _read_prop(
            prop_source, PROPERTY_SET_DESIGN_TRACKING_NAME, PROPERTY_SET_DESIGN_TRACKING_FMTID, 29, "Description"
        ),
        "GeneralTolerance": _read_prop(
            prop_source, PROPERTY_SET_USER_DEFINED_NAME, PROPERTY_SET_USER_DEFINED_FMTID, None, "GeneralTolerance"
        )
        or _read_prop(
            dwg_doc, PROPERTY_SET_USER_DEFINED_NAME, PROPERTY_SET_USER_DEFINED_FMTID, None, "GeneralTolerance"
        ),
        "Mass_kg": _read_model_mass_kg(first_model_doc),
    }

    return {
        "document_name": _safe_str(getattr(dwg_doc, "DisplayName", "")),
        "document_path": _safe_str(getattr(dwg_doc, "FullFileName", "")),
        "is_assembly": is_assembly,
        "active_standard": std_name,
        "first_angle_projection": first_angle,
        "decimal_marker_type": int(dec_marker) if dec_marker is not None else None,
        "model_properties": model_props,
        "sheets": sheets_data,
    }


# ---------------------------------------------------------------------------
# 2. PDF Visual & Text Audit (PyMuPDF / fitz with Graceful Degradation)
# ---------------------------------------------------------------------------


def _try_import_fitz() -> Any | None:
    try:
        import fitz  # type: ignore[import-not-found]

        return fitz
    except ImportError:
        extra = os.environ.get("INV_PYMUPDF_PATH") or os.environ.get("CADSTUDIO_PYMUPDF_PATH")
        if extra:
            cand = str(Path(extra).expanduser().resolve())
            if Path(cand).is_dir() and cand not in sys.path:
                sys.path.insert(0, cand)
            try:
                import fitz  # type: ignore[import-not-found]

                return fitz
            except ImportError:
                return None
        return None


_PDF_DIACRITIC_ACCENT_MAX_AREA_PT2 = 3.0


def _is_diacritic_or_accent_span(text: str, bbox_pt: Sequence[float] | None = None) -> bool:
    """Return True for standalone Unicode combining diacritic marks or tiny (< 3.0 pt^2) accent spans.

    Inventor's PDF translator frequently emits Vietnamese diacritic accents as separate 1-character
    combining-mark or modifier spans overlapping the base letter's bounding box.
    """
    compact = re.sub(r"\s+", "", str(text or "")).strip()
    if not compact:
        return True
    if all(unicodedata.category(ch).startswith("M") for ch in compact):
        return True
    if len(compact) == 1 and unicodedata.category(compact[0]) == "Sk":
        return True
    if bbox_pt is not None and len(bbox_pt) == 4:
        span_w = max(0.0, float(bbox_pt[2]) - float(bbox_pt[0]))
        span_h = max(0.0, float(bbox_pt[3]) - float(bbox_pt[1]))
        if (span_w * span_h) < _PDF_DIACRITIC_ACCENT_MAX_AREA_PT2:
            return True
    return False


def _is_overlap_candidate(text: str, bbox_pt: Sequence[float] | None = None) -> bool:
    compact = re.sub(r"\s+", "", str(text or "")).strip()
    if not compact:
        return False
    if _is_diacritic_or_accent_span(compact, bbox_pt):
        return False
    return not (len(compact) == 1 and compact.isalnum())


def audit_pdf_document(
    pdf_path: str | Path,
    *,
    render_png_dir: str | Path | None = None,
    basename: str | None = None,
    dpi: int = 150,
    minimum_overlap_area_pt2: float = 0.5,
    workspace_root: str | Path | None = None,
) -> dict[str, Any]:
    """Audit an exported drawing PDF using PyMuPDF (``fitz``) when available, degrading gracefully otherwise."""
    source = Path(os.path.expandvars(str(pdf_path))).expanduser().resolve()
    result: dict[str, Any] = {
        "ok": False,
        "status": "blocked",
        "path": str(source),
        "exists": source.is_file(),
        "size_bytes": source.stat().st_size if source.is_file() else 0,
        "sha256": _sha256_file(source) if source.is_file() else None,
        "pymupdf_available": False,
        "page_count": 0,
        "pages": [],
        "text_span_count": 0,
        "overlaps": [],
        "blank_pages": [],
        "fonts": [],
        "vietnamese_glyph_check": {
            "vietnamese_chars_detected": False,
            "broken_glyph_hits": [],
            "status": "not_checked",
        },
        "rendered_pngs": [],
        "warnings": [],
    }

    if not source.is_file() or result["size_bytes"] <= 0:
        result["error"] = f"PDF file missing or empty: {source}"
        return result

    with source.open("rb") as fh:
        header = fh.read(8)
    if not header.startswith(b"%PDF-"):
        result["error"] = f"File does not begin with a valid '%PDF-' header: {source}"
        return result

    fitz = _try_import_fitz()
    if fitz is None:
        result.update(
            {
                "ok": True,
                "status": "warn",
                "pymupdf_available": False,
            }
        )
        result["warnings"].append(
            "PyMuPDF (fitz) is not installed; skipped PDF vector text overlap, font/glyph audit, "
            "and PNG rasterization. Install PyMuPDF for full PDF visual verification."
        )
        return result

    result["pymupdf_available"] = True
    png_out_dir: Path | None = None
    if render_png_dir is not None:
        png_out_dir = ensure_inside_cad_workspace(Path(render_png_dir), workspace_root=workspace_root)
        png_out_dir.mkdir(parents=True, exist_ok=True)
    stem = basename or source.stem or "drawing"

    fonts_seen: set[str] = set()
    overlaps: list[dict[str, Any]] = []
    blank_pages: list[int] = []
    broken_glyphs: list[dict[str, Any]] = []
    vi_chars_found = False
    all_span_texts: list[str] = []
    total_spans = 0

    try:
        with fitz.open(str(source)) as doc:
            result["page_count"] = len(doc)
            for page_idx, page in enumerate(doc):
                page_no = page_idx + 1
                rect = getattr(page, "rect", None)
                w_pt = float(getattr(rect, "width", 0.0) or 0.0)
                h_pt = float(getattr(rect, "height", 0.0) or 0.0)
                w_mm = round(w_pt * _PT_TO_MM, 2)
                h_mm = round(h_pt * _PT_TO_MM, 2)

                text_dict = page.get_text("dict") or {}
                page_spans: list[dict[str, Any]] = []
                for block in text_dict.get("blocks", []):
                    for line in block.get("lines", []):
                        for span in line.get("spans", []):
                            txt = str(span.get("text") or "").strip()
                            bbox = list(span.get("bbox") or [])
                            if not txt or len(bbox) != 4:
                                continue
                            font_name = str(span.get("font") or "")
                            if font_name:
                                fonts_seen.add(font_name)
                            if _VIETNAMESE_DIACRITIC_RE.search(txt):
                                vi_chars_found = True
                            if _BROKEN_GLYPH_RE.search(txt):
                                broken_glyphs.append({"page": page_no, "text": txt, "font": font_name})
                            all_span_texts.append(txt)
                            page_spans.append(
                                {
                                    "page": page_no,
                                    "text": txt,
                                    "bbox_pt": [float(v) for v in bbox],
                                    "font": font_name,
                                    "font_size_pt": float(span.get("size") or 0.0),
                                }
                            )
                            total_spans += 1

                # Detect text bounding-box overlaps on this page
                ordered = sorted(page_spans, key=lambda item: item["bbox_pt"][0])
                active: list[dict[str, Any]] = []
                for current in ordered:
                    x0, y0, x1, y1 = current["bbox_pt"]
                    active = [item for item in active if item["bbox_pt"][2] > x0]
                    for other in active:
                        if not _is_overlap_candidate(other["text"], other["bbox_pt"]) or not _is_overlap_candidate(
                            current["text"], current["bbox_pt"]
                        ):
                            continue
                        ox0, oy0, ox1, oy1 = other["bbox_pt"]
                        dx = min(x1, ox1) - max(x0, ox0)
                        dy = min(y1, oy1) - max(y0, oy0)
                        area = dx * dy if dx > 0 and dy > 0 else 0.0
                        if area > float(minimum_overlap_area_pt2):
                            overlaps.append(
                                {
                                    "page": page_no,
                                    "first_text": other["text"],
                                    "second_text": current["text"],
                                    "overlap_area_pt2": round(area, 4),
                                }
                            )
                    active.append(current)

                # Blank-page check: zero text spans AND zero drawings/images
                drawings_fn = getattr(page, "get_drawings", None)
                images_fn = getattr(page, "get_images", None)
                drawing_count = len(drawings_fn() or []) if callable(drawings_fn) else 0
                image_count = len(images_fn() or []) if callable(images_fn) else 0
                is_blank = len(page_spans) == 0 and drawing_count == 0 and image_count == 0
                if is_blank:
                    blank_pages.append(page_no)

                # Optional review PNG rasterization
                rendered_png: str | None = None
                if png_out_dir is not None and callable(getattr(page, "get_pixmap", None)):
                    png_file = png_out_dir / f"{stem}_page_{page_no}.png"
                    pix = page.get_pixmap(dpi=int(dpi))
                    pix.save(str(png_file))
                    if png_file.is_file() and png_file.stat().st_size > 0:
                        rendered_png = str(png_file)
                        result["rendered_pngs"].append(rendered_png)

                result["pages"].append(
                    {
                        "page": page_no,
                        "width_pt": round(w_pt, 2),
                        "height_pt": round(h_pt, 2),
                        "width_mm": w_mm,
                        "height_mm": h_mm,
                        "text_span_count": len(page_spans),
                        "drawing_count": drawing_count,
                        "image_count": image_count,
                        "is_blank": is_blank,
                        "rendered_png": rendered_png,
                    }
                )
    except Exception as exc:
        result["error"] = f"PyMuPDF failed while auditing '{source}': {exc}"
        return result

    vi_status = "fail" if broken_glyphs else ("pass" if vi_chars_found else "no_vietnamese_text")
    result.update(
        {
            "ok": not blank_pages and not broken_glyphs,
            "status": (
                "blocked"
                if (blank_pages or broken_glyphs or result["page_count"] == 0)
                else ("warn" if overlaps else "pass")
            ),
            "text_span_count": total_spans,
            "overlaps": overlaps,
            "blank_pages": blank_pages,
            "fonts": sorted(fonts_seen),
            "all_span_texts": all_span_texts,
            "vietnamese_glyph_check": {
                "vietnamese_chars_detected": vi_chars_found,
                "broken_glyph_hits": broken_glyphs,
                "status": vi_status,
            },
        }
    )
    return result


# ---------------------------------------------------------------------------
# 3. Rule Scorer & STV C10 Pre-Release Gate (`evaluate_drawing_review`)
# ---------------------------------------------------------------------------


def evaluate_drawing_review(
    structure: Mapping[str, Any],
    *,
    pdf_audit: Mapping[str, Any] | None = None,
    spec: Mapping[str, Any] | None = None,
    allow_extended_scales: bool = True,
) -> dict[str, Any]:
    """Evaluate a normalized ``mm`` drawing structure + optional PDF audit against STV ``C10``.

    Returns ``status`` in ``{"pass", "warn", "blocked"}``, numeric ``score`` (0..100),
    categorized ``issues`` with STV clause references, and C10 checklist tallies.
    """
    issues: list[dict[str, Any]] = []
    c10_checks: list[dict[str, Any]] = []
    score = 100

    def add_issue(
        code: str,
        severity: str,
        category: str,
        stv_clause: str,
        message: str,
        penalty: int,
        **details: Any,
    ) -> None:
        nonlocal score
        issues.append(
            {
                "code": code,
                "severity": severity,
                "category": category,
                "stv_clause": stv_clause,
                "message": message,
                **details,
            }
        )
        score = max(0, score - penalty)

    def add_c10(item_id: str, critical: bool, passed: bool | None, message: str) -> None:
        status_label = "not_applicable" if passed is None else ("pass" if passed else ("blocked" if critical else "warn"))
        c10_checks.append(
            {
                "c10_id": item_id,
                "critical": critical,
                "status": status_label,
                "message": message,
            }
        )

    sheets = list(structure.get("sheets") or [])
    is_assembly = bool(structure.get("is_assembly", False))
    active_std = _safe_str(structure.get("active_standard"))
    first_angle = structure.get("first_angle_projection")
    dec_marker = structure.get("decimal_marker_type")
    model_props = dict(structure.get("model_properties") or {})

    # --- STV C10 B1 [!]: First-Angle Projection ---
    if first_angle is False:
        add_issue(
            "DRAWING_NOT_FIRST_ANGLE",
            "blocked",
            "standard",
            "C10 B1 / C03 §1",
            "Active drafting standard uses Third-Angle projection; TCVN mandates First-Angle projection.",
            35,
        )
        add_c10("B1", True, False, "First-Angle projection is disabled.")
    elif first_angle is True:
        add_c10("B1", True, True, "First-Angle projection enabled.")
    else:
        add_issue(
            "DRAWING_PROJECTION_UNVERIFIED",
            "warn",
            "standard",
            "C10 B1 / C03 §1",
            "Unable to confirm ActiveStandardStyle.FirstAngleProjection.",
            5,
        )
        add_c10("B1", True, None, "Projection angle not readable.")

    # --- STV C10 A2: Active standard == TCVN ---
    tcvn_ok = active_std.upper() == ACTIVE_STANDARD_NAME.upper()
    if not tcvn_ok:
        add_issue(
            "DRAWING_NON_TCVN_STANDARD",
            "warn",
            "standard",
            "C10 A2 / S01 §0",
            f"Active drafting standard is '{active_std or '<none>'}' instead of company standard '{ACTIVE_STANDARD_NAME}'.",
            10,
        )
    add_c10("A2_standard", False, tcvn_ok, f"Active standard: '{active_std or '<none>'}'.")

    # --- Sheet-by-Sheet Geometric & Layout QA (mm) ---
    all_note_texts: list[str] = []
    all_dim_texts: list[str] = []
    total_views = 0
    total_parts_lists = 0
    total_balloons = 0
    layout_collision_count = 0
    non_standard_scales: list[dict[str, Any]] = []
    overridden_dims = 0

    for sh in sheets:
        sname = _safe_str(sh.get("name") or "Sheet")
        border_name = _safe_str(sh.get("border_name"))
        border_box = sh.get("border_box_mm")
        tb_name = _safe_str(sh.get("title_block_name"))
        tb_box = sh.get("title_block_box_mm")
        views = list(sh.get("views") or [])
        notes = list(sh.get("notes") or [])
        plists = list(sh.get("parts_lists") or [])

        total_views += len(views)
        total_parts_lists += len(plists)
        total_balloons += int(sh.get("balloon_count", 0))
        overridden_dims += int(sh.get("overridden_dimension_count", 0))
        all_dim_texts.extend(sh.get("dimension_texts") or [])

        if border_name and border_name.lower() != ACTIVE_BORDER_NAME.lower():
            add_issue(
                "DRAWING_NON_COMPANY_BORDER",
                "warn",
                "template",
                "C10 A2 / C01 §2",
                f"Sheet '{sname}' uses border '{border_name}' instead of company border '{ACTIVE_BORDER_NAME}'.",
                5,
                sheet=sname,
            )
        if not tb_name and tb_box is None:
            add_issue(
                "DRAWING_TITLEBLOCK_MISSING",
                "blocked",
                "template",
                "C10 A3 / C01 §4",
                f"Sheet '{sname}' has no TitleBlock (expected KTM / KTM BL / KTM BK).",
                25,
                sheet=sname,
            )

        # 1. View-to-view overlap
        for i, v1 in enumerate(views):
            b1 = v1.get("box_mm")
            v1_name = v1.get("name") or f"View{i + 1}"

            # Standard scale check (C02 / C10 A5)
            vscale = _safe_float(v1.get("scale"))
            if vscale is not None and vscale > 0 and not _is_standard_stv_scale(vscale, allow_extended=allow_extended_scales):
                non_standard_scales.append({"sheet": sname, "view": v1_name, "scale": vscale})

            for j, v2 in enumerate(views[i + 1 :], start=i + 1):
                b2 = v2.get("box_mm")
                v2_name = v2.get("name") or f"View{j + 1}"
                overlaps, area = _boxes_overlap_mm(b1, b2, clearance_mm=0.0)
                if overlaps:
                    layout_collision_count += 1
                    add_issue(
                        "DRAWING_VIEW_OVERLAP",
                        "blocked",
                        "layout",
                        "C10 B3 / C03",
                        f"Sheet '{sname}': views '{v1_name}' and '{v2_name}' overlap ({area} mm^2).",
                        25,
                        sheet=sname,
                        first=v1_name,
                        second=v2_name,
                        overlap_area_mm2=area,
                    )

            # 2. View-to-border (KV) margin violation
            if b1 and border_box:
                eps = 0.25  # mm tolerance for border line width
                violated_edges: list[str] = []
                if float(b1["left"]) < float(border_box["left"]) - eps:
                    violated_edges.append("left")
                if float(b1["right"]) > float(border_box["right"]) + eps:
                    violated_edges.append("right")
                if float(b1["bottom"]) < float(border_box["bottom"]) - eps:
                    violated_edges.append("bottom")
                if float(b1["top"]) > float(border_box["top"]) + eps:
                    violated_edges.append("top")
                if violated_edges:
                    layout_collision_count += 1
                    add_issue(
                        "DRAWING_VIEW_BORDER_VIOLATION",
                        "blocked",
                        "layout",
                        "C10 A2 / C01 §2",
                        f"Sheet '{sname}': view '{v1_name}' crosses KV border on edge(s): {', '.join(violated_edges)}.",
                        20,
                        sheet=sname,
                        view=v1_name,
                        edges=violated_edges,
                    )

            # 3. View-to-titleblock (KTM / KTM BL / KTM BK) collision
            if b1 and tb_box:
                overlaps, area = _boxes_overlap_mm(b1, tb_box, clearance_mm=0.0)
                if overlaps:
                    layout_collision_count += 1
                    add_issue(
                        "DRAWING_VIEW_TITLEBLOCK_COLLISION",
                        "blocked",
                        "layout",
                        "C10 A2 / C01 §4",
                        f"Sheet '{sname}': view '{v1_name}' collides with TitleBlock '{tb_name or 'KTM'}' ({area} mm^2).",
                        30,
                        sheet=sname,
                        view=v1_name,
                        title_block=tb_name,
                        overlap_area_mm2=area,
                    )

        # 4. General-note / YCKT overlap checks
        for ni, note in enumerate(notes):
            ntext = _safe_str(note.get("text"))
            if ntext:
                all_note_texts.append(ntext)
            nbox = note.get("box_mm")
            if not nbox:
                continue
            if tb_box:
                overlaps, area = _boxes_overlap_mm(nbox, tb_box, clearance_mm=-0.5)
                if overlaps:
                    layout_collision_count += 1
                    add_issue(
                        "DRAWING_NOTE_TITLEBLOCK_OVERLAP",
                        "warn",
                        "layout",
                        "C10 G1 / C08 §4",
                        f"Sheet '{sname}': note #{ni + 1} intrudes into TitleBlock '{tb_name or 'KTM'}' ({area} mm^2).",
                        10,
                        sheet=sname,
                        note_index=ni + 1,
                    )
            for v in views:
                overlaps, area = _boxes_overlap_mm(nbox, v.get("box_mm"), clearance_mm=0.0)
                if overlaps:
                    layout_collision_count += 1
                    add_issue(
                        "DRAWING_NOTE_VIEW_OVERLAP",
                        "warn",
                        "layout",
                        "C10 G1 / C08 §4",
                        f"Sheet '{sname}': note #{ni + 1} overlaps view '{v.get('name', '')}' ({area} mm^2).",
                        10,
                        sheet=sname,
                        note_index=ni + 1,
                        view=v.get("name"),
                    )
            for nj, other_note in enumerate(notes[ni + 1 :], start=ni + 1):
                overlaps, area = _boxes_overlap_mm(nbox, other_note.get("box_mm"), clearance_mm=0.0)
                if overlaps:
                    layout_collision_count += 1
                    add_issue(
                        "DRAWING_NOTE_NOTE_OVERLAP",
                        "warn",
                        "layout",
                        "C10 G1",
                        f"Sheet '{sname}': note #{ni + 1} overlaps note #{nj + 1} ({area} mm^2).",
                        8,
                        sheet=sname,
                    )

        # 4b. Surface texture symbol (Ra/Rz) KV-border & view collision checks (STV B03 §5)
        for st_item in list(sh.get("surface_textures") or []):
            st_idx = st_item.get("index", 1)
            st_box = st_item.get("box_mm")
            if not st_box:
                continue
            if border_box:
                eps = 0.25
                st_edges: list[str] = []
                if float(st_box["left"]) < float(border_box["left"]) - eps:
                    st_edges.append("left")
                if float(st_box["right"]) > float(border_box["right"]) + eps:
                    st_edges.append("right")
                if float(st_box["bottom"]) < float(border_box["bottom"]) - eps:
                    st_edges.append("bottom")
                if float(st_box["top"]) > float(border_box["top"]) + eps:
                    st_edges.append("top")
                if st_edges:
                    layout_collision_count += 1
                    add_issue(
                        "DRAWING_SURFACE_TEXTURE_BORDER_VIOLATION",
                        "warn",
                        "layout",
                        "C10 E3 / B03 §5",
                        f"Sheet '{sname}': surface texture symbol #{st_idx} crosses KV border on edge(s): {', '.join(st_edges)}.",
                        10,
                        sheet=sname,
                        symbol_index=st_idx,
                        edges=st_edges,
                    )
            for v in views:
                overlaps, area = _boxes_overlap_mm(st_box, v.get("box_mm"), clearance_mm=0.0)
                if overlaps:
                    layout_collision_count += 1
                    add_issue(
                        "DRAWING_SURFACE_TEXTURE_VIEW_OVERLAP",
                        "warn",
                        "layout",
                        "C10 E3 / B03 §5",
                        f"Sheet '{sname}': surface texture symbol #{st_idx} overlaps view '{v.get('name', '')}' ({area} mm^2).",
                        8,
                        sheet=sname,
                        symbol_index=st_idx,
                        view=v.get("name"),
                    )

        # 5. Parts-list overlap checks
        for pi, pl in enumerate(plists):
            pbox = pl.get("box_mm")
            if not pbox:
                continue
            # Allow tangent seating right on top edge of KTM BL (-0.5 mm clearance); flag true interior intrusion
            if tb_box:
                overlaps, area = _boxes_overlap_mm(pbox, tb_box, clearance_mm=-0.5)
                if overlaps:
                    layout_collision_count += 1
                    add_issue(
                        "DRAWING_PARTS_LIST_TITLEBLOCK_COLLISION",
                        "blocked",
                        "layout",
                        "C10 I1 / C09 §6",
                        f"Sheet '{sname}': PartsList #{pi + 1} intrudes into TitleBlock '{tb_name or 'KTM BL'}' ({area} mm^2).",
                        20,
                        sheet=sname,
                        parts_list_index=pi + 1,
                    )
            for v in views:
                overlaps, area = _boxes_overlap_mm(pbox, v.get("box_mm"), clearance_mm=0.0)
                if overlaps:
                    layout_collision_count += 1
                    add_issue(
                        "DRAWING_PARTS_LIST_VIEW_OVERLAP",
                        "blocked",
                        "layout",
                        "C10 I1 / C09 §6",
                        f"Sheet '{sname}': PartsList #{pi + 1} overlaps view '{v.get('name', '')}' ({area} mm^2).",
                        20,
                        sheet=sname,
                        parts_list_index=pi + 1,
                        view=v.get("name"),
                    )
            for ni, note in enumerate(notes):
                overlaps, area = _boxes_overlap_mm(pbox, note.get("box_mm"), clearance_mm=0.0)
                if overlaps:
                    layout_collision_count += 1
                    add_issue(
                        "DRAWING_NOTE_PARTS_LIST_OVERLAP",
                        "warn",
                        "layout",
                        "C10 I1 / C09 §8",
                        f"Sheet '{sname}': note #{ni + 1} overlaps PartsList #{pi + 1} ({area} mm^2).",
                        10,
                        sheet=sname,
                    )

    if total_views == 0 and not any("bang ke" in _safe_str(s.get("name")).lower() for s in sheets):
        add_issue(
            "DRAWING_NO_VIEWS",
            "blocked",
            "layout",
            "C10 B3 / C03 §2",
            "Drawing contains zero DrawingViews.",
            40,
        )
    add_c10("B3", True, total_views > 0 and layout_collision_count == 0, f"Views={total_views}, layout_collisions={layout_collision_count}.")

    # --- STV C10 A5: Standard Scales (C02) ---
    if non_standard_scales:
        for item in non_standard_scales:
            add_issue(
                "DRAWING_NON_STANDARD_SCALE",
                "warn",
                "standard",
                "C10 A5 / C02 §1",
                f"Sheet '{item['sheet']}' view '{item['view']}' uses non-standard scale {item['scale']:g} (not in STV C02 series).",
                8,
                **item,
            )
    add_c10("A5", False, len(non_standard_scales) == 0, f"Non-standard scales: {len(non_standard_scales)}.")

    # --- STV C10 D6 & A05: General Tolerance (TCVN 2263-1:2007-mk) & Disallowed Code Check ---
    pdf_texts = list((pdf_audit or {}).get("all_span_texts") or [])
    combined_texts = [
        *all_note_texts,
        *pdf_texts,
        _safe_str(model_props.get("GeneralTolerance")),
        _safe_str(model_props.get("Description")),
    ]
    joined_upper = "\n".join(combined_texts).upper()

    forbidden_found = [code for code in FORBIDDEN_STANDARD_CODES if code in joined_upper]
    if forbidden_found:
        add_issue(
            "DRAWING_FORBIDDEN_STANDARD_CODE",
            "blocked",
            "standard",
            "A05 / tcvn_mechanical §4",
            f"Disallowed general-tolerance code(s) detected: {', '.join(forbidden_found)}. "
            "Replace with 'Dung sai các kích thước còn lại cấp 12 theo TCVN 2263-1:2007-mk.' per STV A05.",
            30,
            forbidden_codes=forbidden_found,
        )

    has_gen_tol = any(
        _TCVN_2263_RE.search(t) or _ISO_2768_RE.search(t) or _IT_GENERAL_RE.search(t)
        for t in combined_texts
    )
    if not has_gen_tol and not is_assembly:
        add_issue(
            "DRAWING_GENERAL_TOLERANCE_MISSING",
            "blocked",
            "tolerance",
            "C10 D6 / A05 §1",
            "Missing general tolerance declaration (e.g. 'Dung sai các kích thước còn lại cấp 12 theo TCVN 2263-1:2007-mk.') in YCKT notes or iProperties.",
            25,
        )
    add_c10(
        "D6",
        True,
        (has_gen_tol and not forbidden_found) if not is_assembly else (not forbidden_found),
        f"General tolerance present={has_gen_tol}, forbidden_codes={forbidden_found}.",
    )

    # --- STV C10 A3, A4, G2: Required Title Block Model iProperties (<SUBJECT>, <PART NUMBER>, <MATERIAL>, <MASS>) ---
    subject_val = _safe_str(model_props.get("Subject"))
    part_no_val = _safe_str(model_props.get("Part Number"))
    material_val = _safe_str(model_props.get("Material"))
    mass_kg = _safe_float(model_props.get("Mass_kg"))

    if not subject_val:
        add_issue(
            "DRAWING_MISSING_SUBJECT",
            "blocked",
            "metadata",
            "C10 A3-A4 / company_template_vba_spec §2.4",
            "Model iProperty <SUBJECT> (Summary PropId 3) is empty; company KTM/KTM BL part name renders blank.",
            25,
            field="Subject",
        )
    if not part_no_val:
        add_issue(
            "DRAWING_MISSING_PART_NUMBER",
            "blocked",
            "metadata",
            "C10 A3-A4, G4",
            "Model iProperty <PART NUMBER> (Design Tracking PropId 5) is empty.",
            25,
            field="Part Number",
        )
    if not is_assembly and (not material_val or material_val.lower() == "generic"):
        add_issue(
            "DRAWING_MISSING_OR_GENERIC_MATERIAL",
            "blocked",
            "metadata",
            "C10 G2 / C08 §5",
            f"Part iProperty <MATERIAL> is '{material_val or '<empty>'}'; assign a valid TCVN material designation.",
            20,
            field="Material",
        )
    if mass_kg is None or mass_kg <= 0:
        add_issue(
            "DRAWING_MASS_UNAVAILABLE",
            "warn",
            "metadata",
            "C10 A3 / company_template_vba_spec §2.4",
            "Model physical <MASS> is missing or <= 0 kg; verify material density and run Update2(True).",
            5,
            field="Mass",
        )
    add_c10(
        "A3_A4_G2",
        True,
        bool(subject_val and part_no_val and (is_assembly or (material_val and material_val.lower() != "generic"))),
        f"Subject={bool(subject_val)}, PartNumber={bool(part_no_val)}, Material='{material_val}', Mass_kg={mass_kg}.",
    )

    # --- STV C10 D7 & A01 §6.1: Comma-Decimal Convention ---
    comma_marker_ok = dec_marker is None or int(dec_marker) == int(DecimalMarkerTypeEnum.kCommaDecimalMarker)
    if not comma_marker_ok:
        add_issue(
            "DRAWING_DOT_DECIMAL_MARKER",
            "warn",
            "standard",
            "C10 D7 / A01 §6.1",
            "ActiveStandardStyle.DecimalMarkerType is period ('.'); TCVN requires comma (',') decimal separator.",
            8,
        )
    dot_hits = _find_dot_decimal_violations([*all_note_texts, *all_dim_texts])
    if dot_hits:
        add_issue(
            "DRAWING_DOT_DECIMAL_TEXT",
            "warn",
            "standard",
            "C10 D7 / A01 §6.1",
            f"Found dot-decimal value(s) in drawing text where TCVN expects comma decimals: {', '.join(dot_hits[:8])}.",
            5,
            examples=dot_hits[:10],
        )
    add_c10("D7", False, comma_marker_ok and not dot_hits, f"CommaMarker={comma_marker_ok}, dot_text_hits={len(dot_hits)}.")

    # --- STV C10 C6: Overridden Dimension Values ---
    if overridden_dims > 0:
        add_issue(
            "DRAWING_OVERRIDDEN_DIMENSIONS",
            "warn",
            "dimensions",
            "C10 C6 / C04 §9",
            f"Drawing contains {overridden_dims} dimension(s) with overridden model values.",
            8,
            count=overridden_dims,
        )

    # --- STV C10 I1-I4: Assembly Drawing Parts List & Balloon Checks ---
    if is_assembly:
        if total_parts_lists == 0:
            add_issue(
                "DRAWING_ASSEMBLY_PARTS_LIST_MISSING",
                "blocked",
                "assembly",
                "C10 I1, I4 / C09 §6",
                "Assembly drawing has no Parts List (Bảng kê).",
                25,
            )
        if total_balloons == 0:
            add_issue(
                "DRAWING_ASSEMBLY_BALLOONS_MISSING",
                "blocked",
                "assembly",
                "C10 I3 / C09 §5",
                "Assembly drawing has zero position Balloons (Số vị trí).",
                20,
            )
        add_c10("I1_I4", True, total_parts_lists > 0 and total_balloons > 0, f"PartsLists={total_parts_lists}, Balloons={total_balloons}.")
    else:
        add_c10("I1_I4", False, None, "Part drawing (assembly section I not applicable).")

    # --- PDF Visual & Text Audit Findings ---
    if pdf_audit is not None:
        if not pdf_audit.get("exists"):
            add_issue(
                "DRAWING_PDF_MISSING",
                "blocked",
                "pdf",
                "C10",
                f"Exported PDF does not exist: {pdf_audit.get('path')}.",
                30,
            )
        elif pdf_audit.get("pymupdf_available"):
            if pdf_audit.get("blank_pages"):
                add_issue(
                    "DRAWING_PDF_BLANK_PAGE",
                    "blocked",
                    "pdf",
                    "C10",
                    f"Exported PDF contains blank page(s): {pdf_audit['blank_pages']}.",
                    35,
                    blank_pages=pdf_audit["blank_pages"],
                )
            broken = (pdf_audit.get("vietnamese_glyph_check") or {}).get("broken_glyph_hits") or []
            if broken:
                add_issue(
                    "DRAWING_PDF_BROKEN_VIETNAMESE_GLYPHS",
                    "blocked",
                    "pdf",
                    "C10 A6 / tcvn_mechanical §5",
                    f"Exported PDF contains {len(broken)} text span(s) with missing/broken Unicode glyphs.",
                    25,
                    broken_spans=broken[:10],
                )
            pdf_overlaps = pdf_audit.get("overlaps") or []
            if pdf_overlaps:
                add_issue(
                    "DRAWING_PDF_TEXT_OVERLAP",
                    "warn",
                    "pdf",
                    "C10 C5",
                    f"Exported PDF has {len(pdf_overlaps)} overlapping vector text bounding-box pair(s).",
                    10,
                    overlap_count=len(pdf_overlaps),
                    sample_overlaps=pdf_overlaps[:5],
                )
        else:
            add_issue(
                "DRAWING_PDF_PARSER_UNAVAILABLE",
                "warn",
                "pdf",
                "C10 A6",
                "PyMuPDF (fitz) is unavailable; PDF text overlap and glyph verification degraded gracefully.",
                5,
            )

    # --- Optional Spec Cross-Checks ---
    if spec is not None:
        expected_proj = _safe_str(spec.get("projection")).lower()
        if expected_proj == "first_angle" and first_angle is False:
            add_issue(
                "DRAWING_SPEC_PROJECTION_MISMATCH",
                "blocked",
                "spec",
                "C10 B1",
                "Drawing projection does not match DrawingSpec.projection='first_angle'.",
                15,
            )

    # Final status aggregation
    blocked_issues = [item for item in issues if item["severity"] == "blocked"]
    warn_issues = [item for item in issues if item["severity"] == "warn"]
    if blocked_issues:
        status = "blocked"
    elif warn_issues:
        status = "warn"
    else:
        status = "pass"

    try:
        stv_ver = load_stv_version()
    except Exception:
        stv_ver = "unknown"

    return {
        "ok": status != "blocked",
        "status": status,
        "score": int(score),
        "stv_standard_version": stv_ver,
        "document_name": structure.get("document_name"),
        "is_assembly": is_assembly,
        "summary": {
            "sheet_count": len(sheets),
            "view_count": total_views,
            "parts_list_count": total_parts_lists,
            "balloon_count": total_balloons,
            "layout_collision_count": layout_collision_count,
            "blocked_issue_count": len(blocked_issues),
            "warning_issue_count": len(warn_issues),
            "c10_passed": sum(1 for c in c10_checks if c["status"] == "pass"),
            "c10_warn": sum(1 for c in c10_checks if c["status"] == "warn"),
            "c10_blocked": sum(1 for c in c10_checks if c["status"] == "blocked"),
            "c10_not_applicable": sum(1 for c in c10_checks if c["status"] == "not_applicable"),
        },
        "c10_checklist": c10_checks,
        "issues": issues,
        "structure": structure,
        "pdf_audit": pdf_audit,
        "manual_review_required": status != "pass",
        "reviewed_at": datetime.now(timezone.utc).isoformat(),
    }


# ---------------------------------------------------------------------------
# 4. End-to-End Drawing QA Entry Point (`review_drawing`)
# ---------------------------------------------------------------------------


def review_drawing(
    app: Any = None,
    dwg_doc: Any = None,
    *,
    sheet_name: str | None = None,
    pdf_path: str | Path | None = None,
    structure: Mapping[str, Any] | None = None,
    spec: Mapping[str, Any] | None = None,
    output_dir: str | Path | None = None,
    report_path: str | Path | None = None,
    basename: str | None = None,
    render_pdf_pngs: bool = False,
    dpi: int = 150,
    allow_extended_scales: bool = True,
    workspace_root: str | Path | None = None,
) -> dict[str, Any]:
    """Run full 2D drawing geometric/layout QA, STV ``C10`` compliance audit, and PDF verification.

    Can operate on a live Inventor ``DrawingDocument`` OR an offline normalized ``structure`` dict.
    Persists ``<basename>_drawing_review.json`` inside ``CAD-Workspace\\Inventor`` when
    ``output_dir`` or ``report_path`` is provided.
    """
    if structure is not None:
        normalized_structure = dict(structure)
    else:
        target_doc = dwg_doc if dwg_doc is not None else getattr(app, "ActiveDocument", None)
        if target_doc is None:
            return {
                "ok": False,
                "status": "blocked",
                "score": 0,
                "issues": [
                    {
                        "code": "DRAWING_DOCUMENT_MISSING",
                        "severity": "blocked",
                        "category": "runtime",
                        "stv_clause": "C10",
                        "message": "No active Autodesk Inventor DrawingDocument or structure provided.",
                    }
                ],
                "manual_review_required": True,
            }
        normalized_structure = inspect_drawing_structure_mm(target_doc, sheet_name=sheet_name)

    resolved_base = (
        basename
        or Path(str(normalized_structure.get("document_name") or "drawing")).stem
        or "drawing"
    )

    resolved_out_dir: Path | None = None
    if output_dir is not None:
        resolved_out_dir = ensure_inside_cad_workspace(Path(output_dir), workspace_root=workspace_root)
        resolved_out_dir.mkdir(parents=True, exist_ok=True)

    pdf_audit: dict[str, Any] | None = None
    if pdf_path is not None and str(pdf_path).strip():
        png_dir = (resolved_out_dir / "review_pngs") if (render_pdf_pngs and resolved_out_dir is not None) else None
        pdf_audit = audit_pdf_document(
            pdf_path,
            render_png_dir=png_dir,
            basename=resolved_base,
            dpi=dpi,
            workspace_root=workspace_root,
        )
        if render_pdf_pngs and resolved_out_dir is None:
            pdf_audit.setdefault("warnings", []).append(
                "render_pdf_pngs=True was requested without output_dir; PDF page PNGs were not rendered."
            )

    report = evaluate_drawing_review(
        normalized_structure,
        pdf_audit=pdf_audit,
        spec=spec,
        allow_extended_scales=allow_extended_scales,
    )

    saved_report_path: Path | None = None
    if report_path is not None and str(report_path).strip():
        saved_report_path = ensure_inside_cad_workspace(Path(report_path), workspace_root=workspace_root)
    elif resolved_out_dir is not None:
        saved_report_path = resolved_out_dir / f"{resolved_base}_drawing_review.json"

    if saved_report_path is not None:
        saved_report_path.parent.mkdir(parents=True, exist_ok=True)
        # Exclude bulky raw PDF span list before serializing clean report
        serializable = dict(report)
        if isinstance(serializable.get("pdf_audit"), dict):
            pdf_clean = {k: v for k, v in serializable["pdf_audit"].items() if k != "all_span_texts"}
            serializable["pdf_audit"] = pdf_clean
        saved_report_path.write_text(
            json.dumps(serializable, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        report["report_path"] = str(saved_report_path)

    return report
