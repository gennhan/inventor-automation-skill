"""Autodesk Inventor automated TCVN 2D engineering drawing engine (Major 25-31).

1-to-1 functional parity with SolidWorks ``sw_drawing.py``, engineered natively for
Autodesk Inventor 2021+ COM, the company master template ``TTCN-Arial - Inventor 2021.idw``,
and strict STV Mechanical Standard v1.1.0 compliance:

- Every drawing coordinate passed into Inventor COM is explicitly converted from external
  millimeters (``mm``) to Inventor internal centimeters (``cm``) via ``mm_to_cm()`` (``mm / 10.0``).
- Every bounding box or coordinate read back from Inventor COM is converted from ``cm`` to ``mm``
  via ``cm_to_mm()`` (``cm * 10.0``).
- Every COM collection traversal uses strict 1-based indexing (``iter_com_collection`` /
  ``get_com_item``).
- Mutating drawing operations execute inside ``inventor_transaction()`` and file/template
  operations execute inside ``silent_operation()``.
- Enforces company template priority (``TTCN-Arial - Inventor 2021.idw`` first; stock
  ``ISO.idw`` strictly fallback with explicit warning), ``ActiveStandardStyle == "TCVN"``,
  and ``FirstAngleProjection == True``.
- Ports ``RULE INVENTOR TÊN SHEET và MÃ BẢN VẼ.txt`` (sheet auto-naming as
  ``<Stock Number>-<Part Number>`` from ``Design Tracking Properties`` PropId 55 & PropId 5).
- Reuses ``inv_export.export_via_translator`` with the verified ``_set_nvm_option``
  ``DISPATCH_PROPERTYPUT`` overwrite fix for Inventor 2021 PDF Translator options.
"""

from __future__ import annotations

import math
import os
import re
import unicodedata
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape as xml_escape

try:
    from inv_connect import (
        cm_to_mm,
        ensure_inside_cad_workspace,
        get_com_item,
        inventor_transaction,
        iter_com_collection,
        mm_to_cm,
        resolve_metric_templates,
        silent_operation,
    )
    from inv_document_data import (
        read_property,
        set_tcvn_metadata,
    )
    from inv_drawing_spec import (
        ACTIVE_BORDER_NAME,
        ACTIVE_STANDARD_NAME,
        DEFAULT_YCKT_HEADING,
        DEFAULT_YCKT_TEXT_STYLE,
        FORBIDDEN_STANDARD_CODES,
        MASTER_DRAWING_TEMPLATE_NAME,
        ORIENTATION_ENUM_BY_NAME,
        SHEET_PRESETS,
        SHEET_SIZE_ENUM_BY_NAME,
        DrawingSpec,
        TechnicalRequirementsSpec,
        compute_sheet_zones,
        format_scale_string,
        load_stv_site_config,
        normalize_sheet_preset,
        parse_scale,
        plan_standard_view_layout,
        resolve_base_view_orientation,
        resolve_view_style_enum,
        select_standard_scale,
        validate_drawing_spec,
    )
    from inv_enums import (
        Curve2dTypeEnum,
        CurveTypeEnum,
        DecimalMarkerTypeEnum,
        DocumentTypeEnum,
        DrawingEdgeTypeEnum,
        DrawingViewStyleEnum,
        DrawingViewTypeEnum,
        ObjectTypeEnum,
        PDF_TRANSLATOR_CLSID,
        PROPERTY_SET_DESIGN_TRACKING_FMTID,
        PROPERTY_SET_DESIGN_TRACKING_NAME,
        PROPERTY_SET_SUMMARY_FMTID,
        PROPERTY_SET_SUMMARY_NAME,
        PointIntentEnum,
        PrintRangeEnum,
        TitleBlockLocationEnum,
        drawing_view_style_name,
        drawing_view_type_name,
        page_orientation_name,
        sheet_size_name,
    )
    from inv_export import (
        export_via_translator,
        save_document,
        save_document_as,
    )
    from inv_measure import collect_bounding_box
except ImportError:
    from .inv_connect import (  # type: ignore[no-redef]
        cm_to_mm,
        ensure_inside_cad_workspace,
        get_com_item,
        inventor_transaction,
        iter_com_collection,
        mm_to_cm,
        resolve_metric_templates,
        silent_operation,
    )
    from .inv_document_data import (  # type: ignore[no-redef]
        read_property,
        set_tcvn_metadata,
    )
    from .inv_drawing_spec import (  # type: ignore[no-redef]
        ACTIVE_BORDER_NAME,
        ACTIVE_STANDARD_NAME,
        DEFAULT_YCKT_HEADING,
        DEFAULT_YCKT_TEXT_STYLE,
        FORBIDDEN_STANDARD_CODES,
        MASTER_DRAWING_TEMPLATE_NAME,
        ORIENTATION_ENUM_BY_NAME,
        SHEET_PRESETS,
        SHEET_SIZE_ENUM_BY_NAME,
        DrawingSpec,
        TechnicalRequirementsSpec,
        compute_sheet_zones,
        format_scale_string,
        load_stv_site_config,
        normalize_sheet_preset,
        parse_scale,
        plan_standard_view_layout,
        resolve_base_view_orientation,
        resolve_view_style_enum,
        select_standard_scale,
        validate_drawing_spec,
    )
    from .inv_enums import (  # type: ignore[no-redef]
        Curve2dTypeEnum,
        CurveTypeEnum,
        DecimalMarkerTypeEnum,
        DocumentTypeEnum,
        DrawingEdgeTypeEnum,
        DrawingViewStyleEnum,
        DrawingViewTypeEnum,
        ObjectTypeEnum,
        PDF_TRANSLATOR_CLSID,
        PROPERTY_SET_DESIGN_TRACKING_FMTID,
        PROPERTY_SET_DESIGN_TRACKING_NAME,
        PROPERTY_SET_SUMMARY_FMTID,
        PROPERTY_SET_SUMMARY_NAME,
        PointIntentEnum,
        PrintRangeEnum,
        TitleBlockLocationEnum,
        drawing_view_style_name,
        drawing_view_type_name,
        page_orientation_name,
        sheet_size_name,
    )
    from .inv_export import (  # type: ignore[no-redef]
        export_via_translator,
        save_document,
        save_document_as,
    )
    from .inv_measure import collect_bounding_box  # type: ignore[no-redef]


_PRINT_RANGE_MAP: dict[str, int] = {
    "current": int(PrintRangeEnum.kPrintCurrentSheet),
    "all": int(PrintRangeEnum.kPrintAllSheets),
    "range": int(PrintRangeEnum.kPrintSheetRange),
}


# ---------------------------------------------------------------------------
# Internal COM Geometry, Unit Conversion, and Property Helpers
# ---------------------------------------------------------------------------


def _create_point2d_from_mm(app: Any, x_mm: float, y_mm: float) -> Any:
    """Create an Inventor ``Point2d`` converting external ``mm`` to internal ``cm`` (``mm / 10.0``)."""
    tg = getattr(app, "TransientGeometry", None)
    if tg is None:
        raise RuntimeError("Inventor Application.TransientGeometry is unavailable.")
    x_cm = mm_to_cm(float(x_mm))  # mm -> Inventor internal cm (mm / 10.0)
    y_cm = mm_to_cm(float(y_mm))  # mm -> Inventor internal cm (mm / 10.0)
    return tg.CreatePoint2d(x_cm, y_cm)


def _point2d_to_mm(pt: Any) -> list[float] | None:
    """Read an Inventor ``Point2d`` (internal ``cm``) as ``[x_mm, y_mm]``."""
    if pt is None:
        return None
    try:
        x_cm = float(getattr(pt, "X"))
        y_cm = float(getattr(pt, "Y"))
        if not (math.isfinite(x_cm) and math.isfinite(y_cm)):
            return None
        return [round(cm_to_mm(x_cm), 4), round(cm_to_mm(y_cm), 4)]
    except Exception:
        return None


def _run_in_transaction(app: Any, doc: Any, name: str, fn: Any) -> Any:
    """Execute ``fn()`` inside ``inventor_transaction`` when TransactionManager is available."""
    if app is not None and doc is not None and getattr(app, "TransactionManager", None) is not None:
        with inventor_transaction(app, doc, name):
            return fn()
    return fn()


def _require_drawing_document(app: Any, drawing_doc: Any = None) -> Any:
    """Validate and return an active or explicit Inventor ``DrawingDocument``."""
    doc = drawing_doc if drawing_doc is not None else getattr(app, "ActiveDocument", None)
    if doc is None:
        raise RuntimeError("No active Autodesk Inventor DrawingDocument is open.")
    doc_type = getattr(doc, "DocumentType", None)
    if doc_type is not None and int(doc_type) != int(DocumentTypeEnum.kDrawingDocumentObject):
        raise RuntimeError(
            f"Expected an Inventor DrawingDocument (.idw/.dwg, DocumentType=12292); "
            f"got DocumentType={doc_type} ('{getattr(doc, 'DisplayName', '')}')."
        )
    return doc


def _resolve_target_sheet(drawing_doc: Any, sheet_name: str | None = None) -> Any:
    """Return the named sheet or ``drawing_doc.ActiveSheet``."""
    if sheet_name:
        sheets = getattr(drawing_doc, "Sheets", None)
        if sheets is not None:
            target_l = sheet_name.strip().lower()
            for _idx, sh in iter_com_collection(sheets):
                sname = str(getattr(sh, "Name", "") or "")
                if sname.lower() == target_l or sname.lower().startswith(target_l):
                    return sh
        raise LookupError(f"Sheet '{sheet_name}' not found in DrawingDocument.")
    active = getattr(drawing_doc, "ActiveSheet", None)
    if active is None:
        sheets = getattr(drawing_doc, "Sheets", None)
        if sheets is not None and int(getattr(sheets, "Count", 0)) > 0:
            return get_com_item(sheets, 1)
        raise RuntimeError("DrawingDocument has no ActiveSheet.")
    return active


def _find_open_document_by_path(app: Any, path: Path) -> Any | None:
    docs = getattr(app, "Documents", None)
    if docs is None:
        return None
    target_norm = os.path.normcase(str(path.resolve()))
    try:
        for _idx, candidate in iter_com_collection(docs):
            full = str(getattr(candidate, "FullFileName", "") or "").strip()
            if full and os.path.normcase(str(Path(full).resolve())) == target_norm:
                return candidate
    except Exception:
        return None
    return None


def _resolve_model_document(app: Any, model_doc_or_path: Any) -> tuple[Any, bool]:
    """Resolve a live COM model document from a COM object or file path.

    Returns ``(model_doc, opened_by_us)``.
    """
    if model_doc_or_path is None:
        active = getattr(app, "ActiveDocument", None)
        if active is None:
            raise RuntimeError("No model document provided and no ActiveDocument is open.")
        return active, False

    if not isinstance(model_doc_or_path, (str, Path)):
        return model_doc_or_path, False

    model_path = Path(os.path.expandvars(str(model_doc_or_path))).expanduser().resolve()
    existing = _find_open_document_by_path(app, model_path)
    if existing is not None:
        return existing, False

    if not model_path.is_file():
        raise FileNotFoundError(f"Source 3D model file does not exist: {model_path}")

    with silent_operation(app):
        # Open invisibly (OpenVisible=False) when creating drawings so UI stays clean
        opened = app.Documents.Open(str(model_path), False)
    return opened, True


def _read_prop_by_id_or_name(
    doc: Any,
    set_name: str,
    fmtid: str,
    prop_id: int,
    prop_name: str,
) -> str:
    """Read an iProperty cleanly using PropId first (matching VBA/iLogic), then Name fallback."""
    prop_sets = getattr(doc, "PropertySets", None)
    if prop_sets is not None:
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
                    ps_name = str(getattr(ps, "Name", "") or "").lower()
                    ps_fmt = str(getattr(ps, "InternalName", "") or "").upper()
                    if ps_name == set_name.lower() or ps_fmt == fmtid.upper():
                        target_ps = ps
                        break
            except Exception:
                target_ps = None

        if target_ps is not None:
            by_id = getattr(target_ps, "ItemByPropId", None)
            if callable(by_id):
                try:
                    prop = by_id(prop_id)
                    if prop is not None:
                        val = getattr(prop, "Value", None)
                        if val is not None:
                            return str(val).strip()
                except Exception:
                    pass
            try:
                prop = target_ps.Item(prop_name)
                if prop is not None:
                    val = getattr(prop, "Value", None)
                    if val is not None:
                        return str(val).strip()
            except Exception:
                pass

    # Fallback to inv_document_data.read_property
    try:
        res = read_property(doc, prop_name, property_set=set_name)
        val = res.get("value")
        return str(val).strip() if val is not None else ""
    except Exception:
        return ""


def _read_view_metadata(view: Any) -> dict[str, Any]:
    """Read back verified DrawingView geometry converting Inventor internal ``cm`` -> ``mm``."""
    name = str(getattr(view, "Name", "") or "")
    scale_val = getattr(view, "Scale", None)
    try:
        scale_float = float(scale_val) if scale_val is not None else None
    except (TypeError, ValueError):
        scale_float = None

    scale_str = str(getattr(view, "ScaleString", "") or "")
    if not scale_str and scale_float:
        scale_str = format_scale_string(scale_float)

    center_mm = _point2d_to_mm(getattr(view, "Center", None)) or _point2d_to_mm(
        getattr(view, "Position", None)
    )
    top_cm = getattr(view, "Top", None)
    left_cm = getattr(view, "Left", None)
    width_cm = getattr(view, "Width", None)
    height_cm = getattr(view, "Height", None)

    box_mm: dict[str, float] | None = None
    width_mm: float | None = None
    height_mm: float | None = None
    try:
        if all(v is not None for v in (top_cm, left_cm, width_cm, height_cm)):
            left_m = cm_to_mm(float(left_cm))
            top_m = cm_to_mm(float(top_cm))
            width_mm = round(cm_to_mm(float(width_cm)), 4)
            height_mm = round(cm_to_mm(float(height_cm)), 4)
            box_mm = {
                "left": round(left_m, 4),
                "bottom": round(top_m - height_mm, 4),
                "right": round(left_m + width_mm, 4),
                "top": round(top_m, 4),
            }
            if center_mm is None:
                center_mm = [
                    round(left_m + width_mm / 2.0, 4),
                    round(top_m - height_mm / 2.0, 4),
                ]
    except (TypeError, ValueError):
        box_mm = None

    view_type_code = getattr(view, "ViewType", None)
    view_style_code = getattr(view, "ViewStyle", None)

    return {
        "name": name,
        "view_type": (
            drawing_view_type_name(int(view_type_code)) if view_type_code is not None else None
        ),
        "view_style": (
            drawing_view_style_name(int(view_style_code)) if view_style_code is not None else None
        ),
        "scale": scale_float,
        "scale_string": scale_str,
        "center_mm": center_mm,
        "width_mm": width_mm,
        "height_mm": height_mm,
        "box_mm": box_mm,
        "show_label": bool(getattr(view, "ShowLabel", False)),
    }


def _find_view_by_name(sheet: Any, view_name: str | None) -> Any:
    """Resolve a ``DrawingView`` on ``sheet`` by exact/case-insensitive name (or first view if omitted)."""
    views = getattr(sheet, "DrawingViews", None)
    if views is None or int(getattr(views, "Count", 0)) == 0:
        raise RuntimeError(f"Sheet '{getattr(sheet, 'Name', '')}' has no DrawingViews.")
    if not view_name:
        return get_com_item(views, 1)
    target_l = str(view_name).strip().lower()
    for _idx, v in iter_com_collection(views):
        if str(getattr(v, "Name", "") or "").strip().lower() == target_l:
            return v
    raise LookupError(f"DrawingView '{view_name}' not found on sheet '{getattr(sheet, 'Name', '')}'.")


def _format_inventor_xml_text(lines: Sequence[str]) -> str:
    """Escape plain text lines for Inventor ``GeneralNotes`` XML ``FormattedText``."""
    escaped = [xml_escape(str(line)) for line in lines]
    return "<Br/>".join(escaped)


# ---------------------------------------------------------------------------
# 1. Template Resolution, Model Title-Block Pre-Check & VBA Sheet Auto-Naming
# ---------------------------------------------------------------------------


def resolve_drawing_template(
    app: Any = None,
    *,
    template_path: str | Path | None = None,
    templates_root: str | Path | None = None,
) -> dict[str, Any]:
    """Resolve the drawing template prioritizing ``TTCN-Arial - Inventor 2021.idw``.

    Priority order per STV Mechanical Standard:
    1. Explicit ``template_path`` argument.
    2. ``INV_DRAWING_TEMPLATE`` environment variable (handled by ``resolve_metric_templates``).
    3. Machine-local ``standards/config/site.local.json`` ``inventor.template_ban_ve_hstk``.
    4. ``TTCN-Arial - Inventor 2021.idw`` discovered via ``inv_connect.resolve_metric_templates``.
    5. Stock ``ISO.idw`` / ``DIN.idw`` strictly as fallback with explicit warning.
    """
    warnings: list[str] = []

    if template_path is not None and str(template_path).strip():
        explicit = Path(os.path.expandvars(str(template_path))).expanduser().resolve()
        if not explicit.is_file():
            raise FileNotFoundError(f"Requested drawing template does not exist: {explicit}")
        is_company = explicit.name.lower() == MASTER_DRAWING_TEMPLATE_NAME.lower()
        return {
            "ok": True,
            "template_path": str(explicit),
            "template_name": explicit.name,
            "is_company_template": is_company,
            "fallback_used": False,
            "source": "explicit_argument",
            "warnings": warnings,
        }

    # Check site.local.json when INV_DRAWING_TEMPLATE is not set
    if not os.environ.get("INV_DRAWING_TEMPLATE", "").strip():
        site_cfg = load_stv_site_config()
        site_tpl = (site_cfg.get("inventor") or {}).get("template_ban_ve_hstk")
        if isinstance(site_tpl, str) and site_tpl.strip():
            site_path = Path(os.path.expandvars(site_tpl)).expanduser()
            if site_path.is_file():
                is_company = site_path.name.lower() == MASTER_DRAWING_TEMPLATE_NAME.lower()
                return {
                    "ok": True,
                    "template_path": str(site_path.resolve()),
                    "template_name": site_path.name,
                    "is_company_template": is_company,
                    "fallback_used": False,
                    "source": "stv_site_local_json",
                    "warnings": warnings,
                }

    resolved_info = resolve_metric_templates(app=app, templates_root=templates_root)
    idw_path_str = (resolved_info.get("templates") or {}).get("drawing_idw")
    if not idw_path_str:
        raise FileNotFoundError(
            f"Unable to locate '{MASTER_DRAWING_TEMPLATE_NAME}' or fallback Metric '.idw' template. "
            "Configure INV_DRAWING_TEMPLATE or Inventor TemplatesPath."
        )

    idw_path = Path(idw_path_str)
    is_company = idw_path.name.lower() == MASTER_DRAWING_TEMPLATE_NAME.lower()
    fallback_used = not is_company
    if fallback_used:
        warnings.append(
            f"Company master template '{MASTER_DRAWING_TEMPLATE_NAME}' was not found; "
            f"falling back to '{idw_path.name}'. Verify TCVN standard, KV border, and KTM title block."
        )

    return {
        "ok": True,
        "template_path": str(idw_path),
        "template_name": idw_path.name,
        "is_company_template": is_company,
        "fallback_used": fallback_used,
        "source": (
            "env_override"
            if resolved_info.get("drawing_template_override")
            else ("company_template" if is_company else "metric_fallback")
        ),
        "warnings": warnings,
    }


def check_model_title_block_iproperties(model_doc: Any) -> dict[str, Any]:
    """Pre-check referenced model iProperties bound by ``TTCN-Arial - Inventor 2021.idw`` TitleBlocks.

    All company TitleBlocks (``KTM``, ``KTM BL``, ``KTM BK``, ``DK``, ``BS``) read directly from
    ``Document='model'`` iProperties: ``<SUBJECT>`` (PropId 3), ``<PART NUMBER>`` (PropId 5),
    ``<PROJECT>`` (PropId 7), ``<MATERIAL>`` (PropId 20), ``<DESCRIPTION>`` (PropId 29),
    and ``<STOCK NUMBER>`` (PropId 55, used for sheet auto-naming).
    """
    subject = _read_prop_by_id_or_name(
        model_doc, PROPERTY_SET_SUMMARY_NAME, PROPERTY_SET_SUMMARY_FMTID, 3, "Subject"
    )
    title = _read_prop_by_id_or_name(
        model_doc, PROPERTY_SET_SUMMARY_NAME, PROPERTY_SET_SUMMARY_FMTID, 2, "Title"
    )
    part_number = _read_prop_by_id_or_name(
        model_doc, PROPERTY_SET_DESIGN_TRACKING_NAME, PROPERTY_SET_DESIGN_TRACKING_FMTID, 5, "Part Number"
    )
    project = _read_prop_by_id_or_name(
        model_doc, PROPERTY_SET_DESIGN_TRACKING_NAME, PROPERTY_SET_DESIGN_TRACKING_FMTID, 7, "Project"
    )
    material = _read_prop_by_id_or_name(
        model_doc, PROPERTY_SET_DESIGN_TRACKING_NAME, PROPERTY_SET_DESIGN_TRACKING_FMTID, 20, "Material"
    )
    description = _read_prop_by_id_or_name(
        model_doc, PROPERTY_SET_DESIGN_TRACKING_NAME, PROPERTY_SET_DESIGN_TRACKING_FMTID, 29, "Description"
    )
    stock_number = _read_prop_by_id_or_name(
        model_doc, PROPERTY_SET_DESIGN_TRACKING_NAME, PROPERTY_SET_DESIGN_TRACKING_FMTID, 55, "Stock Number"
    )

    doc_type = getattr(model_doc, "DocumentType", int(DocumentTypeEnum.kPartDocumentObject))
    is_assembly = int(doc_type) == int(DocumentTypeEnum.kAssemblyDocumentObject)

    fields = {
        "Subject": subject,
        "Title": title,
        "Part Number": part_number,
        "Project": project,
        "Material": material,
        "Description": description,
        "Stock Number": stock_number,
    }

    missing_critical: list[str] = []
    warnings: list[str] = []
    if not subject:
        missing_critical.append("Subject")
        warnings.append(
            "Model iProperty 'Subject' (Summary PropId 3 -> <SUBJECT>) is empty; "
            "company KTM/KTM BL title block part name will render blank."
        )
    if not part_number:
        missing_critical.append("Part Number")
        warnings.append(
            "Model iProperty 'Part Number' (Design Tracking PropId 5 -> <PART NUMBER>) is empty."
        )
    if not is_assembly and (not material or material.lower() == "generic"):
        missing_critical.append("Material")
        warnings.append(
            f"Part iProperty 'Material' is '{material or ''}' (expected TCVN material designation per STV C08)."
        )

    missing_optional = [k for k in ("Project", "Description", "Stock Number") if not fields[k]]

    return {
        "ok": True,
        "complete": len(missing_critical) == 0,
        "is_assembly": is_assembly,
        "fields": fields,
        "missing_critical": missing_critical,
        "missing_optional": missing_optional,
        "warnings": warnings,
    }


def sync_sheet_names(
    app: Any,
    drawing_doc: Any = None,
    *,
    sheet: Any = None,
) -> dict[str, Any]:
    """Port of ``RULE INVENTOR TÊN SHEET và MÃ BẢN VẼ.txt``: auto-name drawing sheets.

    For each sheet with at least one drawing view, reads ``Stock Number`` (PropId 55) and
    ``Part Number`` (PropId 5) from ``Design Tracking Properties`` of the first view's
    referenced model, and sets ``sheet.Name`` to ``<Stock Number>-<Part Number>``
    (falling back cleanly to ``<Part Number>`` when ``Stock Number`` is empty).
    """
    doc = _require_drawing_document(app, drawing_doc)
    if sheet is not None:
        target_sheets = [sheet]
    else:
        sheets_col = getattr(doc, "Sheets", None)
        target_sheets = [sh for _idx, sh in iter_com_collection(sheets_col)] if sheets_col is not None else []

    results: list[dict[str, Any]] = []
    used_names: set[str] = set()
    updated = 0
    skipped = 0

    def _apply() -> None:
        nonlocal updated, skipped
        for sh in target_sheets:
            old_name = str(getattr(sh, "Name", "") or "")
            views = getattr(sh, "DrawingViews", None)
            if views is None or int(getattr(views, "Count", 0)) == 0:
                skipped += 1
                results.append(
                    {
                        "previous_name": old_name,
                        "new_name": old_name,
                        "action": "skipped_no_views",
                    }
                )
                continue

            first_view = get_com_item(views, 1)
            ref_desc = getattr(first_view, "ReferencedDocumentDescriptor", None)
            model_doc = getattr(ref_desc, "ReferencedDocument", None) if ref_desc is not None else None
            if model_doc is None:
                skipped += 1
                results.append(
                    {
                        "previous_name": old_name,
                        "new_name": old_name,
                        "action": "skipped_no_referenced_model",
                    }
                )
                continue

            stock_no = _read_prop_by_id_or_name(
                model_doc,
                PROPERTY_SET_DESIGN_TRACKING_NAME,
                PROPERTY_SET_DESIGN_TRACKING_FMTID,
                55,
                "Stock Number",
            )
            part_no = _read_prop_by_id_or_name(
                model_doc,
                PROPERTY_SET_DESIGN_TRACKING_NAME,
                PROPERTY_SET_DESIGN_TRACKING_FMTID,
                5,
                "Part Number",
            )

            if stock_no and part_no:
                base_name = f"{stock_no}-{part_no}"
            elif part_no:
                base_name = part_no
            elif stock_no:
                base_name = stock_no
            else:
                skipped += 1
                results.append(
                    {
                        "previous_name": old_name,
                        "new_name": old_name,
                        "stock_number": stock_no,
                        "part_number": part_no,
                        "action": "skipped_empty_properties",
                    }
                )
                continue

            candidate = base_name
            suffix = 2
            while candidate.lower() in used_names:
                candidate = f"{base_name} ({suffix})"
                suffix += 1
            used_names.add(candidate.lower())

            if old_name != candidate:
                sh.Name = candidate
                updated += 1
                action = "renamed"
            else:
                action = "unchanged"

            results.append(
                {
                    "previous_name": old_name,
                    "new_name": str(getattr(sh, "Name", candidate) or candidate),
                    "stock_number": stock_no,
                    "part_number": part_no,
                    "action": action,
                }
            )

    # Sheet rename is a sheet-level structural property mutation; run outside API transactions
    # for Autodesk Inventor 2021 (Major 25) COM stability.
    _apply()

    return {
        "ok": True,
        "updated_count": updated,
        "skipped_count": skipped,
        "sheets": results,
    }


# ---------------------------------------------------------------------------
# 2. Drawing Creation from TTCN-Arial - Inventor 2021.idw
# ---------------------------------------------------------------------------


def _match_preset_sheet(drawing_doc: Any, preset_key: str) -> tuple[Any, bool]:
    """Locate the built-in sheet in ``TTCN-Arial - Inventor 2021.idw`` matching ``preset_key``."""
    preset = SHEET_PRESETS[preset_key]
    sheets = getattr(drawing_doc, "Sheets", None)
    if sheets is None or int(getattr(sheets, "Count", 0)) == 0:
        raise RuntimeError("DrawingDocument contains no sheets.")

    all_sheets = [sh for _idx, sh in iter_com_collection(sheets)]

    # 1. Exact built-in sheet name match (e.g. "BVCT-A4:5", "Ban ve lap-A3:3")
    builtin_l = preset["builtin_sheet_name"].lower()
    for sh in all_sheets:
        if str(getattr(sh, "Name", "") or "").strip().lower() == builtin_l:
            return sh, True

    # 2. Sheet name prefix match (e.g. "BVCT", "Ban ve lap")
    for prefix in preset["sheet_name_prefixes"]:
        pref_l = prefix.lower()
        for sh in all_sheets:
            if str(getattr(sh, "Name", "") or "").strip().lower().startswith(pref_l):
                return sh, True

    # 3. TitleBlock definition name match (e.g. "KTM", "KTM BL", "KTM BK")
    tb_target = preset["primary_title_block"].lower()
    for sh in all_sheets:
        tb = getattr(sh, "TitleBlock", None)
        tb_def = getattr(tb, "Definition", None) if tb is not None else None
        tb_name = str(
            getattr(tb_def, "Name", None) or getattr(tb, "Name", None) or ""
        ).strip().lower()
        if tb_name == tb_target:
            return sh, True

    # 4. Fallback to ActiveSheet (e.g. stock ISO.idw single sheet)
    active = getattr(drawing_doc, "ActiveSheet", None) or all_sheets[0]
    return active, False


def _ensure_border_and_title_block(
    drawing_doc: Any,
    sheet: Any,
    preset_key: str,
    warnings: list[str],
) -> tuple[str | None, str | None]:
    """Ensure ``KV`` border and target ``KTM``/``KTM BL``/``KTM BK`` title block stay intact."""
    preset = SHEET_PRESETS[preset_key]
    want_border = preset["border"]
    want_tb = preset["primary_title_block"]

    border = getattr(sheet, "Border", None)
    if border is None:
        border_defs = getattr(drawing_doc, "BorderDefinitions", None)
        if border_defs is not None:
            for _idx, bdef in iter_com_collection(border_defs):
                if str(getattr(bdef, "Name", "") or "").strip().lower() == want_border.lower():
                    add_border = getattr(sheet, "AddBorder", None)
                    if callable(add_border):
                        border = add_border(bdef)
                    break

    tb = getattr(sheet, "TitleBlock", None)
    if tb is None:
        tb_defs = getattr(drawing_doc, "TitleBlockDefinitions", None)
        if tb_defs is not None:
            for _idx, tdef in iter_com_collection(tb_defs):
                if str(getattr(tdef, "Name", "") or "").strip().lower() == want_tb.lower():
                    add_tb = getattr(sheet, "AddTitleBlock", None)
                    if callable(add_tb):
                        tb = add_tb(tdef, int(TitleBlockLocationEnum.kBottomRightPosition))
                    break

    border_name = str(
        getattr(getattr(border, "Definition", None), "Name", None)
        or getattr(border, "Name", None)
        or ""
    ).strip() or None
    tb_name = str(
        getattr(getattr(tb, "Definition", None), "Name", None)
        or getattr(tb, "Name", None)
        or ""
    ).strip() or None

    if border_name and border_name.lower() != want_border.lower():
        warnings.append(
            f"Active border is '{border_name}' instead of company border '{want_border}'."
        )
    if tb_name and tb_name.lower() != want_tb.lower():
        warnings.append(
            f"Active title block is '{tb_name}' instead of expected '{want_tb}' for preset '{preset_key}'."
        )

    return border_name, tb_name


def _verify_tcvn_standard_and_projection(
    drawing_doc: Any,
    warnings: list[str],
) -> dict[str, Any]:
    """Verify ``ActiveStandardStyle == 'TCVN'``, ``FirstAngleProjection == True``, and comma decimal."""
    styles_mgr = getattr(drawing_doc, "StylesManager", None)
    if styles_mgr is None:
        warnings.append("DrawingStylesManager unavailable; could not verify TCVN standard or FirstAngleProjection.")
        return {
            "verified": False,
            "active_standard": None,
            "first_angle_projection": None,
            "decimal_marker": None,
        }

    active_std = getattr(styles_mgr, "ActiveStandardStyle", None)
    std_name = str(getattr(active_std, "Name", "") or "").strip()

    # Activate "TCVN" standard if available in StandardStyles and not currently active
    if std_name.upper() != ACTIVE_STANDARD_NAME:
        std_styles = getattr(styles_mgr, "StandardStyles", None)
        if std_styles is not None:
            for _idx, candidate in iter_com_collection(std_styles):
                if str(getattr(candidate, "Name", "") or "").strip().upper() == ACTIVE_STANDARD_NAME:
                    styles_mgr.ActiveStandardStyle = candidate
                    active_std = candidate
                    std_name = str(getattr(active_std, "Name", ACTIVE_STANDARD_NAME))
                    break

    if std_name.upper() != ACTIVE_STANDARD_NAME:
        warnings.append(
            f"Active drafting standard is '{std_name or 'unknown'}' (expected '{ACTIVE_STANDARD_NAME}')."
        )

    first_angle = getattr(active_std, "FirstAngleProjection", None) if active_std is not None else None
    corrected_projection = False
    if first_angle is not None and not bool(first_angle):
        try:
            active_std.FirstAngleProjection = True
            first_angle = bool(getattr(active_std, "FirstAngleProjection", True))
            corrected_projection = True
            warnings.append(
                "Template had FirstAngleProjection=False; automatically switched to FirstAngleProjection=True per STV C03."
            )
        except Exception as exc:
            warnings.append(f"Failed to enforce FirstAngleProjection=True: {exc}")

    decimal_marker = getattr(active_std, "DecimalMarkerType", None) if active_std is not None else None
    if decimal_marker is not None and int(decimal_marker) != int(DecimalMarkerTypeEnum.kCommaDecimalMarker):
        try:
            active_std.DecimalMarkerType = int(DecimalMarkerTypeEnum.kCommaDecimalMarker)
            decimal_marker = int(getattr(active_std, "DecimalMarkerType", DecimalMarkerTypeEnum.kCommaDecimalMarker))
        except Exception:
            pass

    return {
        "verified": (std_name.upper() == ACTIVE_STANDARD_NAME) and (first_angle is True),
        "active_standard": std_name or None,
        "first_angle_projection": bool(first_angle) if first_angle is not None else None,
        "projection_corrected": corrected_projection,
        "decimal_marker": (
            "comma"
            if decimal_marker is not None
            and int(decimal_marker) == int(DecimalMarkerTypeEnum.kCommaDecimalMarker)
            else ("period" if decimal_marker is not None else None)
        ),
    }


def create_drawing_from_template(
    app: Any,
    model_doc_or_path: Any = None,
    *,
    template_path: str | Path | None = None,
    sheet_preset: str = "BVCT",
    sheet_size: str | None = None,
    orientation: str | None = None,
    prune_unused_sheets: bool = True,
    auto_name_sheet: bool = True,
    create_visible: bool = True,
) -> tuple[Any, dict[str, Any]]:
    """Create a TCVN 2D ``DrawingDocument`` from ``TTCN-Arial - Inventor 2021.idw``.

    - Selects the target preset sheet (``BVCT`` for parts, ``Ban ve lap`` for assemblies,
      ``Bang ke``, ``Danh ke``, ``Ban ve so do nguyen ly``).
    - Optionally prunes all unused template sheets (``prune_unused_sheets=True``).
    - Resizes sheet size/orientation via ``Sheet.Size`` & ``Sheet.Orientation`` (or ``ChangeSize``)
      while preserving ``KV`` border and ``KTM``/``KTM BL``/``KTM BK`` title block.
    - Verifies ``ActiveStandardStyle == 'TCVN'`` and ``FirstAngleProjection == True``.
    - Runs ``sync_sheet_names`` immediately when views exist (or marks pending until views are placed).
    """
    model_doc: Any = None
    opened_model = False
    if model_doc_or_path is not None:
        model_doc, opened_model = _resolve_model_document(app, model_doc_or_path)

    inferred_doc_type = "part"
    if model_doc is not None:
        m_type = getattr(model_doc, "DocumentType", int(DocumentTypeEnum.kPartDocumentObject))
        if int(m_type) == int(DocumentTypeEnum.kAssemblyDocumentObject):
            inferred_doc_type = "assembly"

    canonical_preset = normalize_sheet_preset(sheet_preset, document_type=inferred_doc_type)
    tpl_info = resolve_drawing_template(app, template_path=template_path)
    warnings: list[str] = list(tpl_info["warnings"])

    # Avoid setting app.SilentOperation = True while opening TTCN-Arial - Inventor 2021.idw
    # or mutating sheet structure; Inventor 2021 (Major 25) can crash RPC when SilentOperation
    # or user API transactions wrap drawing template/sheet structural mutations.
    drawing_doc = app.Documents.Add(
        int(DocumentTypeEnum.kDrawingDocumentObject),
        tpl_info["template_path"],
        bool(create_visible),
    )

    activated_new_document = False
    if create_visible:
        doc_activate_fn = getattr(drawing_doc, "Activate", None)
        if callable(doc_activate_fn):
            try:
                doc_activate_fn()
                activated_new_document = True
            except Exception as exc:
                warnings.append(f"Failed to activate newly created drawing document: {exc}")

    target_sheet, preset_matched = _match_preset_sheet(drawing_doc, canonical_preset)
    if not preset_matched:
        warnings.append(
            f"Built-in sheet for preset '{canonical_preset}' was not found in '{tpl_info['template_name']}'; "
            f"using sheet '{getattr(target_sheet, 'Name', '')}'."
        )

    activate_fn = getattr(target_sheet, "Activate", None)
    if callable(activate_fn):
        activate_fn()

    target_sheet_name_l = str(getattr(target_sheet, "Name", "") or "").strip().lower()
    pruned_sheets: list[str] = []

    def _configure_sheet() -> None:
        if prune_unused_sheets:
            sheets_col = getattr(drawing_doc, "Sheets", None)
            if sheets_col is not None and int(getattr(sheets_col, "Count", 0)) > 1:
                sheet_count = int(getattr(sheets_col, "Count", 0))
                # Always iterate deletions in reverse 1-based index order to avoid
                # COM collection index-shift corruption.
                for idx in range(sheet_count, 0, -1):
                    other = get_com_item(sheets_col, idx)
                    other_name = str(getattr(other, "Name", "") or "")
                    if other is target_sheet or (
                        target_sheet_name_l and other_name.strip().lower() == target_sheet_name_l
                    ):
                        continue
                    other.Delete(False)
                    pruned_sheets.append(other_name)

        if sheet_size is not None or orientation is not None:
            zones = compute_sheet_zones(
                paper_size=sheet_size or SHEET_PRESETS[canonical_preset]["default_paper_size"],
                orientation=orientation,
                sheet_preset=canonical_preset,
            )
            size_enum = int(zones["sheet_size_enum"])
            orient_enum = int(zones["orientation_enum"])

            raw_cur_size = getattr(target_sheet, "Size", None)
            cur_size_int = int(raw_cur_size) if raw_cur_size is not None else None
            if cur_size_int != size_enum:
                change_size_fn = getattr(target_sheet, "ChangeSize", None)
                if callable(change_size_fn):
                    change_size_fn(size_enum)
                else:
                    target_sheet.Size = size_enum

            raw_cur_orient = getattr(target_sheet, "Orientation", None)
            cur_orient_int = int(raw_cur_orient) if raw_cur_orient is not None else None
            if cur_orient_int != orient_enum:
                target_sheet.Orientation = orient_enum

    # Execute sheet structural mutations (Delete, Size/ChangeSize, Orientation) outside
    # inventor_transaction() to prevent Inventor 2021 (Major 25) RPC server crashes.
    _configure_sheet()

    border_name, tb_name = _ensure_border_and_title_block(
        drawing_doc, target_sheet, canonical_preset, warnings
    )
    standard_check = _verify_tcvn_standard_and_projection(drawing_doc, warnings)

    sheet_naming: dict[str, Any] | None = None
    auto_name_pending = False
    if auto_name_sheet:
        views_col = getattr(target_sheet, "DrawingViews", None)
        if views_col is not None and int(getattr(views_col, "Count", 0)) > 0:
            sheet_naming = sync_sheet_names(app, drawing_doc, sheet=target_sheet)
        else:
            auto_name_pending = True

    iproperty_check = (
        check_model_title_block_iproperties(model_doc) if model_doc is not None else None
    )
    if iproperty_check:
        warnings.extend(iproperty_check.get("warnings", []))

    raw_size = getattr(target_sheet, "Size", None)
    raw_orient = getattr(target_sheet, "Orientation", None)
    raw_w_cm = getattr(target_sheet, "Width", None)
    raw_h_cm = getattr(target_sheet, "Height", None)

    if create_visible:
        doc_activate_fn = getattr(drawing_doc, "Activate", None)
        if callable(doc_activate_fn):
            try:
                doc_activate_fn()
                activated_new_document = True
            except Exception:
                pass
        active_after = getattr(app, "ActiveDocument", None)
        if active_after is not None and active_after is not drawing_doc:
            active_name = str(getattr(active_after, "FullFileName", "") or getattr(active_after, "DisplayName", ""))
            new_name = str(getattr(drawing_doc, "FullFileName", "") or getattr(drawing_doc, "DisplayName", ""))
            if active_name != new_name:
                warnings.append(
                    f"Newly created drawing '{new_name}' did not become ActiveDocument (still '{active_name}')."
                )

    result = {
        "ok": True,
        "status": "pass" if not warnings else "warn",
        "template": tpl_info,
        "activated_new_document": activated_new_document,
        "sheet_preset": canonical_preset,
        "preset_matched": preset_matched,
        "active_sheet_name": str(getattr(target_sheet, "Name", "") or ""),
        "sheet_size": sheet_size_name(int(raw_size)) if raw_size is not None else (sheet_size or SHEET_PRESETS[canonical_preset]["default_paper_size"]),
        "orientation": page_orientation_name(int(raw_orient)) if raw_orient is not None else (orientation or SHEET_PRESETS[canonical_preset]["default_orientation"]),
        "sheet_width_mm": round(cm_to_mm(float(raw_w_cm)), 4) if raw_w_cm is not None else None,
        "sheet_height_mm": round(cm_to_mm(float(raw_h_cm)), 4) if raw_h_cm is not None else None,
        "border_name": border_name,
        "title_block_name": tb_name,
        "pruned_sheets": pruned_sheets,
        "remaining_sheet_count": int(getattr(getattr(drawing_doc, "Sheets", None), "Count", 1)),
        "standard_check": standard_check,
        "auto_name_sheet": bool(auto_name_sheet),
        "auto_name_pending": auto_name_pending,
        "sheet_naming": sheet_naming,
        "iproperty_check": iproperty_check,
        "model_opened_temporarily": opened_model,
        "warnings": warnings,
    }
    return drawing_doc, result


# ---------------------------------------------------------------------------
# 3. View Creation Helpers (Base, Projected, Section, Detail, Auto-Layout)
# ---------------------------------------------------------------------------


def add_base_view(
    app: Any,
    sheet: Any,
    model_doc: Any,
    position_mm: Sequence[float],
    scale: float | str = 1.0,
    *,
    orientation: str = "front",
    model_up_axis: str = "Y",
    view_style: str | int = "hidden_line_removed",
    show_label: bool = False,
    label: str | None = None,
    show_tangent_edges: bool = False,
    display_thread_features: bool = True,
    drawing_doc: Any = None,
) -> tuple[Any, dict[str, Any]]:
    """Create a ``BaseView`` via ``DrawingViews.AddBaseView`` converting ``mm`` -> ``cm``."""
    scale_val = parse_scale(scale)
    orient_info = resolve_base_view_orientation(orientation, model_up_axis=model_up_axis)
    style_enum = resolve_view_style_enum(view_style, default="hidden_line_removed")
    x_mm, y_mm = float(position_mm[0]), float(position_mm[1])
    pos_cm = _create_point2d_from_mm(app, x_mm, y_mm)  # mm -> Inventor internal cm (mm / 10.0)

    doc_owner = drawing_doc or getattr(sheet, "Parent", None)

    def _create() -> Any:
        # Verified TypeLib signature:
        # AddBaseView(Model, Position, Scale, ViewOrientation, ViewStyle)
        view = sheet.DrawingViews.AddBaseView(
            model_doc,
            pos_cm,
            scale_val,
            orient_info["orientation_enum"],
            style_enum,
        )
        if hasattr(view, "ShowLabel"):
            view.ShowLabel = bool(show_label)
        if label and getattr(view, "Label", None) is not None:
            view.Label.FormattedText = xml_escape(str(label))
        if hasattr(view, "ShowTangentEdges"):
            try:
                view.ShowTangentEdges = bool(show_tangent_edges)
            except Exception:
                pass
        if hasattr(view, "DisplayThreadFeatures"):
            try:
                view.DisplayThreadFeatures = bool(display_thread_features)
            except Exception:
                pass
        return view

    view = _run_in_transaction(app, doc_owner, f"Add Base View ({orientation})", _create)
    meta = _read_view_metadata(view)
    meta.update(
        {
            "ok": True,
            "kind": "base",
            "requested_position_mm": [round(x_mm, 4), round(y_mm, 4)],
            "requested_position_cm": [round(mm_to_cm(x_mm), 6), round(mm_to_cm(y_mm), 6)],
            "orientation": orient_info,
        }
    )
    return view, meta


def add_projected_view(
    app: Any,
    sheet: Any,
    parent_view: Any,
    position_mm: Sequence[float],
    *,
    view_style: str | int = "from_base",
    scale: float | str | None = None,
    show_label: bool = False,
    label: str | None = None,
    drawing_doc: Any = None,
) -> tuple[Any, dict[str, Any]]:
    """Create a ``ProjectedView`` via ``DrawingViews.AddProjectedView`` converting ``mm`` -> ``cm``."""
    style_enum = resolve_view_style_enum(view_style, default="from_base")
    x_mm, y_mm = float(position_mm[0]), float(position_mm[1])
    pos_cm = _create_point2d_from_mm(app, x_mm, y_mm)  # mm -> Inventor internal cm (mm / 10.0)
    scale_val = parse_scale(scale) if scale is not None else None
    doc_owner = drawing_doc or getattr(sheet, "Parent", None)

    def _create() -> Any:
        # Verified TypeLib signature: AddProjectedView(ParentView, Position, ViewStyle[, Scale])
        if scale_val is not None:
            view = sheet.DrawingViews.AddProjectedView(parent_view, pos_cm, style_enum, scale_val)
        else:
            view = sheet.DrawingViews.AddProjectedView(parent_view, pos_cm, style_enum)
        if hasattr(view, "ShowLabel"):
            view.ShowLabel = bool(show_label)
        if label and getattr(view, "Label", None) is not None:
            view.Label.FormattedText = xml_escape(str(label))
        return view

    view = _run_in_transaction(app, doc_owner, "Add Projected View", _create)
    meta = _read_view_metadata(view)
    parent_center = _read_view_metadata(parent_view).get("center_mm")
    placement = "unknown"
    if parent_center is not None:
        dx = x_mm - parent_center[0]
        dy = y_mm - parent_center[1]
        if abs(dx) > 1.0 and abs(dy) > 1.0:
            placement = "diagonal_isometric"
        elif abs(dy) >= abs(dx):
            placement = "below_top_first_angle" if dy < 0 else "above_bottom_first_angle"
        else:
            placement = "right_left_first_angle" if dx > 0 else "left_right_first_angle"

    meta.update(
        {
            "ok": True,
            "kind": "projected",
            "parent_view": str(getattr(parent_view, "Name", "") or ""),
            "requested_position_mm": [round(x_mm, 4), round(y_mm, 4)],
            "requested_position_cm": [round(mm_to_cm(x_mm), 6), round(mm_to_cm(y_mm), 6)],
            "first_angle_placement": placement,
        }
    )
    return view, meta


def add_section_view(
    app: Any,
    sheet: Any,
    parent_view: Any,
    cut_start_mm: Sequence[float],
    cut_end_mm: Sequence[float],
    position_mm: Sequence[float],
    *,
    label: str = "A",
    scale: float | str | None = None,
    view_style: str | int = "from_base",
    show_label: bool = True,
    full_depth: bool = True,
    section_depth_mm: float | None = None,
    reverse_direction: bool = False,
    aligned: bool = True,
    drawing_doc: Any = None,
) -> tuple[Any, dict[str, Any]]:
    """Create a ``SectionDrawingView`` via ``DrawingViews.AddSectionView`` (all ``mm`` -> ``cm``)."""
    sx1, sy1 = float(cut_start_mm[0]), float(cut_start_mm[1])
    sx2, sy2 = float(cut_end_mm[0]), float(cut_end_mm[1])
    if math.hypot(sx2 - sx1, sy2 - sy1) <= 1e-6:
        raise ValueError("Section cutting line start and end points must not be identical.")

    px_mm, py_mm = float(position_mm[0]), float(position_mm[1])
    pos_cm = _create_point2d_from_mm(app, px_mm, py_mm)  # mm -> Inventor internal cm (mm / 10.0)
    style_enum = resolve_view_style_enum(view_style, default="from_base")
    scale_val = (
        parse_scale(scale)
        if scale is not None
        else float(getattr(parent_view, "Scale", 1.0) or 1.0)
    )
    depth_cm = (
        mm_to_cm(float(section_depth_mm))  # mm -> Inventor internal cm (mm / 10.0)
        if (not full_depth and section_depth_mm is not None)
        else None
    )
    doc_owner = drawing_doc or getattr(sheet, "Parent", None)

    def _create() -> Any:
        # Create section cutting-line DrawingSketch on parent_view
        sketch = parent_view.Sketches.Add()
        sketch.Edit()
        try:
            sheet_p1_cm = _create_point2d_from_mm(app, sx1, sy1)  # mm -> cm
            sheet_p2_cm = _create_point2d_from_mm(app, sx2, sy2)  # mm -> cm
            to_sketch = getattr(sketch, "SheetToSketchSpace", None)
            if callable(to_sketch):
                p1 = to_sketch(sheet_p1_cm)
                p2 = to_sketch(sheet_p2_cm)
            else:
                p1, p2 = sheet_p1_cm, sheet_p2_cm
            sketch.SketchLines.AddByTwoPoints(p1, p2)
        finally:
            sketch.ExitEdit()

        # Verified TypeLib signature:
        # AddSectionView(ParentView, SectionLineSketch, Position, ViewStyle,
        #                Scale, ShowLabel, Name, Reserved, FullDepth, SectionDepth)
        if depth_cm is not None:
            sec_view = sheet.DrawingViews.AddSectionView(
                parent_view,
                sketch,
                pos_cm,
                style_enum,
                scale_val,
                bool(show_label),
                str(label),
                False,
                False,
                depth_cm,
            )
        else:
            sec_view = sheet.DrawingViews.AddSectionView(
                parent_view,
                sketch,
                pos_cm,
                style_enum,
                scale_val,
                bool(show_label),
                str(label),
                False,
                bool(full_depth),
            )

        if reverse_direction and callable(getattr(sec_view, "ReverseDirection", None)):
            sec_view.ReverseDirection()
        if not aligned and hasattr(sec_view, "Aligned"):
            sec_view.Aligned = False
        return sec_view

    sec_view = _run_in_transaction(app, doc_owner, f"Add Section View ({label})", _create)
    meta = _read_view_metadata(sec_view)
    meta.update(
        {
            "ok": True,
            "kind": "section",
            "label": str(label),
            "parent_view": str(getattr(parent_view, "Name", "") or ""),
            "cut_start_mm": [round(sx1, 4), round(sy1, 4)],
            "cut_end_mm": [round(sx2, 4), round(sy2, 4)],
            "requested_position_mm": [round(px_mm, 4), round(py_mm, 4)],
            "requested_position_cm": [round(mm_to_cm(px_mm), 6), round(mm_to_cm(py_mm), 6)],
            "full_depth": bool(full_depth),
            "section_depth_mm": float(section_depth_mm) if section_depth_mm is not None else None,
            "aligned": bool(aligned),
            "reverse_direction": bool(reverse_direction),
        }
    )
    return sec_view, meta


def add_detail_view(
    app: Any,
    sheet: Any,
    parent_view: Any,
    fence_center_mm: Sequence[float],
    fence_radius_mm: float | None,
    position_mm: Sequence[float],
    *,
    label: str = "B",
    scale: float | str = 2.0,
    view_style: str | int = "from_base",
    circular_fence: bool = True,
    fence_corner_two_mm: Sequence[float] | None = None,
    show_label: bool = True,
    display_full_boundary: bool = True,
    display_connection_line: bool = True,
    drawing_doc: Any = None,
) -> tuple[Any, dict[str, Any]]:
    """Create a ``DetailDrawingView`` via ``DrawingViews.AddDetailView`` (all ``mm`` -> ``cm``)."""
    fcx_mm, fcy_mm = float(fence_center_mm[0]), float(fence_center_mm[1])
    px_mm, py_mm = float(position_mm[0]), float(position_mm[1])
    scale_val = parse_scale(scale)
    style_enum = resolve_view_style_enum(view_style, default="from_base")

    pos_cm = _create_point2d_from_mm(app, px_mm, py_mm)  # mm -> Inventor internal cm (mm / 10.0)
    fence_pt1_cm = _create_point2d_from_mm(app, fcx_mm, fcy_mm)  # mm -> cm

    if circular_fence:
        if fence_radius_mm is None or float(fence_radius_mm) <= 0:
            raise ValueError("Circular detail view requires positive fence_radius_mm.")
        # Pass radius in cm (mm -> cm)
        fence_arg2: Any = mm_to_cm(float(fence_radius_mm))  # mm -> Inventor internal cm (mm / 10.0)
    else:
        if fence_corner_two_mm is None or len(fence_corner_two_mm) < 2:
            raise ValueError("Rectangular detail view requires fence_corner_two_mm [x_mm, y_mm].")
        fence_arg2 = _create_point2d_from_mm(
            app, float(fence_corner_two_mm[0]), float(fence_corner_two_mm[1])
        )  # mm -> cm

    doc_owner = drawing_doc or getattr(sheet, "Parent", None)

    def _create() -> Any:
        # Verified TypeLib signature:
        # AddDetailView(ParentView, Position, ViewStyle, CircularFence,
        #               FenceCenterOrCornerOne, FenceRadiusOrCornerTwo,
        #               AttachPoint, Scale, ShowLabel, Name, Reserved)
        det_view = sheet.DrawingViews.AddDetailView(
            parent_view,
            pos_cm,
            style_enum,
            bool(circular_fence),
            fence_pt1_cm,
            fence_arg2,
            None,
            scale_val,
            bool(show_label),
            str(label),
            False,
        )
        if hasattr(det_view, "DisplayFullBoundary"):
            try:
                det_view.DisplayFullBoundary = bool(display_full_boundary)
            except Exception:
                pass
        if hasattr(det_view, "DisplayConnectionLine"):
            try:
                det_view.DisplayConnectionLine = bool(display_connection_line)
            except Exception:
                pass
        return det_view

    det_view = _run_in_transaction(app, doc_owner, f"Add Detail View ({label})", _create)
    meta = _read_view_metadata(det_view)
    meta.update(
        {
            "ok": True,
            "kind": "detail",
            "label": str(label),
            "parent_view": str(getattr(parent_view, "Name", "") or ""),
            "circular_fence": bool(circular_fence),
            "fence_center_mm": [round(fcx_mm, 4), round(fcy_mm, 4)],
            "fence_radius_mm": float(fence_radius_mm) if fence_radius_mm is not None else None,
            "fence_radius_cm": round(mm_to_cm(float(fence_radius_mm)), 6) if fence_radius_mm is not None else None,
            "requested_position_mm": [round(px_mm, 4), round(py_mm, 4)],
            "requested_position_cm": [round(mm_to_cm(px_mm), 6), round(mm_to_cm(py_mm), 6)],
        }
    )
    return det_view, meta


def _extract_point3d_cm(pt: Any) -> list[float] | None:
    """Safely read an Inventor 3D Point (internal ``cm``) as ``[x_cm, y_cm, z_cm]``."""
    if pt is None:
        return None
    try:
        if isinstance(pt, (list, tuple)) and len(pt) >= 3:
            vals = [float(pt[0]), float(pt[1]), float(pt[2])]
        else:
            vals = [float(pt.X), float(pt.Y), float(pt.Z)]
    except Exception:
        return None
    if not all(math.isfinite(v) for v in vals):
        return None
    return vals


def _range_box_extents_cm(box: Any) -> tuple[list[float], list[float]] | None:
    """Safely extract ``(min_cm, max_cm)`` from an Inventor COM ``Box``."""
    if box is None:
        return None
    try:
        min_pt = getattr(box, "MinPoint", None)
        max_pt = getattr(box, "MaxPoint", None)
    except Exception:
        return None
    lo = _extract_point3d_cm(min_pt)
    hi = _extract_point3d_cm(max_pt)
    if lo is None or hi is None:
        return None
    # Reject empty/uninitialized Inventor sentinel RangeBoxes (e.g. Min > Max or +/-1e30)
    if any(lo[i] > hi[i] for i in range(3)):
        return None
    if any(abs(v) > 1e12 for v in (*lo, *hi)):
        return None
    return lo, hi


def _extents_cm_to_positive_size_mm(
    extents_cm: tuple[list[float], list[float]] | None,
) -> list[float] | None:
    """Convert ``(min_cm, max_cm)`` to strictly positive ``[dx_mm, dy_mm, dz_mm]`` (``* 10.0``)."""
    if extents_cm is None:
        return None
    lo, hi = extents_cm
    dims_mm: list[float] = []
    for i in range(3):
        dim_mm = cm_to_mm(float(hi[i]) - float(lo[i]))  # Inventor cm -> mm (* 10.0)
        if not math.isfinite(dim_mm) or dim_mm <= 0.0:
            return None
        rounded = round(dim_mm, 6)
        dims_mm.append(float(rounded if rounded > 0.0 else dim_mm))
    return dims_mm


def _positive_dims_mm(values: Sequence[Any] | None) -> list[float] | None:
    if values is None or len(values) < 3:
        return None
    dims: list[float] = []
    for raw in values[:3]:
        if raw is None or isinstance(raw, bool):
            return None
        try:
            val = float(raw)
        except (TypeError, ValueError):
            return None
        if not math.isfinite(val) or val <= 0.0:
            return None
        dims.append(val)
    return dims


def _union_com_collection_range_boxes_cm(
    collection: Any,
    *,
    box_attr: str = "RangeBox",
    prefer_solid: bool = False,
    skip_suppressed: bool = False,
) -> tuple[list[float], list[float]] | None:
    """Union RangeBoxes from a 1-based Inventor COM collection via ``Count`` + ``Item(i)``."""
    if collection is None:
        return None
    try:
        count = int(getattr(collection, "Count", 0) or 0)
    except Exception:
        return None
    if count <= 0:
        return None
    item_fn = getattr(collection, "Item", None)
    if not callable(item_fn):
        return None

    solid_min: list[float] | None = None
    solid_max: list[float] | None = None
    any_min: list[float] | None = None
    any_max: list[float] | None = None

    for idx in range(1, count + 1):
        try:
            entry = item_fn(idx)
        except Exception:
            continue
        if entry is None:
            continue
        if skip_suppressed:
            try:
                if bool(getattr(entry, "Suppressed", False)):
                    continue
            except Exception:
                pass
        try:
            box = getattr(entry, box_attr, None)
        except Exception:
            box = None
        ext = _range_box_extents_cm(box)
        if ext is None:
            continue
        lo, hi = ext
        if any_min is None:
            any_min = list(lo)
            any_max = list(hi)
        else:
            assert any_max is not None
            any_min = [min(any_min[i], lo[i]) for i in range(3)]
            any_max = [max(any_max[i], hi[i]) for i in range(3)]

        if prefer_solid:
            try:
                is_solid = bool(getattr(entry, "IsSolid", True))
            except Exception:
                is_solid = True
            if is_solid:
                if solid_min is None:
                    solid_min = list(lo)
                    solid_max = list(hi)
                else:
                    assert solid_max is not None
                    solid_min = [min(solid_min[i], lo[i]) for i in range(3)]
                    solid_max = [max(solid_max[i], hi[i]) for i in range(3)]

    if prefer_solid and solid_min is not None and solid_max is not None:
        if _extents_cm_to_positive_size_mm((solid_min, solid_max)) is not None:
            return solid_min, solid_max
    if any_min is not None and any_max is not None:
        return any_min, any_max
    return None


def _union_work_planes_extents_cm(work_planes: Any) -> tuple[list[float], list[float]] | None:
    """Last-resort bounding-box fallback using 1-based ``ComponentDefinition.WorkPlanes``."""
    ext = _union_com_collection_range_boxes_cm(work_planes, box_attr="RangeBox")
    if ext is not None and _extents_cm_to_positive_size_mm(ext) is not None:
        return ext
    if work_planes is None:
        return None
    try:
        count = int(getattr(work_planes, "Count", 0) or 0)
    except Exception:
        return None
    item_fn = getattr(work_planes, "Item", None)
    if count <= 0 or not callable(item_fn):
        return None

    u_min: list[float] | None = None
    u_max: list[float] | None = None
    for idx in range(1, count + 1):
        try:
            wp = item_fn(idx)
            plane = getattr(wp, "Plane", None) if wp is not None else None
            root = _extract_point3d_cm(getattr(plane, "RootPoint", None)) if plane is not None else None
        except Exception:
            root = None
        if root is None or any(abs(v) > 1e12 for v in root):
            continue
        if u_min is None:
            u_min = list(root)
            u_max = list(root)
        else:
            assert u_max is not None
            u_min = [min(u_min[i], root[i]) for i in range(3)]
            u_max = [max(u_max[i], root[i]) for i in range(3)]
    if u_min is not None and u_max is not None:
        return u_min, u_max
    return None


def _infer_model_size_mm(model_doc: Any) -> list[float]:
    """Read 3D bounding box ``[dx_mm, dy_mm, dz_mm]`` in mm (Inventor ``cm -> mm`` via ``* 10.0``).

    Resolution order for live Inventor 2021+ COM ``PartDocument`` / ``AssemblyDocument``:
    (a) ``ComponentDefinition.RangeBox`` (if exposed and valid),
    (b) union of 1-based ``ComponentDefinition.SurfaceBodies.Item(i).RangeBox``,
    (c) union of 1-based ``ComponentDefinition.Occurrences.Item(i).RangeBox`` (assemblies),
    (d) fallback to ``PreciseRangeBox``, ``inv_measure.collect_bounding_box``, and ``WorkPlanes``.
    """
    comp_def = getattr(model_doc, "ComponentDefinition", None)

    if comp_def is not None:
        # (a) ComponentDefinition.RangeBox
        try:
            dims = _extents_cm_to_positive_size_mm(
                _range_box_extents_cm(getattr(comp_def, "RangeBox", None))
            )
            if dims is not None:
                return dims
        except Exception:
            pass

        # (b) Union of 1-based ComponentDefinition.SurfaceBodies.Item(i).RangeBox
        try:
            dims = _extents_cm_to_positive_size_mm(
                _union_com_collection_range_boxes_cm(
                    getattr(comp_def, "SurfaceBodies", None),
                    box_attr="RangeBox",
                    prefer_solid=True,
                )
            )
            if dims is not None:
                return dims
        except Exception:
            pass

        # (c) Union of 1-based ComponentDefinition.Occurrences.Item(i).RangeBox (assemblies)
        try:
            dims = _extents_cm_to_positive_size_mm(
                _union_com_collection_range_boxes_cm(
                    getattr(comp_def, "Occurrences", None),
                    box_attr="RangeBox",
                    prefer_solid=False,
                    skip_suppressed=True,
                )
            )
            if dims is not None:
                return dims
        except Exception:
            pass

        # (d.1) Fallback to ComponentDefinition.PreciseRangeBox / SurfaceBodies.PreciseRangeBox
        try:
            dims = _extents_cm_to_positive_size_mm(
                _range_box_extents_cm(getattr(comp_def, "PreciseRangeBox", None))
            )
            if dims is not None:
                return dims
        except Exception:
            pass

        try:
            dims = _extents_cm_to_positive_size_mm(
                _union_com_collection_range_boxes_cm(
                    getattr(comp_def, "SurfaceBodies", None),
                    box_attr="PreciseRangeBox",
                    prefer_solid=True,
                )
            )
            if dims is not None:
                return dims
        except Exception:
            pass

    # Fallback via inv_measure.collect_bounding_box (supporting both live size_mm/size_*_mm
    # and legacy overall_mm/bounding_box_mm shapes)
    try:
        bbox = collect_bounding_box(model_doc, include_bodies=False)
    except Exception:
        bbox = None
    if isinstance(bbox, Mapping):
        dims = _positive_dims_mm(bbox.get("size_mm"))
        if dims is not None:
            return dims
        dims = _positive_dims_mm(
            (bbox.get("size_x_mm"), bbox.get("size_y_mm"), bbox.get("size_z_mm"))
        )
        if dims is not None:
            return dims
        overall = bbox.get("overall_mm") or bbox.get("bounding_box_mm")
        if isinstance(overall, Mapping):
            dims = _positive_dims_mm(
                (
                    overall.get("dx") if overall.get("dx") is not None else overall.get("size_x"),
                    overall.get("dy") if overall.get("dy") is not None else overall.get("size_y"),
                    overall.get("dz") if overall.get("dz") is not None else overall.get("size_z"),
                )
            )
            if dims is not None:
                return dims

    # (d.2) Last-resort fallback to ComponentDefinition.WorkPlanes
    if comp_def is not None:
        try:
            dims = _extents_cm_to_positive_size_mm(
                _union_work_planes_extents_cm(getattr(comp_def, "WorkPlanes", None))
            )
            if dims is not None:
                return dims
        except Exception:
            pass

    raise RuntimeError(
        "Unable to determine model_size_mm from model B-Rep RangeBox; pass model_size_mm explicitly."
    )


def _infer_sheet_paper_and_orientation(sheet: Any, default_preset: str = "BVCT") -> tuple[str, str]:
    raw_size = getattr(sheet, "Size", None)
    raw_orient = getattr(sheet, "Orientation", None)
    preset = SHEET_PRESETS[normalize_sheet_preset(default_preset)]
    paper = (
        sheet_size_name(int(raw_size))
        if raw_size is not None and sheet_size_name(int(raw_size)) in SHEET_SIZE_ENUM_BY_NAME
        else preset["default_paper_size"]
    )
    orient = (
        page_orientation_name(int(raw_orient))
        if raw_orient is not None and page_orientation_name(int(raw_orient)) in ORIENTATION_ENUM_BY_NAME
        else preset["default_orientation"]
    )
    return paper, orient


def _auto_layout_standard_views_internal(
    app: Any,
    sheet: Any,
    model_doc: Any,
    *,
    model_size_mm: Sequence[float] | None = None,
    paper_size: str | None = None,
    orientation: str | None = None,
    sheet_preset: str = "BVCT",
    projection: str = "first_angle",
    model_up_axis: str = "Y",
    base_view_orientation: str = "front",
    side_view: str = "left",
    include_top: bool = True,
    include_side: bool = True,
    include_isometric: bool = False,
    requested_scale: float | str | None = None,
    allow_extended_scales: bool = False,
    view_style: str | int = "hidden_line_removed",
    gap_mm: float = 20.0,
    dimension_margin_mm: float = 15.0,
    include_yckt_zone: bool = True,
    auto_name_sheet: bool = True,
    allow_existing_views: bool = False,
    drawing_doc: Any = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Internal helper returning ``(view_handles_by_role, json_result_dict)``."""
    existing_views_col = getattr(sheet, "DrawingViews", None)
    existing_view_count = int(getattr(existing_views_col, "Count", 0) or 0) if existing_views_col is not None else 0
    if existing_view_count > 0 and not allow_existing_views:
        sheet_label = str(getattr(sheet, "Name", "") or "")
        return {}, {
            "ok": False,
            "status": "blocked",
            "error_code": "SHEET_ALREADY_HAS_VIEWS",
            "existing_view_count": existing_view_count,
            "error": (
                f"Sheet '{sheet_label}' already contains {existing_view_count} drawing view(s). "
                "Refusing to overlay duplicate standard views on top of existing views; "
                "activate a blank sheet/drawing or pass allow_existing_views=True explicitly."
            ),
            "views": [],
        }

    inferred_paper, inferred_orient = _infer_sheet_paper_and_orientation(sheet, sheet_preset)
    effective_paper = paper_size or inferred_paper
    effective_orient = orientation or inferred_orient
    dims_mm = list(model_size_mm) if model_size_mm is not None else _infer_model_size_mm(model_doc)

    layout = plan_standard_view_layout(
        dims_mm,
        paper_size=effective_paper,
        orientation=effective_orient,
        sheet_preset=sheet_preset,
        projection=projection,
        model_up_axis=model_up_axis,
        base_view_orientation=base_view_orientation,
        side_view=side_view,
        include_top=include_top,
        include_side=include_side,
        include_isometric=include_isometric,
        requested_scale=requested_scale,
        allow_extended_scales=allow_extended_scales,
        gap_mm=gap_mm,
        dimension_margin_mm=dimension_margin_mm,
        include_yckt_zone=include_yckt_zone,
    )
    if not layout.get("ok"):
        return {}, {
            "ok": False,
            "status": "blocked",
            "error_code": layout.get("error_code"),
            "error": layout.get("error"),
            "layout": layout,
            "views": [],
        }

    doc_owner = drawing_doc or getattr(sheet, "Parent", None)
    view_handles: dict[str, Any] = {}
    created_records: list[dict[str, Any]] = []

    front_plan = layout["views_by_role"]["front"]
    front_view, front_meta = add_base_view(
        app,
        sheet,
        model_doc,
        front_plan["center_mm"],
        front_plan["scale"],
        orientation=base_view_orientation,
        model_up_axis=model_up_axis,
        view_style=view_style,
        drawing_doc=doc_owner,
    )
    front_meta["role"] = "front"
    view_handles["front"] = front_view
    created_records.append(front_meta)

    for vplan in layout["views"]:
        role = vplan["role"]
        if role == "front":
            continue
        if role == "isometric":
            orig_iso_scale = float(vplan["scale"])
            iso_scale = orig_iso_scale
            if not allow_extended_scales:
                snapped = select_standard_scale(orig_iso_scale, allow_extended=False)
                iso_scale = float(snapped["scale"])
                vplan["scale"] = round(iso_scale, 6)
                vplan["scale_label"] = str(snapped["label"])
                if orig_iso_scale > 0.0 and not math.isclose(iso_scale, orig_iso_scale, rel_tol=1e-6, abs_tol=1e-9):
                    ratio_factor = iso_scale / orig_iso_scale
                    size_mm = vplan.get("size_mm")
                    center_mm = vplan.get("center_mm")
                    if isinstance(size_mm, dict) and isinstance(center_mm, (list, tuple)) and len(center_mm) >= 2:
                        new_w = float(size_mm["width"]) * ratio_factor
                        new_h = float(size_mm["height"]) * ratio_factor
                        cx, cy = float(center_mm[0]), float(center_mm[1])
                        vplan["size_mm"] = {"width": round(new_w, 4), "height": round(new_h, 4)}
                        vplan["box_mm"] = {
                            "left": round(cx - new_w / 2.0, 4),
                            "bottom": round(cy - new_h / 2.0, 4),
                            "right": round(cx + new_w / 2.0, 4),
                            "top": round(cy + new_h / 2.0, 4),
                        }
            iso_view, iso_meta = add_base_view(
                app,
                sheet,
                model_doc,
                vplan["center_mm"],
                iso_scale,
                orientation="iso_top_right",
                model_up_axis=model_up_axis,
                view_style="shaded",
                drawing_doc=doc_owner,
            )
            iso_meta["role"] = "isometric"
            view_handles["isometric"] = iso_view
            created_records.append(iso_meta)
        else:
            proj_view, proj_meta = add_projected_view(
                app,
                sheet,
                front_view,
                vplan["center_mm"],
                view_style="from_base",
                drawing_doc=doc_owner,
            )
            proj_meta["role"] = role
            view_handles[role] = proj_view
            created_records.append(proj_meta)

    sheet_naming: dict[str, Any] | None = None
    if auto_name_sheet and doc_owner is not None:
        sheet_naming = sync_sheet_names(app, doc_owner, sheet=sheet)

    return view_handles, {
        "ok": True,
        "status": "pass",
        "layout": layout,
        "views": created_records,
        "view_count": len(created_records),
        "sheet_naming": sheet_naming,
        "manual_review_required": True,
    }


def auto_layout_standard_views(
    app: Any,
    sheet: Any,
    model_doc: Any,
    *,
    model_size_mm: Sequence[float] | None = None,
    paper_size: str | None = None,
    orientation: str | None = None,
    sheet_preset: str = "BVCT",
    projection: str = "first_angle",
    model_up_axis: str = "Y",
    base_view_orientation: str = "front",
    side_view: str = "left",
    include_top: bool = True,
    include_side: bool = True,
    include_isometric: bool = False,
    requested_scale: float | str | None = None,
    allow_extended_scales: bool = False,
    view_style: str | int = "hidden_line_removed",
    gap_mm: float = 20.0,
    dimension_margin_mm: float = 15.0,
    include_yckt_zone: bool = True,
    auto_name_sheet: bool = True,
    allow_existing_views: bool = False,
    drawing_doc: Any = None,
) -> dict[str, Any]:
    """Create standard First-Angle orthographic views (+ optional Iso) with scale fitting & titleblock avoidance."""
    _handles, result = _auto_layout_standard_views_internal(
        app,
        sheet,
        model_doc,
        model_size_mm=model_size_mm,
        paper_size=paper_size,
        orientation=orientation,
        sheet_preset=sheet_preset,
        projection=projection,
        model_up_axis=model_up_axis,
        base_view_orientation=base_view_orientation,
        side_view=side_view,
        include_top=include_top,
        include_side=include_side,
        include_isometric=include_isometric,
        requested_scale=requested_scale,
        allow_extended_scales=allow_extended_scales,
        view_style=view_style,
        gap_mm=gap_mm,
        dimension_margin_mm=dimension_margin_mm,
        include_yckt_zone=include_yckt_zone,
        auto_name_sheet=auto_name_sheet,
        allow_existing_views=allow_existing_views,
        drawing_doc=drawing_doc,
    )
    return result


# ---------------------------------------------------------------------------
# 4. Annotation Helpers (Centermarks/Centerlines, Dimensions, Hole Notes, YCKT)
# ---------------------------------------------------------------------------


def _is_isometric_view(view: Any) -> bool:
    style = getattr(view, "ViewStyle", None)
    if style is not None and int(style) == int(DrawingViewStyleEnum.kShadedDrawingViewStyle):
        return True
    name = str(getattr(view, "Name", "") or "").lower()
    return "iso" in name


def _is_section_view(view: Any) -> bool:
    vtype = getattr(view, "ViewType", None)
    if vtype is not None:
        try:
            if int(vtype) == int(DrawingViewTypeEnum.kSectionDrawingViewType):
                return True
        except (TypeError, ValueError):
            pass
    return False


def _iter_target_views(
    sheet: Any,
    views: Sequence[Any] | None = None,
    *,
    skip_iso: bool = True,
    skip_section: bool = False,
) -> list[Any]:
    explicit = views is not None
    if explicit:
        raw = list(views or [])
    else:
        col = getattr(sheet, "DrawingViews", None)
        raw = [v for _idx, v in iter_com_collection(col)] if col is not None else []
    filtered: list[Any] = []
    for v in raw:
        if skip_iso and _is_isometric_view(v):
            continue
        if skip_section and not explicit and _is_section_view(v):
            continue
        filtered.append(v)
    return filtered


_CIRCULAR_CURVE_TYPES: frozenset[int] = frozenset(
    {
        int(CurveTypeEnum.kCircleCurve),  # 5124: live Inventor DrawingCurve.CurveType
        int(CurveTypeEnum.kCircularArcCurve),  # 5125: live Inventor DrawingCurve.CurveType
        int(Curve2dTypeEnum.kCircleCurve2d),  # 5252: 2D enum / legacy mock compatibility
        int(Curve2dTypeEnum.kCircularArcCurve2d),  # 5253: 2D enum / legacy mock compatibility
    }
)

_LINEAR_CURVE_TYPES: frozenset[int] = frozenset(
    {
        int(CurveTypeEnum.kLineCurve),  # 5122: live Inventor DrawingCurve.CurveType
        int(CurveTypeEnum.kLineSegmentCurve),  # 5123: live Inventor DrawingCurve.CurveType
        int(Curve2dTypeEnum.kLineCurve2d),  # 5250: 2D enum / legacy mock compatibility
        int(Curve2dTypeEnum.kLineSegmentCurve2d),  # 5251: 2D enum / legacy mock compatibility
    }
)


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


def _iter_view_drawing_curves(view: Any, model_obj: Any = None) -> list[tuple[int, Any]]:
    """Return 1-based ``(idx, DrawingCurve)`` pairs from ``view.DrawingCurves`` (callable or property).

    Handles all three runtime shapes cleanly:
    1. Late-bound Inventor 2021 (Major 25) method ``view.DrawingCurves([ModelObject])``
    2. Live COM ``CDispatch`` ``DrawingCurvesEnumerator`` (both collection AND ``callable() == True``)
    3. Property-style collection or list mocks in unit tests
    """
    try:
        raw_attr = getattr(view, "DrawingCurves", None)
    except Exception:
        return []
    if raw_attr is None:
        return []

    curves_col: Any = None
    if model_obj is None:
        if _is_com_collection(raw_attr) or isinstance(raw_attr, (list, tuple)):
            curves_col = raw_attr
        elif callable(raw_attr):
            try:
                curves_col = raw_attr()
            except Exception:
                return []
    else:
        if callable(raw_attr) and not _is_com_collection(raw_attr):
            try:
                curves_col = raw_attr(model_obj)
            except Exception:
                try:
                    curves_col = raw_attr()
                except Exception:
                    return []
        elif _is_com_collection(raw_attr) or isinstance(raw_attr, (list, tuple)):
            curves_col = raw_attr

    if curves_col is None:
        return []
    if _is_com_collection(curves_col):
        try:
            if int(getattr(curves_col, "Count", 0) or 0) == 0:
                return []
            return list(iter_com_collection(curves_col))
        except Exception:
            return []
    if isinstance(curves_col, (list, tuple)):
        return list(enumerate(curves_col, start=1))
    return []


def _iter_drawing_curves(view: Any, model_obj: Any = None) -> list[Any]:
    return [c for _idx, c in _iter_view_drawing_curves(view, model_obj=model_obj)]


def _is_visible_drawing_curve(curve: Any) -> bool:
    """Return True when *curve* has at least one visible, non-hidden segment (or exposes no Segments)."""
    segments = getattr(curve, "Segments", None)
    if segments is None:
        return True
    try:
        seg_count = int(getattr(segments, "Count", 0) or 0)
    except Exception:
        return True
    if seg_count <= 0:
        return False
    for _sidx, seg in iter_com_collection(segments):
        visible = getattr(seg, "Visible", True)
        hidden = getattr(seg, "HiddenLine", False)
        if visible is not False and not bool(hidden):
            return True
    return False


def _extract_drawing_note_text(note: Any) -> str:
    """Safely extract plain text from a DrawingNote / HoleThreadNote (unwrapping ``DimensionText`` COM objects)."""
    if note is None:
        return ""
    raw_text = getattr(note, "Text", None)
    text_candidate: str = ""
    if isinstance(raw_text, str):
        text_candidate = raw_text
    elif raw_text is not None:
        inner = getattr(raw_text, "Text", None)
        if isinstance(inner, str) and inner.strip():
            text_candidate = inner
        else:
            fmt_inner = getattr(raw_text, "FormattedText", None)
            if isinstance(fmt_inner, str) and fmt_inner.strip():
                text_candidate = fmt_inner
    if not text_candidate or text_candidate.startswith("<COMObject"):
        for fallback_attr in ("FormattedHoleThreadNote", "FormattedText"):
            val = getattr(note, fallback_attr, None)
            if isinstance(val, str) and val.strip() and not val.startswith("<COMObject"):
                text_candidate = val
                break
    if text_candidate.startswith("<COMObject"):
        return ""
    # Strip Inventor XML tags such as <StyleOverride>, <HoleProperty>, <Br/>
    cleaned = re.sub(r"<Br\s*/?>", " ", text_candidate, flags=re.IGNORECASE)
    cleaned = re.sub(r"<[^>]+>", "", cleaned)
    return " ".join(cleaned.split()).strip()


def _resolve_hole_feature_info(curve: Any) -> tuple[str | None, int, float | None]:
    """Return ``(feature_key, hole_count, diameter_mm)`` when *curve* belongs to a native ``HoleFeature``."""
    try:
        model_geom = getattr(curve, "ModelGeometry", None)
        if model_geom is None:
            return None, 1, None
        faces = getattr(model_geom, "Faces", None)
        if faces is None or not _is_com_collection(faces):
            return None, 1, None
        for _fidx, face in iter_com_collection(faces):
            feat = getattr(face, "CreatedByFeature", None)
            if feat is None:
                continue
            raw_type = getattr(feat, "Type", None)
            if raw_type is None or int(raw_type) != int(ObjectTypeEnum.kHoleFeatureObject):
                continue
            hc_pts = getattr(feat, "HoleCenterPoints", None)
            hole_count = int(getattr(hc_pts, "Count", 1) or 1) if hc_pts is not None else 1
            hole_dia_mm: float | None = None
            hd_param = getattr(feat, "HoleDiameter", None)
            if hd_param is not None:
                try:
                    raw_val = getattr(hd_param, "Value", None)
                    if raw_val is not None:
                        hole_dia_mm = round(cm_to_mm(float(raw_val)), 4)
                except Exception:
                    hole_dia_mm = None
            feat_key = str(getattr(feat, "Name", "") or id(feat)) if hole_count > 1 else None
            return feat_key, max(1, hole_count), hole_dia_mm
    except Exception:
        return None, 1, None
    return None, 1, None


def _resolve_multi_hole_feature_key(curve: Any) -> str | None:
    """Return a deduplication key if *curve* belongs to a multi-hole native HoleFeature."""
    feat_key, hole_count, _dia = _resolve_hole_feature_info(curve)
    return feat_key if hole_count > 1 else None


def _apply_hole_quantity_prefix(note: Any, hole_count: int) -> bool:
    """Ensure multi-hole ``HoleThreadNote`` displays its quantity prefix (e.g. ``4x``)."""
    if hole_count <= 1 or note is None:
        return False
    try:
        # HoleNoteQuantityEnum.kNumberOfHolesInFeature = 83969 (TypeLib-verified)
        if hasattr(note, "QuantityDefinition"):
            try:
                note.QuantityDefinition = 83969
            except Exception:
                pass
        plain = _extract_drawing_note_text(note)
        if re.match(rf"^\s*{hole_count}\s*[xX\u00d7]", plain):
            return True
        fmt = getattr(note, "FormattedHoleThreadNote", None)
        if isinstance(fmt, str) and fmt.strip():
            if "<QTYNOTE" not in fmt.upper() and not re.match(rf"^\s*{hole_count}\s*[xX\u00d7]", fmt):
                try:
                    note.FormattedHoleThreadNote = f"{hole_count}x {fmt}"
                    return True
                except Exception:
                    return False
    except Exception:
        return False
    return False


def _deduplicate_retrieved_hole_dimensions(
    sheet: Any,
    hole_diameters_mm: set[float],
    hole_feature_names: set[str],
) -> int:
    """Delete retrieved diameter dimensions duplicated by ``HoleThreadNotes`` on the same sheet."""
    if not hole_diameters_mm and not hole_feature_names:
        return 0
    drawing_dims = getattr(sheet, "DrawingDimensions", None)
    general_dims = getattr(drawing_dims, "GeneralDimensions", None) if drawing_dims is not None else None
    if general_dims is None or not _is_com_collection(general_dims):
        return 0

    to_delete: list[Any] = []
    for _idx, dim in iter_com_collection(general_dims):
        try:
            # Check 1: dimension retrieved directly from a HoleFeature
            retrieved_from = getattr(dim, "RetrievedFrom", None)
            if retrieved_from is not None:
                rf_parent = getattr(retrieved_from, "Parent", None)
                rf_name = str(getattr(rf_parent, "Name", "") or "")
                rf_type = getattr(rf_parent, "Type", None)
                if (
                    rf_name in hole_feature_names
                    or (rf_type is not None and int(rf_type) == int(ObjectTypeEnum.kHoleFeatureObject))
                ):
                    to_delete.append(dim)
                    continue

            # Check 2: diameter dimension text matching Ø<d> / n<d> (AIGDT diameter glyph)
            dim_text = _extract_drawing_note_text(dim)
            m = re.match(r"^\s*(?:[\u00d8\u2300]|n|P)\s*(\d+(?:[.,]\d+)?)\s*$", dim_text)
            if m:
                val_mm = float(m.group(1).replace(",", "."))
                if any(abs(val_mm - hd) <= 0.05 for hd in hole_diameters_mm):
                    to_delete.append(dim)
                    continue
        except Exception:
            continue

    removed = 0
    for dim in to_delete:
        delete_fn = getattr(dim, "Delete", None)
        if callable(delete_fn):
            try:
                delete_fn()
                removed += 1
            except Exception:
                continue
    return removed


def _curve_line_endpoints_cm(curve: Any) -> tuple[tuple[float, float], tuple[float, float]] | None:
    sp = getattr(curve, "StartPoint", None)
    ep = getattr(curve, "EndPoint", None)
    if sp is None or ep is None:
        return None
    try:
        return (float(sp.X), float(sp.Y)), (float(ep.X), float(ep.Y))
    except Exception:
        return None


def _are_parallel_bisector_pair(c1: Any, c2: Any) -> bool:
    """Return True if two linear DrawingCurves are parallel, equal-length, and distinct."""
    e1 = _curve_line_endpoints_cm(c1)
    e2 = _curve_line_endpoints_cm(c2)
    if e1 is None or e2 is None:
        return False
    (x1, y1), (x2, y2) = e1
    (u1, v1), (u2, v2) = e2
    dx1, dy1 = x2 - x1, y2 - y1
    dx2, dy2 = u2 - u1, v2 - v1
    len1 = math.hypot(dx1, dy1)
    len2 = math.hypot(dx2, dy2)
    if len1 < 1e-4 or len2 < 1e-4:
        return False
    # Check roughly matching lengths and parallel direction
    if abs(len1 - len2) / max(len1, len2) > 0.05:
        return False
    cross = abs((dx1 * dy2 - dy1 * dx2) / (len1 * len2))
    if cross > 0.02:
        return False
    # Check perpendicular separation > 0
    mx1, my1 = (x1 + x2) / 2.0, (y1 + y2) / 2.0
    mx2, my2 = (u1 + u2) / 2.0, (v1 + v2) / 2.0
    dist_perp = abs((mx2 - mx1) * (-dy1 / len1) + (my2 - my1) * (dx1 / len1))
    return dist_perp > 0.05  # > 0.5 mm in cm


def add_centermarks_and_centerlines(
    app: Any,
    sheet: Any,
    views: Sequence[Any] | None = None,
    *,
    add_centermarks: bool = True,
    add_centerlines: bool = True,
    extension_lines_visible: bool = True,
    drawing_doc: Any = None,
) -> dict[str, Any]:
    """Add centermarks on circular arcs/holes and bisector centerlines on symmetric linear pairs.

    Uses ``Centermarks.Add(GeometryIntent, ...)`` and ``Centerlines.AddBisector(Intent1, Intent2)``
    to avoid Inventor 2021 ``Centerlines.Add`` sheet-point ``E_FAIL`` issues (STV INTEGRATION §7).
    """
    doc_owner = drawing_doc or getattr(sheet, "Parent", None)
    target_views = _iter_target_views(sheet, views, skip_iso=True)

    centermarks_added = 0
    centerlines_added = 0
    errors: list[str] = []
    per_view: list[dict[str, Any]] = []

    def _apply() -> None:
        nonlocal centermarks_added, centerlines_added
        for view in target_views:
            v_name = str(getattr(view, "Name", "") or "")
            v_marks = 0
            v_lines = 0
            curves = _iter_drawing_curves(view)
            seen_centers: list[tuple[float, float]] = []
            circular_candidates: list[Any] = []
            linear_candidates: list[Any] = []

            for curve in curves:
                try:
                    ctype = int(getattr(curve, "CurveType", int(CurveTypeEnum.kUnknownCurve)))
                except (TypeError, ValueError):
                    ctype = int(CurveTypeEnum.kUnknownCurve)
                if add_centermarks and ctype in _CIRCULAR_CURVE_TYPES:
                    circular_candidates.append(curve)
                elif add_centerlines and ctype in _LINEAR_CURVE_TYPES:
                    linear_candidates.append(curve)

            # Prefer visible circular/arc edges over hidden edges at the same center
            circular_candidates.sort(key=lambda c: 0 if _is_visible_drawing_curve(c) else 1)

            for curve in circular_candidates:
                cpt = getattr(curve, "CenterPoint", None)
                cx, cy = (float(cpt.X), float(cpt.Y)) if cpt is not None else (None, None)
                if cx is not None and cy is not None:
                    if any(math.hypot(cx - ox, cy - oy) < 0.01 for ox, oy in seen_centers):
                        continue
                try:
                    try:
                        intent = sheet.CreateGeometryIntent(curve)
                    except Exception:
                        intent = sheet.CreateGeometryIntent(curve, int(PointIntentEnum.kCenterPointIntent))
                    if extension_lines_visible:
                        sheet.Centermarks.Add(intent)
                    else:
                        try:
                            sheet.Centermarks.Add(intent, False, False)
                        except TypeError:
                            sheet.Centermarks.Add(intent)
                    if cx is not None and cy is not None:
                        seen_centers.append((cx, cy))
                    v_marks += 1
                    centermarks_added += 1
                except Exception as exc:
                    errors.append(f"Centermark on view '{v_name}' failed: {exc}")

            if add_centerlines and len(linear_candidates) >= 2:
                used_indices: set[int] = set()
                for i in range(len(linear_candidates)):
                    if i in used_indices:
                        continue
                    for j in range(i + 1, len(linear_candidates)):
                        if j in used_indices:
                            continue
                        if _are_parallel_bisector_pair(linear_candidates[i], linear_candidates[j]):
                            try:
                                intent1 = sheet.CreateGeometryIntent(linear_candidates[i])
                                intent2 = sheet.CreateGeometryIntent(linear_candidates[j])
                                sheet.Centerlines.AddBisector(intent1, intent2)
                                used_indices.add(i)
                                used_indices.add(j)
                                v_lines += 1
                                centerlines_added += 1
                                break
                            except Exception as exc:
                                errors.append(f"Centerline bisector on view '{v_name}' failed: {exc}")

            per_view.append(
                {
                    "view": v_name,
                    "centermarks_added": v_marks,
                    "centerlines_added": v_lines,
                }
            )

    _run_in_transaction(app, doc_owner, "Add Centermarks and Centerlines", _apply)

    return {
        "ok": len(errors) == 0,
        "centermarks_added": centermarks_added,
        "centerlines_added": centerlines_added,
        "views": per_view,
        "errors": errors,
    }


def _normalize_dimension_signature(dim: Any) -> tuple[str, str, bool]:
    """Return ``(dim_kind_key, normalized_text, is_vertical_linear)`` for duplicate detection."""
    raw_text = _extract_drawing_note_text(dim)
    norm_text = re.sub(r"\s+", " ", raw_text).strip().lower()
    norm_text = norm_text.replace(",", ".")
    norm_text = re.sub(r"^(?:[\u00d8\u2300]|n|p)\s*(\d)", r"dia:\1", norm_text)

    dim_type_attr = getattr(dim, "DimensionType", None)
    obj_type_attr = getattr(dim, "Type", None)
    kind_parts: list[str] = []
    is_vertical = False
    if dim_type_attr is not None:
        try:
            dt_int = int(dim_type_attr)
            kind_parts.append(f"dt:{dt_int}")
            # DimensionTypeEnum.kVerticalDimensionType == 60163
            if dt_int == 60163:
                is_vertical = True
        except (TypeError, ValueError):
            kind_parts.append(f"dt:{dim_type_attr}")
    if obj_type_attr is not None:
        kind_parts.append(f"ot:{obj_type_attr}")
    if not kind_parts:
        kind_parts.append(type(dim).__name__)

    return ("|".join(kind_parts), norm_text, is_vertical)


def _sheet_inner_border_bounds_mm(sheet: Any) -> tuple[float, float, float, float] | None:
    """Return ``(left, bottom, right, top)`` in mm for the KV border (or sheet minus 5 mm)."""
    border = getattr(sheet, "Border", None)
    rb = getattr(border, "RangeBox", None) if border is not None else None
    if rb is not None:
        try:
            return (
                cm_to_mm(float(rb.MinPoint.X)),
                cm_to_mm(float(rb.MinPoint.Y)),
                cm_to_mm(float(rb.MaxPoint.X)),
                cm_to_mm(float(rb.MaxPoint.Y)),
            )
        except Exception:
            pass
    w_cm = getattr(sheet, "Width", None)
    h_cm = getattr(sheet, "Height", None)
    if w_cm is not None and h_cm is not None:
        try:
            return (20.0, 5.0, cm_to_mm(float(w_cm)) - 5.0, cm_to_mm(float(h_cm)) - 5.0)
        except Exception:
            pass
    return None


def _is_dimension_outside_border(dim: Any, border_mm: tuple[float, float, float, float]) -> bool:
    """Return True when a retrieved dimension's text anchor overflows the sheet KV border."""
    b_left, b_bottom, b_right, b_top = border_mm
    text_obj = getattr(dim, "Text", None)
    origin = getattr(text_obj, "Origin", None) if text_obj is not None else None
    if origin is None:
        return False
    try:
        tx_mm = cm_to_mm(float(origin.X))
        ty_mm = cm_to_mm(float(origin.Y))
        return tx_mm < b_left or tx_mm > b_right or ty_mm < b_bottom or ty_mm > b_top
    except Exception:
        return False


def retrieve_model_dimensions(
    app: Any,
    sheet: Any,
    views: Sequence[Any] | None = None,
    *,
    arrange: bool = True,
    deduplicate: bool = True,
    prune_border_overflow: bool = True,
    skip_section_views: bool = False,
    drawing_doc: Any = None,
) -> dict[str, Any]:
    """Retrieve model dimensions onto orthographic views with deduplication, border pruning, and Arrange."""
    doc_owner = drawing_doc or getattr(sheet, "Parent", None)
    target_views = _iter_target_views(sheet, views, skip_iso=True, skip_section=skip_section_views)

    raw_retrieved = 0
    total_retrieved = 0
    deduplicated_count = 0
    border_pruned_count = 0
    arranged = False
    per_view: list[dict[str, Any]] = []
    errors: list[str] = []

    def _arrange_dims(drawing_dims: Any, dims_list: list[Any]) -> bool:
        if not (arrange and dims_list and callable(getattr(drawing_dims, "Arrange", None))):
            return False
        transient = getattr(app, "TransientObjects", None)
        if transient is not None and callable(getattr(transient, "CreateObjectCollection", None)):
            col = transient.CreateObjectCollection()
            for dim_obj in dims_list:
                col.Add(dim_obj)
            drawing_dims.Arrange(col)
            return True
        return False

    def _apply() -> None:
        nonlocal raw_retrieved, total_retrieved, deduplicated_count, border_pruned_count, arranged
        drawing_dims = getattr(sheet, "DrawingDimensions", None)
        if drawing_dims is None:
            raise RuntimeError("Sheet.DrawingDimensions is unavailable.")
        general_dims = getattr(drawing_dims, "GeneralDimensions", None)
        if general_dims is None:
            raise RuntimeError("Sheet.DrawingDimensions.GeneralDimensions is unavailable.")

        surviving_objs: list[Any] = []
        sheet_vertical_values: set[str] = set()

        for view in target_views:
            v_name = str(getattr(view, "Name", "") or "")
            v_raw = 0
            v_kept = 0
            v_dedup = 0
            seen_in_view: set[tuple[str, str]] = set()
            try:
                retrieved = general_dims.Retrieve(view)
                count = int(getattr(retrieved, "Count", 0)) if retrieved is not None else 0
                v_raw = count
                raw_retrieved += count
                if retrieved is not None and count > 0:
                    view_dims = [d for _idx, d in iter_com_collection(retrieved)]
                    for d in view_dims:
                        if deduplicate:
                            kind_key, norm_text, is_vert = _normalize_dimension_signature(d)
                            sig = (kind_key, norm_text)
                            is_dup = bool(norm_text) and (
                                sig in seen_in_view
                                or (is_vert and norm_text in sheet_vertical_values)
                            )
                            if is_dup:
                                del_fn = getattr(d, "Delete", None)
                                if callable(del_fn):
                                    try:
                                        del_fn()
                                        v_dedup += 1
                                        deduplicated_count += 1
                                        continue
                                    except Exception:
                                        pass
                            if norm_text:
                                seen_in_view.add(sig)
                                if is_vert:
                                    sheet_vertical_values.add(norm_text)
                        surviving_objs.append(d)
                        v_kept += 1
                total_retrieved += v_kept
                per_view.append(
                    {
                        "view": v_name,
                        "retrieved_count": v_kept,
                        "raw_retrieved_count": v_raw,
                        "deduplicated_count": v_dedup,
                    }
                )
            except Exception as exc:
                errors.append(f"RetrieveDimensions on view '{v_name}' failed: {exc}")
                per_view.append({"view": v_name, "retrieved_count": 0, "error": str(exc)})

        try:
            arranged = _arrange_dims(drawing_dims, surviving_objs)
        except Exception as exc:
            errors.append(f"DrawingDimensions.Arrange failed: {exc}")

        if prune_border_overflow and surviving_objs:
            border_mm = _sheet_inner_border_bounds_mm(sheet)
            if border_mm is not None:
                in_bounds_objs: list[Any] = []
                for d in surviving_objs:
                    if _is_dimension_outside_border(d, border_mm):
                        del_fn = getattr(d, "Delete", None)
                        if callable(del_fn):
                            try:
                                del_fn()
                                border_pruned_count += 1
                                total_retrieved = max(0, total_retrieved - 1)
                                continue
                            except Exception:
                                pass
                    in_bounds_objs.append(d)
                if border_pruned_count > 0 and in_bounds_objs:
                    try:
                        arranged = _arrange_dims(drawing_dims, in_bounds_objs) or arranged
                    except Exception:
                        pass

    _run_in_transaction(app, doc_owner, "Retrieve Model Dimensions", _apply)

    return {
        "ok": len(errors) == 0,
        "retrieved_count": total_retrieved,
        "raw_retrieved_count": raw_retrieved,
        "deduplicated_count": deduplicated_count,
        "border_pruned_count": border_pruned_count,
        "arranged": arranged,
        "views": per_view,
        "errors": errors,
    }


def _select_staggered_note_position_mm(
    cx_mm: float,
    cy_mm: float,
    ox_mm: float,
    oy_mm: float,
    placed_positions: Sequence[tuple[float, float]],
    *,
    min_dx_mm: float = 36.0,
    min_dy_mm: float = 14.0,
) -> tuple[float, float]:
    """Choose a non-overlapping leader-note anchor position around ``(cx_mm, cy_mm)``."""
    candidates: list[tuple[float, float]] = [
        (cx_mm + ox_mm, cy_mm + oy_mm),
        (cx_mm - ox_mm - 20.0, cy_mm + oy_mm),
        (cx_mm + ox_mm, cy_mm - oy_mm - 6.0),
        (cx_mm - ox_mm - 20.0, cy_mm - oy_mm - 6.0),
    ]
    for step in range(1, 6):
        candidates.append((cx_mm + ox_mm, cy_mm + oy_mm + step * min_dy_mm))
        candidates.append((cx_mm - ox_mm - 20.0, cy_mm + oy_mm + step * min_dy_mm))
        candidates.append((cx_mm + ox_mm, cy_mm - oy_mm - 6.0 - step * min_dy_mm))

    for cand_x, cand_y in candidates:
        if not any(
            abs(cand_x - px) < min_dx_mm and abs(cand_y - py) < min_dy_mm
            for px, py in placed_positions
        ):
            return cand_x, cand_y
    return cx_mm + ox_mm, cy_mm + oy_mm + len(placed_positions) * min_dy_mm


def add_hole_and_thread_notes(
    app: Any,
    sheet: Any,
    views: Sequence[Any] | None = None,
    *,
    offset_mm: Sequence[float] = (12.0, 12.0),
    linear_diameter_type: bool = False,
    include_hole_quantity: bool = True,
    deduplicate_hole_dimensions: bool = True,
    deduplicate_across_sheet: bool = True,
    skip_section_views: bool = True,
    drawing_doc: Any = None,
) -> dict[str, Any]:
    """Add native Inventor ``HoleThreadNotes`` onto hole and thread curves (all ``mm`` -> ``cm``)."""
    doc_owner = drawing_doc or getattr(sheet, "Parent", None)
    target_views = _iter_target_views(sheet, views, skip_iso=True, skip_section=skip_section_views)
    ox_mm, oy_mm = float(offset_mm[0]), float(offset_mm[1])

    notes_added: list[dict[str, Any]] = []
    errors: list[str] = []
    hole_diameters_mm: set[float] = set()
    hole_feature_names: set[str] = set()
    deduplicated_dims_count = 0
    deduplicated_notes_count = 0

    def _apply() -> None:
        nonlocal deduplicated_dims_count, deduplicated_notes_count
        drawing_notes = getattr(sheet, "DrawingNotes", None)
        hole_notes = getattr(drawing_notes, "HoleThreadNotes", None) if drawing_notes is not None else None
        if hole_notes is None:
            raise RuntimeError("Sheet.DrawingNotes.HoleThreadNotes is unavailable.")

        sheet_seen_hole_features: set[str] = set()
        sheet_seen_note_texts: set[str] = set()
        placed_note_positions: list[tuple[float, float]] = []

        for view in target_views:
            v_name = str(getattr(view, "Name", "") or "")
            seen_centers: list[tuple[float, float]] = []
            view_seen_hole_features: set[str] = set()
            candidates: list[tuple[bool, bool, Any]] = []

            for curve in _iter_drawing_curves(view):
                try:
                    ctype = int(getattr(curve, "CurveType", int(CurveTypeEnum.kUnknownCurve)))
                except (TypeError, ValueError):
                    ctype = int(CurveTypeEnum.kUnknownCurve)
                try:
                    etype = int(getattr(curve, "EdgeType", int(DrawingEdgeTypeEnum.kUnknownEdge)))
                except (TypeError, ValueError):
                    etype = int(DrawingEdgeTypeEnum.kUnknownEdge)
                is_thread = etype == int(DrawingEdgeTypeEnum.kThreadEdge)
                is_circle = ctype in _CIRCULAR_CURVE_TYPES
                if not (is_thread or is_circle):
                    continue
                is_vis = _is_visible_drawing_curve(curve)
                if not is_vis:
                    continue
                candidates.append((is_thread, is_vis, curve))

            # Prefer thread edges first so tapped holes resolve cleanly on the first attempt
            candidates.sort(key=lambda item: (0 if item[0] else 1))
            create_intent = getattr(sheet, "CreateGeometryIntent", None)

            for is_thread, _is_vis, curve in candidates:
                cpt = getattr(curve, "CenterPoint", None) or getattr(curve, "MidPoint", None)
                if cpt is None:
                    continue
                cx_mm = cm_to_mm(float(cpt.X))
                cy_mm = cm_to_mm(float(cpt.Y))
                if any(math.hypot(cx_mm - sx, cy_mm - sy) < 0.2 for sx, sy in seen_centers):
                    continue

                feat_key, hole_count, hole_dia_mm = _resolve_hole_feature_info(curve)
                if feat_key is not None and (
                    feat_key in view_seen_hole_features
                    or (deduplicate_across_sheet and feat_key in sheet_seen_hole_features)
                ):
                    continue

                note_x_mm, note_y_mm = _select_staggered_note_position_mm(
                    cx_mm, cy_mm, ox_mm, oy_mm, placed_note_positions
                )
                pos_cm = _create_point2d_from_mm(app, note_x_mm, note_y_mm)  # mm -> cm (mm / 10.0)

                intent = None
                if callable(create_intent):
                    try:
                        intent = create_intent(curve)
                    except Exception:
                        intent = None

                note = None
                last_exc: Exception | None = None
                targets: list[Any] = [t for t in (intent, curve) if t is not None]
                for target_edge in targets:
                    try:
                        if linear_diameter_type:
                            note = hole_notes.Add(pos_cm, target_edge, True)
                        else:
                            try:
                                note = hole_notes.Add(pos_cm, target_edge)
                            except TypeError:
                                note = hole_notes.Add(pos_cm, target_edge, False)
                        break
                    except Exception as exc:
                        last_exc = exc

                if note is not None:
                    # Only mark center/feature seen AFTER HoleThreadNotes.Add succeeds so
                    # concentric non-hole edges (e.g. fillets/bosses) never suppress valid holes.
                    if include_hole_quantity and hole_count > 1:
                        _apply_hole_quantity_prefix(note, hole_count)
                    note_text = _extract_drawing_note_text(note)
                    norm_note_text = re.sub(r"\s+", " ", note_text).strip().lower()
                    if deduplicate_across_sheet and norm_note_text and norm_note_text in sheet_seen_note_texts:
                        del_fn = getattr(note, "Delete", None)
                        if callable(del_fn):
                            try:
                                del_fn()
                                deduplicated_notes_count += 1
                                seen_centers.append((cx_mm, cy_mm))
                                continue
                            except Exception:
                                pass

                    seen_centers.append((cx_mm, cy_mm))
                    placed_note_positions.append((note_x_mm, note_y_mm))
                    if norm_note_text:
                        sheet_seen_note_texts.add(norm_note_text)
                    if feat_key is not None:
                        view_seen_hole_features.add(feat_key)
                        sheet_seen_hole_features.add(feat_key)
                        hole_feature_names.add(feat_key)
                    if hole_dia_mm is not None:
                        hole_diameters_mm.add(hole_dia_mm)
                    else:
                        m_dia = re.search(r"(?:[\u00d8\u2300]|n|P)\s*(\d+(?:[.,]\d+)?)", note_text)
                        if m_dia:
                            try:
                                hole_diameters_mm.add(float(m_dia.group(1).replace(",", ".")))
                            except ValueError:
                                pass
                    notes_added.append(
                        {
                            "view": v_name,
                            "text": note_text,
                            "hole_count": hole_count,
                            "diameter_mm": hole_dia_mm,
                            "position_mm": [round(note_x_mm, 4), round(note_y_mm, 4)],
                            "is_thread_edge": is_thread,
                        }
                    )
                elif last_exc is not None:
                    # Non-hole circular fillets/bosses may be rejected by HoleThreadNotes.Add
                    errors.append(f"Skipped curve on view '{v_name}': {last_exc}")

        if deduplicate_hole_dimensions and notes_added:
            deduplicated_dims_count = _deduplicate_retrieved_hole_dimensions(
                sheet, hole_diameters_mm, hole_feature_names
            )

    _run_in_transaction(app, doc_owner, "Add Hole and Thread Notes", _apply)

    return {
        "ok": True,
        "notes_added_count": len(notes_added),
        "notes": notes_added,
        "deduplicated_notes_count": deduplicated_notes_count,
        "deduplicated_dimensions_count": deduplicated_dims_count,
        "skipped_diagnostics": errors,
    }


def _resolve_text_style(drawing_doc: Any, style_name: str, warnings: list[str]) -> tuple[Any | None, str | None]:
    """Resolve an Inventor ``TextStyle`` by exact name (default ``TCVN 2.5 (YCKT)``)."""
    styles_mgr = getattr(drawing_doc, "StylesManager", None) if drawing_doc is not None else None
    text_styles = getattr(styles_mgr, "TextStyles", None) if styles_mgr is not None else None
    if text_styles is None:
        return None, None

    candidates = [style_name, "TCVN 2.5", "TCVN 3.5"]
    for want in candidates:
        want_l = str(want).strip().lower()
        try:
            ts = text_styles.Item(want)
            if ts is not None:
                actual = str(getattr(ts, "Name", want))
                if actual.lower() != style_name.lower():
                    warnings.append(
                        f"TextStyle '{style_name}' not found; fell back to '{actual}'."
                    )
                return ts, actual
        except Exception:
            pass
        for _idx, ts in iter_com_collection(text_styles):
            actual = str(getattr(ts, "Name", "") or "")
            if actual.strip().lower() == want_l:
                if actual.lower() != style_name.lower():
                    warnings.append(
                        f"TextStyle '{style_name}' not found; fell back to '{actual}'."
                    )
                return ts, actual

    warnings.append(f"TextStyle '{style_name}' not found in DrawingDocument; using active default TextStyle.")
    return None, None


_YCKT_BOILERPLATE_SIGNATURES: tuple[str, ...] = (
    "tcvn 2263-1",
    "tcvn 2263",
    "iso 2768-mk",
    "kích thước theo phôi",
    "kich thuoc theo phoi",
    "yêu cầu kỹ thuật",
    "yeu cau ky thuat",
    "dung sai chung",
    "dung sai các kích thước còn lại",
    "dung sai cac kich thuoc con lai",
)


def _normalize_note_text_for_match(*blobs: Any) -> str:
    parts: list[str] = []
    for blob in blobs:
        if blob is None:
            continue
        raw = str(blob)
        if not raw:
            continue
        stripped = re.sub(r"<[^>]+>", " ", raw)
        normalized = unicodedata.normalize("NFC", stripped)
        parts.append(" ".join(normalized.split()).lower())
    return " ".join(p for p in parts if p)


def _is_yckt_boilerplate_note(note: Any) -> tuple[bool, str]:
    """Return ``(is_match, snippet)`` if ``note`` matches legacy template boilerplate or YCKT text."""
    try:
        plain = str(getattr(note, "Text", "") or "")
    except Exception:
        plain = ""
    try:
        formatted = str(getattr(note, "FormattedText", "") or "")
    except Exception:
        formatted = ""
    combined = _normalize_note_text_for_match(plain, formatted)
    if not combined:
        return False, ""
    signatures = set(_YCKT_BOILERPLATE_SIGNATURES) | {
        unicodedata.normalize("NFC", str(code)).lower() for code in FORBIDDEN_STANDARD_CODES
    }
    matched = any(sig in combined for sig in signatures)
    snippet = " ".join((plain or re.sub(r"<[^>]+>", " ", formatted)).split())[:120]
    return matched, snippet


def _cleanup_existing_yckt_boilerplate_notes(
    sheet: Any,
    formatted_text: str,
    text_style_obj: Any,
    warnings: list[str],
) -> tuple[list[dict[str, Any]], Any | None]:
    """Delete (or in-place replace if undeletable) template boilerplate / YCKT ``GeneralNotes``.

    Iterates strictly in reverse 1-based index order (``Count..1``) outside API transactions
    for Inventor 2021 (Major 25) COM collection safety.
    """
    drawing_notes = getattr(sheet, "DrawingNotes", None)
    general_notes = getattr(drawing_notes, "GeneralNotes", None) if drawing_notes is not None else None
    if general_notes is None:
        return [], None
    try:
        count = int(getattr(general_notes, "Count", 0) or 0)
    except Exception:
        return [], None
    item_fn = getattr(general_notes, "Item", None)
    if count <= 0 or not callable(item_fn):
        return [], None

    cleaned: list[dict[str, Any]] = []
    replaced_in_place_note: Any | None = None
    for idx in range(count, 0, -1):
        try:
            note = item_fn(idx)
        except Exception as exc:
            warnings.append(f"Failed to inspect GeneralNotes.Item({idx}): {exc}")
            continue
        if note is None:
            continue
        is_boilerplate, snippet = _is_yckt_boilerplate_note(note)
        if not is_boilerplate:
            continue

        delete_fn = getattr(note, "Delete", None)
        deleted = False
        if callable(delete_fn):
            try:
                delete_fn()
                cleaned.append({"index": idx, "action": "deleted", "text_snippet": snippet})
                deleted = True
            except Exception as exc:
                warnings.append(
                    f"Failed to delete boilerplate GeneralNote at index {idx} ('{snippet}'): {exc}"
                )
        if deleted:
            continue

        # Secondary fallback if Delete() is unavailable/blocked: overwrite text so forbidden codes never persist
        if replaced_in_place_note is None and hasattr(note, "FormattedText"):
            try:
                note.FormattedText = formatted_text
                if text_style_obj is not None and hasattr(note, "TextStyle"):
                    try:
                        note.TextStyle = text_style_obj
                    except Exception:
                        pass
                replaced_in_place_note = note
                cleaned.append({"index": idx, "action": "replaced_in_place", "text_snippet": snippet})
                continue
            except Exception as exc:
                warnings.append(
                    f"Failed to overwrite boilerplate GeneralNote at index {idx} ('{snippet}'): {exc}"
                )
        warnings.append(
            f"Matched boilerplate GeneralNote at index {idx} ('{snippet}') could not be removed."
        )

    return cleaned, replaced_in_place_note


def add_technical_requirements_note(
    app: Any,
    sheet: Any,
    lines: Sequence[str] | None = None,
    *,
    heading: str = DEFAULT_YCKT_HEADING,
    general_tolerance: str = "TCVN 2263-1:2007-mk",
    text_style_name: str = DEFAULT_YCKT_TEXT_STYLE,
    position_mm: Sequence[float] | None = None,
    box_width_mm: float | None = None,
    replace_existing_boilerplate: bool = True,
    drawing_doc: Any = None,
) -> dict[str, Any]:
    """Add Technical Requirements (``YCKT``) ``GeneralNote`` above the ``KTM`` title block.

    Defaults to Arial ``TCVN 2.5 (YCKT)`` TextStyle and STV A05
    ``"Dung sai các kích thước còn lại cấp 12 theo TCVN 2263-1:2007-mk."``.
    Rejects disallowed legacy ``ISO 2768-mK`` wording per company HSTK policy.
    When ``replace_existing_boilerplate=True`` (default), cleanly removes pre-existing template
    boilerplate/YCKT ``GeneralNotes`` in reverse index order outside transactions before
    inserting the STV-compliant ``TCVN 2263-1:2007-mk`` note.
    """
    # Guard against disallowed general-tolerance codes (e.g. replaced ISO 2768-mK)
    for text_blob in [general_tolerance, *(lines or ())]:
        upper = str(text_blob or "").upper()
        for forbidden in FORBIDDEN_STANDARD_CODES:
            if forbidden in upper:
                raise ValueError(
                    f"Disallowed standard code '{forbidden}' detected in technical requirements. "
                    "Use 'TCVN 2263-1:2007-mk' per STV Mechanical Standard A05."
                )

    spec = TechnicalRequirementsSpec(
        enabled=True,
        heading=heading,
        text_style=text_style_name,
        general_tolerance=general_tolerance,
        lines=[str(item) for item in (lines or [])],
    )
    rendered_lines = spec.render_lines()
    formatted_text = _format_inventor_xml_text(rendered_lines)

    doc_owner = drawing_doc or getattr(sheet, "Parent", None)
    warnings: list[str] = []
    text_style_obj, resolved_style_name = _resolve_text_style(doc_owner, text_style_name, warnings)

    # Clean pre-existing template boilerplate / legacy YCKT GeneralNotes (reverse index, outside transaction)
    removed_boilerplate_notes: list[dict[str, Any]] = []
    reused_note: Any | None = None
    if replace_existing_boilerplate:
        removed_boilerplate_notes, reused_note = _cleanup_existing_yckt_boilerplate_notes(
            sheet,
            formatted_text,
            text_style_obj,
            warnings,
        )

    # Compute default position directly above the title block (mm)
    if position_mm is not None:
        x_mm, y_mm = float(position_mm[0]), float(position_mm[1])
        effective_width_mm = float(box_width_mm) if box_width_mm is not None else None
    else:
        tb = getattr(sheet, "TitleBlock", None)
        tb_box = getattr(tb, "RangeBox", None) if tb is not None else None
        if tb_box is not None and getattr(tb_box, "MinPoint", None) is not None and getattr(tb_box, "MaxPoint", None) is not None:
            # TitleBlock RangeBox is in Inventor internal cm -> convert to mm
            tb_left_mm = cm_to_mm(float(tb_box.MinPoint.X))
            tb_right_mm = cm_to_mm(float(tb_box.MaxPoint.X))
            tb_top_mm = cm_to_mm(float(tb_box.MaxPoint.Y))
            est_h_mm = max(14.0, len(rendered_lines) * 5.0 + 4.0)
            x_mm = tb_left_mm + 2.0
            y_mm = tb_top_mm + 6.0 + est_h_mm
            effective_width_mm = (
                float(box_width_mm)
                if box_width_mm is not None
                else max(60.0, tb_right_mm - tb_left_mm - 4.0)
            )
        else:
            paper, orient = _infer_sheet_paper_and_orientation(sheet)
            zones = compute_sheet_zones(paper_size=paper, orientation=orient, include_yckt_zone=True)
            anchor = zones["yckt_zone_mm"]["anchor_top_left_mm"]
            x_mm, y_mm = float(anchor[0]), float(anchor[1])
            effective_width_mm = (
                float(box_width_mm)
                if box_width_mm is not None
                else float(zones["yckt_zone_mm"]["width_mm"])
            )

    pos_cm = _create_point2d_from_mm(app, x_mm, y_mm)  # mm -> Inventor internal cm (mm / 10.0)
    note_box_height_mm = max(12.0, len(rendered_lines) * 5.0 + 4.0)

    def _create() -> Any:
        general_notes = sheet.DrawingNotes.GeneralNotes
        if box_width_mm is not None and effective_width_mm is not None:
            corner2_cm = _create_point2d_from_mm(
                app,
                x_mm + effective_width_mm,
                max(5.0, y_mm - note_box_height_mm),
            )  # mm -> cm (mm / 10.0)
            if text_style_obj is not None:
                return general_notes.AddByRectangle(pos_cm, corner2_cm, formatted_text, text_style_obj)
            return general_notes.AddByRectangle(pos_cm, corner2_cm, formatted_text)

        # Verified TypeLib signature: GeneralNotes.AddFitted(PlacementPoint, FormattedText[, TextStyle])
        if text_style_obj is not None:
            return general_notes.AddFitted(pos_cm, formatted_text, text_style_obj)
        return general_notes.AddFitted(pos_cm, formatted_text)

    if reused_note is not None:
        note = reused_note
    else:
        note = _run_in_transaction(app, doc_owner, "Add Technical Requirements Note (YCKT)", _create)

    return {
        "ok": True,
        "lines": rendered_lines,
        "formatted_text": formatted_text,
        "text_readback": str(getattr(note, "Text", "\n".join(rendered_lines)) or ""),
        "text_style_requested": text_style_name,
        "text_style_applied": resolved_style_name,
        "general_tolerance": general_tolerance,
        "position_mm": [round(x_mm, 4), round(y_mm, 4)],
        "position_cm": [round(mm_to_cm(x_mm), 6), round(mm_to_cm(y_mm), 6)],
        "replace_existing_boilerplate": bool(replace_existing_boilerplate),
        "removed_boilerplate_count": len(removed_boilerplate_notes),
        "removed_boilerplate_notes": removed_boilerplate_notes,
        "warnings": warnings,
    }


# ---------------------------------------------------------------------------
# 5. Drawing Save (.idw) & PDF Export (Reusing inv_export._set_nvm_option Fix)
# ---------------------------------------------------------------------------


def save_drawing(
    app: Any,
    drawing_doc: Any = None,
    output_path: str | Path | None = None,
    *,
    overwrite: bool = True,
    workspace_root: str | Path | None = None,
) -> dict[str, Any]:
    """Save a ``DrawingDocument`` as ``.idw`` strictly inside ``CAD-Workspace\\Inventor``."""
    doc = _require_drawing_document(app, drawing_doc)
    if output_path is not None and str(output_path).strip():
        out = Path(output_path)
        if out.suffix.lower() not in {".idw", ".dwg"}:
            out = out.with_suffix(".idw")
        return save_document_as(
            app,
            out,
            doc=doc,
            save_copy_as=False,
            overwrite=overwrite,
            workspace_root=workspace_root,
        )
    return save_document(app, doc=doc, workspace_root=workspace_root)


def export_drawing_pdf(
    app: Any,
    drawing_doc: Any,
    output_path: str | Path,
    *,
    all_color_as_black: bool = False,
    remove_line_weights: bool = False,
    vector_resolution: int = 400,
    sheet_range: str = "all",
    from_sheet: int = 1,
    to_sheet: int = 1,
    overwrite: bool = True,
    workspace_root: str | Path | None = None,
) -> dict[str, Any]:
    """Export an Inventor ``DrawingDocument`` to PDF via ``inv_export.export_via_translator``.

    Uses verified Inventor 2021 PDF Translator CLSID ``{0AC6FD96-2F4D-42CE-8BE0-8AEA580399E4}``
    and ``_set_nvm_option`` (``DISPATCH_PROPERTYPUT`` overwrite fix) for ``All_Color_AS_Black``,
    ``Remove_Line_Weights``, ``Vector_Resolution``, and ``Sheet_Range``.
    """
    doc = _require_drawing_document(app, drawing_doc)
    range_key = str(sheet_range or "all").strip().lower()
    if range_key not in _PRINT_RANGE_MAP:
        raise ValueError(
            f"Unsupported sheet_range '{sheet_range}'. Expected 'all', 'current', or 'range'."
        )
    if int(vector_resolution) <= 0:
        raise ValueError("vector_resolution must be a positive integer.")

    out = Path(output_path)
    if out.suffix.lower() != ".pdf":
        out = out.with_suffix(".pdf")

    options: dict[str, Any] = {
        "All_Color_AS_Black": 1 if all_color_as_black else 0,
        "Remove_Line_Weights": 1 if remove_line_weights else 0,
        "Vector_Resolution": int(vector_resolution),
        "Sheet_Range": _PRINT_RANGE_MAP[range_key],
    }
    if range_key == "range":
        options["Custom_Begin_Sheet"] = int(from_sheet)
        options["Custom_End_Sheet"] = int(to_sheet)

    result = export_via_translator(
        app,
        doc,
        out,
        PDF_TRANSLATOR_CLSID,
        options,
        format_name="PDF",
        overwrite=overwrite,
        workspace_root=workspace_root,
    )
    if result.get("ok"):
        result["pdf_path"] = result["output_path"]
    return result


# ---------------------------------------------------------------------------
# 6. End-to-End Spec-Driven Drawing Generator
# ---------------------------------------------------------------------------


def generate_drawing_from_spec(
    app: Any,
    spec: str | Path | Mapping[str, Any] | DrawingSpec,
    *,
    dry_run: bool = False,
    workspace_root: str | Path | None = None,
) -> dict[str, Any]:
    """End-to-end automated TCVN 2D drawing generator from a declarative ``DrawingSpec``.

    Stages:
    1. Validate ``DrawingSpec`` against STV v1.1.0 & company template rules.
    2. Pre-check (and optionally sync) model ``<SUBJECT>``, ``<PART NUMBER>``, ``<MATERIAL>``.
    3. Create drawing from ``TTCN-Arial - Inventor 2021.idw`` (preset sheet + pruning + TCVN check).
    4. Lay out First-Angle standard views (+ optional Isometric, Sections, Details).
    5. Add centermarks/centerlines, retrieve & arrange dimensions, hole/thread notes, and YCKT note.
    6. Sync sheet name (``<Stock Number>-<Part Number>``).
    7. Save ``.idw`` and export ``.pdf`` strictly inside ``CAD-Workspace\\Inventor``.
    """
    validation = validate_drawing_spec(spec)
    if not validation.get("ok"):
        return {
            "ok": False,
            "status": "blocked",
            "stage": "validation",
            "validation": validation,
            "manual_review_required": True,
        }

    normalized = DrawingSpec.from_dict(validation["normalized"])
    if dry_run:
        return {
            "ok": True,
            "status": "pass",
            "dry_run": True,
            "stage": "plan",
            "spec": normalized.to_dict(),
            "layout_preview": validation.get("layout_preview"),
            "yckt_preview": (
                normalized.technical_requirements.render_lines()
                if normalized.technical_requirements.enabled
                else []
            ),
            "manual_review_required": True,
        }

    model_doc, opened_model = _resolve_model_document(app, normalized.source_model)
    warnings: list[str] = []

    # Optional pre-sync of title-block metadata on the 3D model when explicitly supplied in spec
    metadata_sync: dict[str, Any] | None = None
    if normalized.title_block_metadata:
        tb_meta = dict(normalized.title_block_metadata)
        metadata_sync = set_tcvn_metadata(
            model_doc,
            app=app,
            part_number=tb_meta.get("part_number") or tb_meta.get("Part Number"),
            drawing_no=tb_meta.get("drawing_no") or tb_meta.get("DrawingNo"),
            title=tb_meta.get("title") or tb_meta.get("Title"),
            subject=tb_meta.get("subject") or tb_meta.get("Subject"),
            description=tb_meta.get("description") or tb_meta.get("Description"),
            designer=tb_meta.get("designer") or tb_meta.get("Designer"),
            author=tb_meta.get("author") or tb_meta.get("Author"),
            material=tb_meta.get("material") or tb_meta.get("Material"),
            general_tolerance=tb_meta.get("general_tolerance") or tb_meta.get("GeneralTolerance"),
            surface_roughness=tb_meta.get("surface_roughness") or tb_meta.get("SurfaceRoughness"),
            standard=tb_meta.get("standard") or tb_meta.get("Standard"),
            revision_number=tb_meta.get("revision_number") or tb_meta.get("Revision Number"),
            project=tb_meta.get("project") or tb_meta.get("Project"),
            company=tb_meta.get("company") or tb_meta.get("Company"),
            checked_by=tb_meta.get("checked_by") or tb_meta.get("Checked By"),
            approved_by=tb_meta.get("approved_by") or tb_meta.get("Engr Approved By"),
            extra_custom=(
                {"Stock Number": tb_meta["stock_number"]}
                if tb_meta.get("stock_number")
                else None
            ),
            save=False,
        )

    iproperty_check = check_model_title_block_iproperties(model_doc)
    warnings.extend(iproperty_check.get("warnings", []))

    drawing_doc, create_meta = create_drawing_from_template(
        app,
        model_doc,
        template_path=normalized.template_path,
        sheet_preset=normalized.sheet_preset,
        sheet_size=normalized.paper_size,
        orientation=normalized.orientation,
        prune_unused_sheets=normalized.prune_unused_sheets,
        auto_name_sheet=False,  # Run once after views are placed
        create_visible=True,
    )
    warnings.extend(create_meta.get("warnings", []))
    sheet = _resolve_target_sheet(drawing_doc)

    view_handles, views_result = _auto_layout_standard_views_internal(
        app,
        sheet,
        model_doc,
        model_size_mm=normalized.model_size_mm,
        paper_size=normalized.paper_size,
        orientation=normalized.orientation,
        sheet_preset=normalized.sheet_preset,
        projection=normalized.projection,
        model_up_axis=normalized.model_up_axis,
        base_view_orientation=normalized.base_view_orientation,
        side_view=normalized.side_view,
        include_top=normalized.include_top,
        include_side=normalized.include_side,
        include_isometric=normalized.include_isometric,
        requested_scale=normalized.scale,
        allow_extended_scales=normalized.allow_extended_tcvn_scales,
        view_style=normalized.view_style,
        gap_mm=normalized.gap_mm,
        dimension_margin_mm=normalized.dimension_margin_mm,
        include_yckt_zone=normalized.technical_requirements.enabled,
        auto_name_sheet=False,
        drawing_doc=drawing_doc,
    )
    if not views_result.get("ok"):
        return {
            "ok": False,
            "status": "blocked",
            "stage": "views",
            "drawing_creation": create_meta,
            "views": views_result,
            "warnings": warnings,
            "manual_review_required": True,
        }

    # Add declared Section views
    section_results: list[dict[str, Any]] = []
    for sec in normalized.sections:
        parent = view_handles.get(sec.parent_view.lower()) or _find_view_by_name(sheet, sec.parent_view)
        sec_view, sec_meta = add_section_view(
            app,
            sheet,
            parent,
            sec.cut_start_mm,  # type: ignore[arg-type]
            sec.cut_end_mm,  # type: ignore[arg-type]
            sec.position_mm,  # type: ignore[arg-type]
            label=sec.label or "A",
            scale=sec.scale,
            view_style=sec.view_style,
            show_label=sec.show_label,
            full_depth=sec.full_depth,
            section_depth_mm=sec.section_depth_mm,
            reverse_direction=sec.reverse_direction,
            aligned=sec.aligned,
            drawing_doc=drawing_doc,
        )
        view_handles[f"section_{sec.label.lower()}"] = sec_view
        section_results.append(sec_meta)

    # Add declared Detail views
    detail_results: list[dict[str, Any]] = []
    for det in normalized.details:
        parent = view_handles.get(det.parent_view.lower()) or _find_view_by_name(sheet, det.parent_view)
        det_view, det_meta = add_detail_view(
            app,
            sheet,
            parent,
            det.fence_center_mm,  # type: ignore[arg-type]
            det.fence_radius_mm,
            det.position_mm,  # type: ignore[arg-type]
            label=det.label or "B",
            scale=det.scale if det.scale is not None else 2.0,
            view_style=det.view_style,
            circular_fence=det.circular_fence,
            fence_corner_two_mm=det.fence_corner_two_mm,
            show_label=det.show_label,
            drawing_doc=drawing_doc,
        )
        view_handles[f"detail_{det.label.lower()}"] = det_view
        detail_results.append(det_meta)

    # Annotations
    ann = normalized.annotations
    annotations_report: dict[str, Any] = {}
    if ann.centermarks or ann.centerlines:
        annotations_report["centermarks_centerlines"] = add_centermarks_and_centerlines(
            app,
            sheet,
            add_centermarks=ann.centermarks,
            add_centerlines=ann.centerlines,
            drawing_doc=drawing_doc,
        )
    if ann.retrieve_dimensions:
        annotations_report["dimensions"] = retrieve_model_dimensions(
            app,
            sheet,
            arrange=ann.arrange_dimensions,
            drawing_doc=drawing_doc,
        )
    if ann.hole_thread_notes:
        annotations_report["hole_thread_notes"] = add_hole_and_thread_notes(
            app,
            sheet,
            offset_mm=ann.hole_note_offset_mm,
            drawing_doc=drawing_doc,
        )

    # Technical Requirements (YCKT)
    yckt_report: dict[str, Any] | None = None
    if normalized.technical_requirements.enabled:
        yckt_report = add_technical_requirements_note(
            app,
            sheet,
            lines=normalized.technical_requirements.lines,
            heading=normalized.technical_requirements.heading,
            general_tolerance=normalized.technical_requirements.general_tolerance,
            text_style_name=normalized.technical_requirements.text_style,
            position_mm=normalized.technical_requirements.position_mm,
            box_width_mm=normalized.technical_requirements.box_width_mm,
            drawing_doc=drawing_doc,
        )
        warnings.extend(yckt_report.get("warnings", []))

    # VBA Sheet Auto-Naming (<Stock Number>-<Part Number>)
    sheet_naming: dict[str, Any] | None = None
    if normalized.auto_name_sheet:
        sheet_naming = sync_sheet_names(app, drawing_doc, sheet=sheet)

    # Update drawing document
    update2 = getattr(drawing_doc, "Update2", None)
    if callable(update2):
        try:
            update2(True)
        except Exception:
            pass
    elif callable(getattr(sheet, "Update", None)):
        try:
            sheet.Update()
        except Exception:
            pass

    # Save .idw and/or export .pdf strictly inside CAD-Workspace\Inventor
    saved_idw: dict[str, Any] | None = None
    exported_pdf: dict[str, Any] | None = None
    out = normalized.outputs
    if out.save_idw and out.idw_path:
        saved_idw = save_drawing(
            app,
            drawing_doc,
            out.idw_path,
            overwrite=out.overwrite,
            workspace_root=workspace_root,
        )
    if out.export_pdf and out.pdf_path:
        exported_pdf = export_drawing_pdf(
            app,
            drawing_doc,
            out.pdf_path,
            all_color_as_black=out.pdf_all_black,
            remove_line_weights=out.pdf_remove_line_weights,
            vector_resolution=out.pdf_vector_resolution,
            sheet_range=out.pdf_sheet_range,
            overwrite=out.overwrite,
            workspace_root=workspace_root,
        )

    doc_activate_fn = getattr(drawing_doc, "Activate", None)
    if callable(doc_activate_fn):
        try:
            doc_activate_fn()
        except Exception:
            pass

    idw_ok = saved_idw is None or bool(saved_idw.get("ok"))
    pdf_ok = exported_pdf is None or bool(exported_pdf.get("ok"))
    overall_ok = idw_ok and pdf_ok

    return {
        "ok": overall_ok,
        "status": "pass" if overall_ok else "failed",
        "stage": "complete",
        "source_model": normalized.source_model,
        "model_opened_temporarily": opened_model,
        "iproperty_check": iproperty_check,
        "metadata_sync": metadata_sync,
        "drawing_creation": create_meta,
        "views": views_result,
        "sections": section_results,
        "details": detail_results,
        "annotations": annotations_report,
        "technical_requirements": yckt_report,
        "sheet_naming": sheet_naming,
        "saved_idw": saved_idw,
        "exported_pdf": exported_pdf,
        "warnings": list(dict.fromkeys(warnings)),
        "manual_review_required": True,
    }
