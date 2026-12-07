"""TCVN 2D Drawing Package Builder, Assembly Parts List (`MODIFY_BK` Port) & Auto-Balloon Engine.

Provides full functional parity with SolidWorks ``sw_drawing_package.py`` plus a faithful
headless Python port of the company ``MODIFY_BK`` VBA macro (``references/company_template_vba_spec.md``
§3.1) for Autodesk Inventor 2021-2027 (Major 25-31):

- ``format_parts_list_tcvn()``: Headless port of ``MODIFY_BK`` supporting both standalone
  ``Bang ke`` (``KTM BK``, top-down) and assembly-embedded ``Ban ve lap`` (``KTM BL``,
  bottom-up) Parts Lists with TCVN 3824:1983 column widths parsed read-only from STV ``C09``
  (ZERO hardcoded standard tables), ``mm -> cm`` width/position conversion, alignments,
  ``TCVN 2.5`` text styles, 3-group suffix classification (``"00"`` -> ``"ĐƠN VỊ LẮP"``,
  manufactured -> ``"CHI TIẾT"``, ``"TC"`` -> ``"CHI TIẾT MUA SẴN"``), top ``"TÀI LIỆU"``
  document block (``<Part Number>.BL`` + ``<Subject>``), blank Item/Qty on header/spacer
  rows, and ``PartsList.SaveItemOverridesToBOM()`` inside ``inventor_transaction()`` with
  ZERO UI dialogs.
- ``add_parts_list()`` and ``add_auto_balloons()``: Native assembly drawing BOM and balloon
  placement with ``mm -> cm`` conversion and STV ``C09 §5`` horizontal underline style default.
- ``build_drawing_package()``: Multi-format release package orchestrator (``.idw``, ``.pdf``,
  optional ``.dxf``/``.dwg`` via ``inv_export.export_via_translator`` using ``_set_nvm_option``),
  automatic ``format_parts_list_tcvn``, automated ``inv_drawing_review`` gate, and SHA-256
  ``drawing_package_manifest.json`` strictly inside ``CAD-Workspace\\Inventor``.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any

try:
    from inv_connect import (
        cm_to_mm,
        ensure_inside_cad_workspace,
        get_com_item,
        inventor_transaction,
        iter_com_collection,
        mm_to_cm,
        silent_operation,
    )
    from inv_drawing import (
        export_drawing_pdf,
        generate_drawing_from_spec,
        save_drawing,
    )
    from inv_drawing_spec import (
        DEFAULT_NOTE_TEXT_STYLE,
        DrawingSpec,
        compute_sheet_zones,
        get_standards_root,
        load_stv_paper_formats,
    )
    from inv_enums import (
        BalloonDirectionEnum,
        BalloonTypeEnum,
        DWG_TRANSLATOR_CLSID,
        DXF_TRANSLATOR_CLSID,
        DocumentTypeEnum,
        HeadingPlacementEnum,
        HorizontalTextAlignmentEnum,
        NumberingSchemeEnum,
        PROPERTY_SET_DESIGN_TRACKING_FMTID,
        PROPERTY_SET_DESIGN_TRACKING_NAME,
        PROPERTY_SET_SUMMARY_FMTID,
        PROPERTY_SET_SUMMARY_NAME,
        PartsListLevelEnum,
        PointIntentEnum,
        TableDirectionEnum,
        balloon_type_name,
        heading_placement_name,
        parts_list_level_name,
        table_direction_name,
    )
    from inv_export import export_via_translator
except ImportError:
    from .inv_connect import (  # type: ignore[no-redef]
        cm_to_mm,
        ensure_inside_cad_workspace,
        get_com_item,
        inventor_transaction,
        iter_com_collection,
        mm_to_cm,
        silent_operation,
    )
    from .inv_drawing import (  # type: ignore[no-redef]
        export_drawing_pdf,
        generate_drawing_from_spec,
        save_drawing,
    )
    from .inv_drawing_spec import (  # type: ignore[no-redef]
        DEFAULT_NOTE_TEXT_STYLE,
        DrawingSpec,
        compute_sheet_zones,
        get_standards_root,
        load_stv_paper_formats,
    )
    from .inv_enums import (  # type: ignore[no-redef]
        BalloonDirectionEnum,
        BalloonTypeEnum,
        DWG_TRANSLATOR_CLSID,
        DXF_TRANSLATOR_CLSID,
        DocumentTypeEnum,
        HeadingPlacementEnum,
        HorizontalTextAlignmentEnum,
        NumberingSchemeEnum,
        PROPERTY_SET_DESIGN_TRACKING_FMTID,
        PROPERTY_SET_DESIGN_TRACKING_NAME,
        PROPERTY_SET_SUMMARY_FMTID,
        PROPERTY_SET_SUMMARY_NAME,
        PartsListLevelEnum,
        PointIntentEnum,
        TableDirectionEnum,
        balloon_type_name,
        heading_placement_name,
        parts_list_level_name,
        table_direction_name,
    )
    from .inv_export import export_via_translator  # type: ignore[no-redef]


# Verbatim Vietnamese TCVN / MODIFY_BK BOM section headers (company_template_vba_spec.md §3.1)
MODIFY_BK_SECTION_DOCUMENTS = "TÀI LIỆU"
MODIFY_BK_SECTION_ASSEMBLIES = "ĐƠN VỊ LẮP"
MODIFY_BK_SECTION_PARTS = "CHI TIẾT"
MODIFY_BK_SECTION_PURCHASED = "CHI TIẾT MUA SẴN"

_PARTS_LIST_LEVEL_MAP: dict[str, int] = {
    "structured": int(PartsListLevelEnum.kStructured),
    "first_level": int(PartsListLevelEnum.kFirstLevelComponents),
    "parts_only": int(PartsListLevelEnum.kPartsOnly),
    "structured_all_levels": int(PartsListLevelEnum.kStructuredAllLevels),
    "all_levels": int(PartsListLevelEnum.kStructuredAllLevels),
}

_NUMBERING_SCHEME_MAP: dict[str, int] = {
    "numeric": int(NumberingSchemeEnum.kNumericNumbering),
    "lowercase_alpha": int(NumberingSchemeEnum.kLowercaseAlphaNumbering),
    "uppercase_alpha": int(NumberingSchemeEnum.kUppercaseAlphaNumbering),
}

_BALLOON_TYPE_MAP: dict[str, int] = {
    "circular_one": int(BalloonTypeEnum.kCircularWithOneEntryBalloonType),
    "circular": int(BalloonTypeEnum.kCircularWithOneEntryBalloonType),
    "circular_two": int(BalloonTypeEnum.kCircularWithTwoEntriesBalloonType),
    "hexagon": int(BalloonTypeEnum.kHexagonBalloonType),
    "linear": int(BalloonTypeEnum.kLinearBalloonType),
    "underline": int(BalloonTypeEnum.kNoneBalloonType),
    "none": int(BalloonTypeEnum.kNoneBalloonType),
    "sketched_symbol": int(BalloonTypeEnum.kSketchedSymbolBalloonType),
    "rectangle": int(BalloonTypeEnum.kRectangleBalloonType),
}

_BALLOON_DIRECTION_MAP: dict[str, int] = {
    "top": int(BalloonDirectionEnum.kTopDirection),
    "bottom": int(BalloonDirectionEnum.kBottomDirection),
    "left": int(BalloonDirectionEnum.kLeftDirection),
    "right": int(BalloonDirectionEnum.kRightDirection),
}

_ALIGNMENT_MAP: dict[str, int] = {
    "center": int(HorizontalTextAlignmentEnum.kAlignTextCenter),
    "left": int(HorizontalTextAlignmentEnum.kAlignTextLeft),
    "right": int(HorizontalTextAlignmentEnum.kAlignTextRight),
}

_TABLE_DIRECTION_MAP: dict[str, int] = {
    "top_down": int(TableDirectionEnum.kTopDownDirection),
    "bottom_up": int(TableDirectionEnum.kBottomUpDirection),
}

_HEADING_PLACEMENT_MAP: dict[str, int] = {
    "top": int(HeadingPlacementEnum.kHeadingAtTop),
    "bottom": int(HeadingPlacementEnum.kHeadingAtBottom),
    "none": int(HeadingPlacementEnum.kNoHeading),
}


# ---------------------------------------------------------------------------
# Read-Only STV C09 Parts List Layout Parser (ZERO Hardcoded Width Tables)
# ---------------------------------------------------------------------------


def _parse_c09_markdown_table(section_text: str) -> list[dict[str, Any]]:
    """Parse a 2-row STV C09 BOM header/width Markdown table into column specs."""
    table_lines = [line.strip() for line in section_text.splitlines() if line.strip().startswith("|")]
    if len(table_lines) < 3:
        return []
    header_cells = [c.strip() for c in table_lines[0].strip("|").split("|")]
    width_cells = [c.strip() for c in table_lines[2].strip("|").split("|")]
    if len(header_cells) < 2 or len(width_cells) < 2:
        return []

    columns: list[dict[str, Any]] = []
    # Skip first label column ("Cột" / "Rộng (mm)")
    for col_title, raw_w in zip(header_cells[1:], width_cells[1:]):
        match = re.search(r"\d+(?:[.,]\d+)?", raw_w)
        if not match:
            continue
        width_mm = float(match.group(0).replace(",", "."))
        title_clean = col_title.strip()
        title_l = title_clean.lower()
        is_centered = any(
            k in title_l for k in ("khổ", "miền", "vị trí", "số lượng", "stt", "item", "qty")
        )
        columns.append(
            {
                "title": title_clean,
                "width_mm": width_mm,
                "title_alignment": "center",
                "value_alignment": "center" if is_centered else "left",
            }
        )
    return columns


@lru_cache(maxsize=1)
def load_stv_parts_list_layouts() -> dict[str, Any]:
    """Parse TCVN 3824:1983 Parts List column definitions read-only from STV ``C09``.

    Source of truth: ``standards/references/C_trinh-bay-ban-ve/C09_ban-ve-lap.md`` §6.1 & §6.2.
    """
    c09_path = (
        get_standards_root()
        / "references"
        / "C_trinh-bay-ban-ve"
        / "C09_ban-ve-lap.md"
    )
    if not c09_path.is_file():
        raise FileNotFoundError(f"STV C09 reference missing: {c09_path}")

    text = c09_path.read_text(encoding="utf-8")
    idx_61 = text.find("### 6.1")
    idx_62 = text.find("### 6.2")
    idx_63 = text.find("### 6.3")
    if idx_61 < 0 or idx_62 < 0:
        raise RuntimeError(f"Failed to locate §6.1 / §6.2 Parts List tables in STV C09: {c09_path}")

    sec_61 = text[idx_61:idx_62]
    sec_62 = text[idx_62 : (idx_63 if idx_63 > idx_62 else len(text))]

    bang_ke_cols = _parse_c09_markdown_table(sec_61)
    ban_ve_lap_cols = _parse_c09_markdown_table(sec_62)
    if not bang_ke_cols or not ban_ve_lap_cols:
        raise RuntimeError(f"Parsed empty TCVN 3824 Parts List layout from STV C09: {c09_path}")

    return {
        "source": str(c09_path),
        "bang_ke_a4": {
            "mode": "bang_ke_top_down",
            "table_direction": "top_down",
            "heading_placement": "top",
            "columns": bang_ke_cols,
            "total_width_mm": round(sum(c["width_mm"] for c in bang_ke_cols), 3),
        },
        "ban_ve_lap": {
            "mode": "ban_ve_lap_bottom_up",
            "table_direction": "bottom_up",
            "heading_placement": "bottom",
            "columns": ban_ve_lap_cols,
            "total_width_mm": round(sum(c["width_mm"] for c in ban_ve_lap_cols), 3),
        },
    }


# ---------------------------------------------------------------------------
# Internal COM Helpers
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


def _resolve_view(sheet: Any, view_or_name: Any = None) -> Any:
    if view_or_name is not None and not isinstance(view_or_name, str):
        return view_or_name
    views = getattr(sheet, "DrawingViews", None)
    if views is None or int(getattr(views, "Count", 0)) == 0:
        raise RuntimeError(f"Sheet '{getattr(sheet, 'Name', '')}' has no DrawingViews.")
    if not view_or_name:
        return get_com_item(views, 1)
    target_l = view_or_name.strip().lower()
    for _idx, view in iter_com_collection(views):
        if str(getattr(view, "Name", "") or "").strip().lower() == target_l:
            return view
    raise LookupError(f"DrawingView '{view_or_name}' not found on sheet '{getattr(sheet, 'Name', '')}'.")


def _run_in_transaction(app: Any, doc: Any, name: str, fn: Any) -> Any:
    if app is not None and doc is not None and getattr(app, "TransactionManager", None) is not None:
        with inventor_transaction(app, doc, name):
            return fn()
    return fn()


def _create_point2d_mm(app: Any, x_mm: float, y_mm: float) -> Any:
    tg = getattr(app, "TransientGeometry", None)
    if tg is None:
        raise RuntimeError("Inventor Application.TransientGeometry is unavailable.")
    x_cm = mm_to_cm(float(x_mm))  # mm -> Inventor internal cm (mm / 10.0)
    y_cm = mm_to_cm(float(y_mm))  # mm -> Inventor internal cm (mm / 10.0)
    return tg.CreatePoint2d(x_cm, y_cm)


def _read_prop(doc: Any, set_name: str, fmtid: str, prop_id: int, prop_name: str) -> str:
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
                    str(getattr(ps, "Name", "") or "").lower() == set_name.lower()
                    or str(getattr(ps, "InternalName", "") or "").upper() == fmtid.upper()
                ):
                    target_ps = ps
                    break
        except Exception:
            return ""
    if target_ps is None:
        return ""

    by_id = getattr(target_ps, "ItemByPropId", None)
    if callable(by_id):
        try:
            p = by_id(prop_id)
            if p is not None and getattr(p, "Value", None) is not None:
                return str(p.Value).strip()
        except Exception:
            pass
    try:
        p = target_ps.Item(prop_name)
        if p is not None and getattr(p, "Value", None) is not None:
            return str(p.Value).strip()
    except Exception:
        pass
    return ""


def _resolve_model_for_parts_list(sheet: Any, parts_list: Any, explicit_model: Any = None) -> Any | None:
    if explicit_model is not None:
        return explicit_model
    for owner in (parts_list,):
        ref_desc = getattr(owner, "ReferencedDocumentDescriptor", None)
        ref_doc = getattr(ref_desc, "ReferencedDocument", None) if ref_desc is not None else None
        if ref_doc is not None:
            return ref_doc
    parent_view = getattr(parts_list, "ParentView", None)
    if parent_view is not None:
        ref_desc = getattr(parent_view, "ReferencedDocumentDescriptor", None)
        ref_doc = getattr(ref_desc, "ReferencedDocument", None) if ref_desc is not None else None
        if ref_doc is not None:
            return ref_doc
    views = getattr(sheet, "DrawingViews", None)
    if views is not None and int(getattr(views, "Count", 0)) > 0:
        first_view = get_com_item(views, 1)
        ref_desc = getattr(first_view, "ReferencedDocumentDescriptor", None)
        if ref_desc is not None:
            return getattr(ref_desc, "ReferencedDocument", None)
    return None


def _detect_sheet_bom_mode(sheet: Any, parts_list: Any, style_config: Mapping[str, Any] | None) -> str:
    """Detect whether the sheet uses standalone ``Bang ke`` (KTM BK) or embedded ``Ban ve lap`` (KTM BL)."""
    if style_config and style_config.get("mode"):
        raw = str(style_config["mode"]).strip().lower()
        if "bk" in raw or "bang_ke" in raw or "top_down" in raw:
            return "bang_ke_a4"
        if "bl" in raw or "ban_ve_lap" in raw or "bottom_up" in raw:
            return "ban_ve_lap"

    tb = getattr(sheet, "TitleBlock", None)
    tb_def = getattr(tb, "Definition", None) if tb is not None else None
    tb_name = str(getattr(tb_def, "Name", None) or getattr(tb, "Name", None) or "").strip().lower()
    sheet_name = str(getattr(sheet, "Name", "") or "").strip().lower()
    if "ktm bk" in tb_name or "bang ke" in sheet_name:
        return "bang_ke_a4"
    if "ktm bl" in tb_name or "ban ve lap" in sheet_name:
        return "ban_ve_lap"

    cols = getattr(parts_list, "PartsListColumns", None)
    col_count = int(getattr(cols, "Count", 0)) if cols is not None else 0
    return "bang_ke_a4" if col_count >= 7 else "ban_ve_lap"


def _detect_key_columns(parts_list: Any) -> dict[str, int]:
    """Locate 1-based Item, Part Number, Designation, and Quantity column indices."""
    cols = getattr(parts_list, "PartsListColumns", None)
    col_count = int(getattr(cols, "Count", 0)) if cols is not None else 0
    found: dict[str, int] = {}

    if cols is not None and col_count > 0:
        for idx, col in iter_com_collection(cols):
            title = str(getattr(col, "Title", "") or "").strip().lower()
            if "item" not in found and any(k in title for k in ("vị trí", "vi tri", "stt", "item", "pos")):
                found["item"] = idx
            elif "part_number" not in found and any(k in title for k in ("ký hiệu", "ky hieu", "part number", "mã", "code")):
                found["part_number"] = idx
            elif "name" not in found and any(k in title for k in ("tên gọi", "ten goi", "subject", "description", "tên", "name")):
                found["name"] = idx
            elif "qty" not in found and any(k in title for k in ("số lượng", "so luong", "qty", "quantity", "sl")):
                found["qty"] = idx

    # Default fallbacks: 7+ columns match exact VBA MODIFY_BK (3, 4, 5, 6); <=6 columns match C09 §6.2 (1, 2, 3, 4)
    if col_count >= 7:
        defaults = {"item": 3, "part_number": 4, "name": 5, "qty": 6}
    else:
        defaults = {"item": 1, "part_number": 2, "name": 3, "qty": 4}

    for k, default_idx in defaults.items():
        if k not in found and default_idx <= max(col_count, 1):
            found[k] = default_idx
    return found


def _classify_part_number_group(part_number: str) -> str:
    """Classify a BOM row per ``MODIFY_BK`` suffix rules (company_template_vba_spec.md §3.1)."""
    code = str(part_number or "").strip().upper()
    if not code:
        return "empty"
    if code.endswith("00"):
        return "assembly"
    if code.endswith("TC"):
        return "purchased"
    return "part"


def _set_cell_value(row: Any, col_idx: int, value: str) -> None:
    cell = get_com_item(row, col_idx)
    cell.Value = value


def _get_cell_value(row: Any, col_idx: int) -> str:
    cell = get_com_item(row, col_idx)
    return str(getattr(cell, "Value", "") or "").strip()


def _resolve_text_style(dwg_doc: Any, style_name: str) -> Any | None:
    styles_mgr = getattr(dwg_doc, "StylesManager", None)
    text_styles = getattr(styles_mgr, "TextStyles", None) if styles_mgr is not None else None
    if text_styles is None:
        return None
    try:
        return text_styles.Item(style_name)
    except Exception:
        want = style_name.strip().lower()
        for _idx, ts in iter_com_collection(text_styles):
            if str(getattr(ts, "Name", "") or "").strip().lower() == want:
                return ts
    return None


def _compute_default_parts_list_position_mm(sheet: Any, mode: str, total_width_mm: float) -> tuple[float, float]:
    """Compute default PartsList anchor position in ``mm`` relative to ``KTM BL`` or ``KTM BK``."""
    sheet_w_mm = cm_to_mm(float(getattr(sheet, "Width", 21.0)))
    sheet_h_mm = cm_to_mm(float(getattr(sheet, "Height", 29.7)))
    stv_c01 = load_stv_paper_formats()
    margins = stv_c01["margins_mm"]
    tb_defaults = stv_c01["title_block_mm"]

    tb = getattr(sheet, "TitleBlock", None)
    tb_box = getattr(tb, "RangeBox", None) if tb is not None else None
    if tb_box is not None and getattr(tb_box, "MinPoint", None) is not None and getattr(tb_box, "MaxPoint", None) is not None:
        tb_left_mm = cm_to_mm(float(tb_box.MinPoint.X))
        tb_right_mm = cm_to_mm(float(tb_box.MaxPoint.X))
        tb_top_mm = cm_to_mm(float(tb_box.MaxPoint.Y))
    else:
        tb_right_mm = sheet_w_mm - margins["right"]
        tb_left_mm = max(margins["left"], tb_right_mm - tb_defaults["width"])
        tb_top_mm = margins["bottom"] + tb_defaults["height"]

    if mode == "bang_ke_a4":
        # Top-down standalone Bang ke placed at top-left inside KV border
        return margins["left"], sheet_h_mm - margins["top"]
    # Bottom-up PartsList anchored directly above KTM BL title block, right-aligned
    anchor_x = max(margins["left"], tb_right_mm - total_width_mm)
    return anchor_x, tb_top_mm


def _sha256_file(path: Path) -> str | None:
    if not path.is_file():
        return None
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------------------
# 1. Headless TCVN Parts List Formatter (`MODIFY_BK` Port)
# ---------------------------------------------------------------------------


def format_parts_list_tcvn(
    app: Any,
    dwg_doc: Any = None,
    *,
    sheet_name: str | None = None,
    parts_list_index: int = 1,
    style_config: Mapping[str, Any] | None = None,
    model_doc: Any = None,
    apply_modify_bk_grouping: bool = True,
    reposition: bool = True,
) -> dict[str, Any]:
    """Faithful headless Python port of ``MODIFY_BK`` for Autodesk Inventor ``PartsList``.

    Configures TCVN 3824:1983 column widths (converted ``mm -> cm``), column titles, horizontal
    alignments, text styles (``TCVN 2.5``), table direction & header placement relative to
    ``KTM BL`` (bottom-up) or ``KTM BK`` (top-down), and executes the deterministic
    ``MODIFY_BK`` 3-group sorting/renumbering + ``TÀI LIỆU`` / ``ĐƠN VỊ LẮP`` / ``CHI TIẾT`` /
    ``CHI TIẾT MUA SẴN`` section insertion + ``SaveItemOverridesToBOM()`` inside an Inventor
    transaction with zero UI dialogs.
    """
    doc = _require_drawing_document(app, dwg_doc)
    sheet = _resolve_sheet(doc, sheet_name=sheet_name)
    parts_lists = getattr(sheet, "PartsLists", None)
    if parts_lists is None or int(getattr(parts_lists, "Count", 0)) == 0:
        raise RuntimeError(f"Sheet '{getattr(sheet, 'Name', '')}' has no PartsLists.")

    parts_list = get_com_item(parts_lists, int(parts_list_index))
    cfg = dict(style_config or {})
    stv_layouts = load_stv_parts_list_layouts()
    mode_key = _detect_sheet_bom_mode(sheet, parts_list, cfg)
    layout_defaults = stv_layouts[mode_key]

    columns_spec: list[dict[str, Any]] = list(cfg.get("columns") or layout_defaults["columns"])
    text_style_name = str(cfg.get("text_style") or DEFAULT_NOTE_TEXT_STYLE)
    table_dir_key = str(cfg.get("table_direction") or layout_defaults["table_direction"]).strip().lower()
    heading_key = str(cfg.get("heading_placement") or layout_defaults["heading_placement"]).strip().lower()
    show_title = bool(cfg.get("show_title", False))

    table_dir_enum = _TABLE_DIRECTION_MAP.get(table_dir_key, int(TableDirectionEnum.kTopDownDirection))
    heading_enum = _HEADING_PLACEMENT_MAP.get(heading_key, int(HeadingPlacementEnum.kHeadingAtTop))

    warnings: list[str] = []
    columns_formatted: list[dict[str, Any]] = []
    group_counts = {"assembly": 0, "part": 0, "purchased": 0}
    sections_inserted: list[str] = []
    document_block_info: dict[str, Any] = {}
    position_mm_applied: list[float] | None = None
    bom_overrides_saved = False
    total_rows_after = 0

    def _apply() -> None:
        nonlocal position_mm_applied, bom_overrides_saved, total_rows_after

        # 1. Table direction, heading placement, show title, and TCVN text styles
        if hasattr(parts_list, "ShowTitle"):
            try:
                parts_list.ShowTitle = show_title
            except Exception:
                pass
        if hasattr(parts_list, "TableDirection"):
            try:
                cur_td = getattr(parts_list, "TableDirection", None)
                td_int = int(table_dir_enum)
                if cur_td is None or int(cur_td) != td_int:
                    parts_list.TableDirection = td_int
            except Exception:
                pass
        if hasattr(parts_list, "HeadingPlacement"):
            try:
                cur_hp = getattr(parts_list, "HeadingPlacement", None)
                hp_int = int(heading_enum)
                if cur_hp is None or int(cur_hp) != hp_int:
                    parts_list.HeadingPlacement = hp_int
            except Exception:
                pass

        ts_obj = _resolve_text_style(doc, text_style_name)
        if ts_obj is not None:
            for attr in ("TitleTextStyle", "ColumnHeaderTextStyle", "DataTextStyle"):
                if hasattr(parts_list, attr):
                    try:
                        setattr(parts_list, attr, ts_obj)
                    except Exception:
                        pass
        else:
            warnings.append(f"TextStyle '{text_style_name}' not found; retaining existing PartsList text style.")

        # 2. Configure columns (title, width in cm, horizontal alignments)
        cols_col = getattr(parts_list, "PartsListColumns", None)
        if cols_col is not None:
            col_count = int(getattr(cols_col, "Count", 0))
            for idx in range(1, col_count + 1):
                col = get_com_item(cols_col, idx)
                spec = columns_spec[idx - 1] if idx - 1 < len(columns_spec) else None
                if spec is not None:
                    if spec.get("title") and cfg.get("rename_headers", True):
                        try:
                            col.Title = str(spec["title"])
                        except Exception:
                            pass
                    if spec.get("width_mm") is not None:
                        w_mm = float(spec["width_mm"])
                        w_cm = mm_to_cm(w_mm)  # mm -> Inventor internal cm (mm / 10.0)
                        col.Width = w_cm
                    t_align = _ALIGNMENT_MAP.get(str(spec.get("title_alignment", "center")).lower())
                    v_align = _ALIGNMENT_MAP.get(str(spec.get("value_alignment", "left")).lower())
                    if t_align is not None and hasattr(col, "TitleHorizontalJustification"):
                        try:
                            col.TitleHorizontalJustification = int(t_align)
                        except Exception:
                            pass
                    if v_align is not None and hasattr(col, "ValueHorizontalJustification"):
                        try:
                            col.ValueHorizontalJustification = int(v_align)
                        except Exception:
                            pass

                actual_w_cm = float(getattr(col, "Width", 0.0) or 0.0)
                columns_formatted.append(
                    {
                        "index": idx,
                        "title": str(getattr(col, "Title", "") or ""),
                        "width_mm": round(cm_to_mm(actual_w_cm), 4),
                        "width_cm": round(actual_w_cm, 6),
                        "title_justification": getattr(col, "TitleHorizontalJustification", None),
                        "value_justification": getattr(col, "ValueHorizontalJustification", None),
                    }
                )

        # 3. Position relative to KTM BL / KTM BK (mm -> cm)
        if reposition or cfg.get("position_mm") is not None:
            if cfg.get("position_mm") is not None:
                px_mm, py_mm = float(cfg["position_mm"][0]), float(cfg["position_mm"][1])
            else:
                total_w_mm = sum(item["width_mm"] for item in columns_formatted) or float(layout_defaults["total_width_mm"])
                px_mm, py_mm = _compute_default_parts_list_position_mm(sheet, mode_key, total_w_mm)
            try:
                parts_list.Position = _create_point2d_mm(app, px_mm, py_mm)
                position_mm_applied = [round(px_mm, 4), round(py_mm, 4)]
            except Exception as exc:
                warnings.append(f"Could not reposition PartsList: {exc}")

        # 4. Deterministic MODIFY_BK row sorting, renumbering & section header insertion
        rows_col = getattr(parts_list, "PartsListRows", None)
        if apply_modify_bk_grouping and rows_col is not None and int(getattr(rows_col, "Count", 0)) > 0:
            key_cols = _detect_key_columns(parts_list)
            item_col = key_cols.get("item")
            part_no_col = key_cols.get("part_number")
            name_col = key_cols.get("name")
            qty_col = key_cols.get("qty")

            if not all(c is not None for c in (item_col, part_no_col, name_col, qty_col)):
                warnings.append(
                    f"PartsList columns incomplete for MODIFY_BK grouping (detected {key_cols}); skipped row grouping."
                )
            else:
                assert item_col and part_no_col and name_col and qty_col
                part_no_title = str(getattr(get_com_item(cols_col, part_no_col), "Title", "") or "")
                item_title = str(getattr(get_com_item(cols_col, item_col), "Title", "") or "")

                # Step 4.1: Pre-sort by Part Number ascending
                sort_fn = getattr(parts_list, "Sort", None)
                if callable(sort_fn) and part_no_title:
                    sort_fn(part_no_title, True)

                # Step 4.2: Classify rows into 3 groups ("00" -> assembly, manufactured -> part, "TC" -> purchased)
                assemblies: list[Any] = []
                parts: list[Any] = []
                purchased: list[Any] = []
                for _ridx, row in iter_com_collection(rows_col):
                    if getattr(row, "Custom", False):
                        continue
                    code = _get_cell_value(row, part_no_col)
                    grp = _classify_part_number_group(code)
                    if grp == "assembly":
                        assemblies.append(row)
                    elif grp == "purchased":
                        purchased.append(row)
                    elif grp == "part":
                        parts.append(row)

                group_counts["assembly"] = len(assemblies)
                group_counts["part"] = len(parts)
                group_counts["purchased"] = len(purchased)

                # Assign sequential item numbers 1..N across Group 1 -> Group 2 -> Group 3
                stt = 1
                for bucket in (assemblies, parts, purchased):
                    for row in bucket:
                        _set_cell_value(row, item_col, str(stt))
                        stt += 1

                # Re-sort by Item ascending so groups appear in exact 1..N order
                if callable(sort_fn) and item_title:
                    sort_fn(item_title, True)

                # Step 4.3: Insert Top Document Block ("TÀI LIỆU") — 3 custom rows at index 1
                for _ in range(3):
                    rows_col.Add(1, True)
                _set_cell_value(get_com_item(rows_col, 1), name_col, MODIFY_BK_SECTION_DOCUMENTS)
                sections_inserted.append(MODIFY_BK_SECTION_DOCUMENTS)

                ref_model = _resolve_model_for_parts_list(sheet, parts_list, model_doc)
                asm_part_no = _read_prop(
                    ref_model,
                    PROPERTY_SET_DESIGN_TRACKING_NAME,
                    PROPERTY_SET_DESIGN_TRACKING_FMTID,
                    5,
                    "Part Number",
                )
                asm_subject = _read_prop(
                    ref_model,
                    PROPERTY_SET_SUMMARY_NAME,
                    PROPERTY_SET_SUMMARY_FMTID,
                    3,
                    "Subject",
                )
                bl_code = f"{asm_part_no}.BL" if asm_part_no else ""
                if bl_code:
                    _set_cell_value(get_com_item(rows_col, 3), part_no_col, bl_code)
                if asm_subject:
                    _set_cell_value(get_com_item(rows_col, 3), name_col, asm_subject)
                document_block_info = {
                    "header": MODIFY_BK_SECTION_DOCUMENTS,
                    "drawing_code": bl_code,
                    "subject": asm_subject,
                }

                # Step 4.4: Insert 3 custom rows (spacer + title + spacer) before each present group
                group_headers = (
                    ("assembly", MODIFY_BK_SECTION_ASSEMBLIES),
                    ("part", MODIFY_BK_SECTION_PARTS),
                    ("purchased", MODIFY_BK_SECTION_PURCHASED),
                )
                for grp_key, header_title in group_headers:
                    if group_counts[grp_key] == 0:
                        continue
                    # Locate first non-custom row matching grp_key after Row 3 (document block)
                    first_idx: int | None = None
                    row_total = int(getattr(rows_col, "Count", 0))
                    for r_idx in range(4, row_total + 1):
                        row = get_com_item(rows_col, r_idx)
                        if getattr(row, "Custom", False):
                            continue
                        code = _get_cell_value(row, part_no_col)
                        if _classify_part_number_group(code) == grp_key:
                            first_idx = r_idx
                            break
                    if first_idx is not None:
                        for _ in range(3):
                            rows_col.Add(first_idx, True)
                        _set_cell_value(get_com_item(rows_col, first_idx + 1), name_col, header_title)
                        sections_inserted.append(header_title)

                # Step 4.5: Clear Item & Quantity on rows 1..6 and every header/spacer row (empty Part Number)
                row_total = int(getattr(rows_col, "Count", 0))
                for r_idx in range(1, row_total + 1):
                    row = get_com_item(rows_col, r_idx)
                    pno = _get_cell_value(row, part_no_col)
                    if r_idx <= 6 or not pno or getattr(row, "Custom", False):
                        _set_cell_value(row, item_col, "")
                        _set_cell_value(row, qty_col, "")

                # Step 4.6: Save item overrides back to assembly BOM
                save_bom = getattr(parts_list, "SaveItemOverridesToBOM", None)
                if callable(save_bom):
                    save_bom()
                    bom_overrides_saved = True

        total_rows_after = int(getattr(rows_col, "Count", 0)) if rows_col is not None else 0

    _run_in_transaction(app, doc, "Format Parts List TCVN (MODIFY_BK)", _apply)

    return {
        "ok": True,
        "sheet": str(getattr(sheet, "Name", "") or ""),
        "parts_list_index": int(parts_list_index),
        "mode": layout_defaults["mode"],
        "table_direction": table_direction_name(table_dir_enum),
        "heading_placement": heading_placement_name(heading_enum),
        "text_style": text_style_name,
        "columns_formatted": columns_formatted,
        "position_mm": position_mm_applied,
        "modify_bk_applied": bool(apply_modify_bk_grouping),
        "group_counts": group_counts,
        "sections_inserted": sections_inserted,
        "document_block": document_block_info,
        "total_rows": total_rows_after,
        "bom_overrides_saved": bom_overrides_saved,
        "stv_source": stv_layouts["source"],
        "warnings": warnings,
    }


# ---------------------------------------------------------------------------
# 2. Assembly Drawing Helpers: Parts List Placement & Auto-Balloons
# ---------------------------------------------------------------------------


def _is_com_invalid_arg_error(exc: Exception) -> bool:
    """Return True if *exc* looks like COM E_INVALIDARG (-2147024809 / 0x80070057)."""
    msg = str(exc).lower()
    if "-2147024809" in msg or "0x80070057" in msg or "e_invalidarg" in msg or "parameter is incorrect" in msg:
        return True
    for arg in getattr(exc, "args", ()):
        if arg == -2147024809 or arg == 0x80070057:
            return True
    return False


def _prepare_model_bom_view(view: Any, level_enum: int | None = None) -> tuple[Any | None, bool | None]:
    """Ensure the referenced assembly BOM view is enabled outside any drawing transaction.

    Returns ``(referenced_model_doc, structured_first_level_only)`` without raising on mocks.
    """
    ref_desc = getattr(view, "ReferencedDocumentDescriptor", None)
    ref_doc = getattr(ref_desc, "ReferencedDocument", None) if ref_desc is not None else None
    comp_def = getattr(ref_doc, "ComponentDefinition", None) if ref_doc is not None else None
    bom = getattr(comp_def, "BOM", None) if comp_def is not None else None
    first_level_only: bool | None = None
    if bom is None:
        return ref_doc, first_level_only

    try:
        if level_enum == int(PartsListLevelEnum.kPartsOnly):
            if not bool(getattr(bom, "PartsOnlyViewEnabled", False)):
                bom.PartsOnlyViewEnabled = True
        else:
            if not bool(getattr(bom, "StructuredViewEnabled", False)):
                bom.StructuredViewEnabled = True
            raw_fl = getattr(bom, "StructuredViewFirstLevelOnly", None)
            if isinstance(raw_fl, bool):
                first_level_only = raw_fl
    except Exception:
        pass
    return ref_doc, first_level_only


def _invoke_parts_list_add(
    plist_col: Any,
    view: Any,
    pt_cm: Any,
    level_int: int,
    scheme_int: int,
    sections_int: int,
    wrap_left_bool: bool,
    *,
    ref_doc: Any = None,
    structured_first_level_only: bool | None = None,
) -> tuple[Any, int]:
    """Invoke ``Sheet.PartsLists.Add`` with Inventor 2021 TypeLib-verified plain-int COM arguments.

    On live Inventor 2021 (Major 25), passing optional ``NumberingScheme`` when ``Level`` is
    ``kStructured`` (46593) or when the assembly BOM view is already enabled can raise
    ``E_INVALIDARG (-2147024809)``. Similarly, passing ``kStructured`` (46593 = FirstLevel)
    when ``BOM.StructuredViewFirstLevelOnly`` is ``False`` (AllLevels) raises ``E_INVALIDARG``.
    """
    lvl = int(level_int)
    sch = int(scheme_int)
    sec = max(1, int(sections_int))
    wrap = bool(wrap_left_bool)

    # Align requested structured level if the assembly BOM explicitly reports AllLevels vs FirstLevel
    preferred_levels: list[int] = [lvl]
    if lvl == int(PartsListLevelEnum.kStructured):
        if structured_first_level_only is False:
            preferred_levels = [int(PartsListLevelEnum.kStructuredAllLevels), lvl]
        else:
            preferred_levels.append(int(PartsListLevelEnum.kStructuredAllLevels))
    elif lvl == int(PartsListLevelEnum.kStructuredAllLevels):
        if structured_first_level_only is True:
            preferred_levels = [int(PartsListLevelEnum.kStructured), lvl]
        else:
            preferred_levels.append(int(PartsListLevelEnum.kStructured))

    is_default_tail = (
        sec == 1
        and wrap is True
        and sch == int(NumberingSchemeEnum.kNumericNumbering)
    )

    attempts: list[tuple[tuple[Any, ...], int]] = []
    if is_default_tail:
        # Primary Inventor 2021 call: omit optional Variant NumberingScheme so COM uses native defaults
        for cand_lvl in preferred_levels:
            attempts.append(((view, pt_cm, int(cand_lvl)), int(cand_lvl)))
        attempts.append(((view, pt_cm), int(preferred_levels[0])))
        attempts.append(((view, pt_cm, int(PartsListLevelEnum.kPartsOnly)), int(PartsListLevelEnum.kPartsOnly)))
        # Full 6-arg TypeLib call (also supports strict Python mocks requiring all 6 positional args)
        attempts.append(((view, pt_cm, int(lvl), int(sch), int(sec), bool(wrap)), int(lvl)))
    else:
        attempts.append(((view, pt_cm, int(lvl), int(sch), int(sec), bool(wrap)), int(lvl)))
        for cand_lvl in preferred_levels:
            attempts.append(((view, pt_cm, int(cand_lvl)), int(cand_lvl)))
        attempts.append(((view, pt_cm), int(preferred_levels[0])))
        attempts.append(((view, pt_cm, int(PartsListLevelEnum.kPartsOnly), int(sch), int(sec), bool(wrap)), int(PartsListLevelEnum.kPartsOnly)))

    if ref_doc is not None:
        attempts.append(((ref_doc, pt_cm, int(preferred_levels[0])), int(preferred_levels[0])))

    last_exc: Exception | None = None
    for call_args, eff_level in attempts:
        try:
            plist = plist_col.Add(*call_args)
            if plist is not None:
                return plist, eff_level
        except TypeError as exc:
            last_exc = exc
            continue
        except Exception as exc:
            last_exc = exc
            if _is_com_invalid_arg_error(exc):
                continue
            raise

    assert last_exc is not None
    raise last_exc


def add_parts_list(
    app: Any,
    dwg_doc: Any,
    view_or_name: Any = None,
    *,
    sheet_name: str | None = None,
    position_mm: Sequence[float] | None = None,
    level: str | int = "structured",
    numbering_scheme: str | int = "numeric",
    number_of_sections: int = 1,
    wrap_left: bool = True,
    format_tcvn: bool = True,
    style_config: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Place a ``PartsList`` on a drawing sheet (``mm -> cm``) and optionally run ``format_parts_list_tcvn``.

    Executes ``Sheet.PartsLists.Add`` strictly OUTSIDE custom API transactions because Inventor 2021
    internally mutates the referenced assembly's BOMView enablement state during PartsList creation.
    """
    doc = _require_drawing_document(app, dwg_doc)
    sheet = _resolve_sheet(doc, sheet_name=sheet_name)
    view = _resolve_view(sheet, view_or_name)

    if isinstance(level, int) and not isinstance(level, bool):
        level_enum = int(level)
    else:
        lkey = str(level or "structured").strip().lower()
        if lkey not in _PARTS_LIST_LEVEL_MAP:
            raise ValueError(
                f"Unsupported parts list level '{level}'. Expected structured, parts_only, or structured_all_levels."
            )
        level_enum = int(_PARTS_LIST_LEVEL_MAP[lkey])

    if isinstance(numbering_scheme, int) and not isinstance(numbering_scheme, bool):
        scheme_enum = int(numbering_scheme)
    else:
        skey = str(numbering_scheme or "numeric").strip().lower()
        scheme_enum = int(_NUMBERING_SCHEME_MAP.get(skey, int(NumberingSchemeEnum.kNumericNumbering)))

    stv_layouts = load_stv_parts_list_layouts()
    mode_key = _detect_sheet_bom_mode(sheet, None, style_config)
    layout_defaults = stv_layouts[mode_key]

    if position_mm is not None:
        px_mm, py_mm = float(position_mm[0]), float(position_mm[1])
    else:
        px_mm, py_mm = _compute_default_parts_list_position_mm(
            sheet, mode_key, float(layout_defaults["total_width_mm"])
        )
    if not (math.isfinite(px_mm) and math.isfinite(py_mm)):
        raise ValueError(f"PartsList position_mm must be finite coordinates; got ({px_mm}, {py_mm}).")

    pt_cm = _create_point2d_mm(app, px_mm, py_mm)  # mm -> Inventor internal cm (mm / 10.0)
    plist_col = getattr(sheet, "PartsLists", None)
    if plist_col is None:
        raise RuntimeError("Sheet.PartsLists is unavailable.")

    # Pre-align referenced assembly BOM view and create PartsList OUTSIDE custom transactions
    ref_doc, structured_first_level_only = _prepare_model_bom_view(view, level_enum)
    _plist, effective_level_enum = _invoke_parts_list_add(
        plist_col,
        view,
        pt_cm,
        int(level_enum),
        int(scheme_enum),
        int(number_of_sections),
        bool(wrap_left),
        ref_doc=ref_doc,
        structured_first_level_only=structured_first_level_only,
    )
    added_index = max(1, int(getattr(plist_col, "Count", 1)))

    format_report: dict[str, Any] | None = None
    if format_tcvn:
        format_report = format_parts_list_tcvn(
            app,
            doc,
            sheet_name=str(getattr(sheet, "Name", "") or ""),
            parts_list_index=added_index,
            style_config=style_config,
            reposition=(position_mm is None),
        )

    return {
        "ok": True,
        "sheet": str(getattr(sheet, "Name", "") or ""),
        "view": str(getattr(view, "Name", "") or ""),
        "parts_list_index": added_index,
        "level": parts_list_level_name(effective_level_enum),
        "level_enum": int(effective_level_enum),
        "numbering_scheme_enum": int(scheme_enum),
        "position_mm": [round(px_mm, 4), round(py_mm, 4)],
        "position_cm": [round(mm_to_cm(px_mm), 6), round(mm_to_cm(py_mm), 6)],
        "tcvn_format": format_report,
    }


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

    Handles late-bound Inventor 2021 (Major 25) ``view.DrawingCurves([ModelObject])`` methods,
    live COM ``CDispatch`` collection proxies (where ``callable()`` is True due to ``__call__``),
    and property-style collection or list mocks in unit tests.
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


def _extract_curve_attach_point_cm(curve: Any, app: Any) -> Any | None:
    """Return a sheet-space ``Point2d`` (in cm) lying on *curve* suitable for ``CreateGeometryIntent``."""
    mid = getattr(curve, "MidPoint", None)
    if mid is not None and hasattr(mid, "X") and hasattr(mid, "Y"):
        return mid

    segments = getattr(curve, "Segments", None)
    if segments is not None:
        try:
            if int(getattr(segments, "Count", 0) or 0) > 0:
                for _sidx, seg in iter_com_collection(segments):
                    if getattr(seg, "Visible", True) is False or bool(getattr(seg, "HiddenLine", False)):
                        continue
                    for attr in ("StartPoint", "EndPoint"):
                        spt = getattr(seg, attr, None)
                        if spt is not None and hasattr(spt, "X") and hasattr(spt, "Y"):
                            return spt
                    seg_geom = getattr(seg, "Geometry", None)
                    if seg_geom is not None:
                        for attr in ("MidPoint", "StartPoint", "EndPoint"):
                            gpt = getattr(seg_geom, attr, None)
                            if gpt is not None and hasattr(gpt, "X") and hasattr(gpt, "Y"):
                                return gpt
        except Exception:
            pass

    for attr in ("StartPoint", "EndPoint"):
        pt = getattr(curve, attr, None)
        if pt is not None and hasattr(pt, "X") and hasattr(pt, "Y"):
            return pt

    # Circles / ellipses have MidPoint=None and StartPoint=None in Inventor 2021; sample Evaluator2D
    eval2d = getattr(curve, "Evaluator2D", None)
    tg = getattr(app, "TransientGeometry", None)
    if eval2d is not None and tg is not None:
        try:
            get_ext = getattr(eval2d, "GetParamExtents", None)
            get_pt = getattr(eval2d, "GetPointAtParam", None)
            if callable(get_ext) and callable(get_pt):
                ext = None
                for ext_args in ((0.0, 0.0), ()):
                    try:
                        cand = get_ext(*ext_args)
                        if isinstance(cand, (tuple, list)) and len(cand) >= 2:
                            ext = cand
                            break
                    except Exception:
                        continue
                if isinstance(ext, (tuple, list)) and len(ext) >= 2:
                    t_mid = 0.5 * (float(ext[0]) + float(ext[1]))
                    coords = None
                    for pt_args in (([t_mid], []), ([t_mid],)):
                        try:
                            cand_pt = get_pt(*pt_args)
                            if isinstance(cand_pt, (tuple, list)):
                                if len(cand_pt) >= 2 and all(isinstance(v, (int, float)) for v in cand_pt[:2]):
                                    coords = cand_pt[:2]
                                    break
                                for sub in reversed(cand_pt):
                                    if isinstance(sub, (tuple, list)) and len(sub) >= 2 and all(
                                        isinstance(v, (int, float)) for v in sub[:2]
                                    ):
                                        coords = sub[:2]
                                        break
                                if coords is not None:
                                    break
                        except Exception:
                            continue
                    if coords is not None:
                        return tg.CreatePoint2d(float(coords[0]), float(coords[1]))
        except Exception:
            pass

    center = getattr(curve, "CenterPoint", None)
    if center is not None and hasattr(center, "X") and hasattr(center, "Y"):
        return center
    return None


def _create_curve_geometry_intent(sheet: Any, curve: Any, attach_pt_cm: Any | None) -> Any | None:
    """Bind a ``GeometryIntent`` to *curve* using ``sheet.CreateGeometryIntent(curve, attach_pt_cm)``."""
    create_intent = getattr(sheet, "CreateGeometryIntent", None)
    if not callable(create_intent):
        return None
    if attach_pt_cm is not None:
        try:
            intent = create_intent(curve, attach_pt_cm)
            if intent is not None:
                return intent
        except Exception:
            pass
    try:
        intent = create_intent(curve)
        if intent is not None:
            return intent
    except Exception:
        pass
    try:
        return create_intent(curve, int(PointIntentEnum.kMidPointIntent))
    except Exception:
        return None


def _resolve_visible_curve_for_target(
    view: Any,
    app: Any,
    *,
    curve_override: Any = None,
    occurrence: Any = None,
    component_name: str | None = None,
    target_point_mm: Sequence[float] | None = None,
) -> tuple[Any | None, Any | None]:
    """Resolve a visible ``(DrawingCurve, attach_pt_cm)`` for a target occurrence, component, or point."""
    if curve_override is not None:
        pt_cm = _extract_curve_attach_point_cm(curve_override, app)
        return curve_override, pt_cm

    if occurrence is not None:
        for _idx, curve in _iter_view_drawing_curves(view, model_obj=occurrence):
            if _is_visible_drawing_curve(curve):
                pt_cm = _extract_curve_attach_point_cm(curve, app)
                if pt_cm is not None:
                    return curve, pt_cm

    all_curves = _iter_view_drawing_curves(view)
    if not all_curves:
        return None, None

    comp_want = str(component_name or "").strip().lower()
    if comp_want:
        fallback_hidden: tuple[Any | None, Any | None] = (None, None)
        for _idx, curve in all_curves:
            model_geom = getattr(curve, "ModelGeometry", None)
            occ = getattr(model_geom, "ContainingOccurrence", None) if model_geom is not None else None
            occ_name = str(getattr(occ, "Name", "") or "").strip().lower()
            if occ_name != comp_want:
                continue
            pt_cm = _extract_curve_attach_point_cm(curve, app)
            if pt_cm is None:
                continue
            if _is_visible_drawing_curve(curve):
                return curve, pt_cm
            if fallback_hidden[0] is None:
                fallback_hidden = (curve, pt_cm)
        if fallback_hidden[0] is not None:
            return fallback_hidden

    if target_point_mm is not None:
        tx_cm = mm_to_cm(float(target_point_mm[0]))
        ty_cm = mm_to_cm(float(target_point_mm[1]))
        best_vis: tuple[float, Any, Any] | None = None
        best_any: tuple[float, Any, Any] | None = None
        for _idx, curve in all_curves:
            pt_cm = _extract_curve_attach_point_cm(curve, app)
            if pt_cm is None:
                continue
            try:
                dist = math.hypot(float(pt_cm.X) - tx_cm, float(pt_cm.Y) - ty_cm)
            except Exception:
                continue
            if _is_visible_drawing_curve(curve):
                if best_vis is None or dist < best_vis[0]:
                    best_vis = (dist, curve, pt_cm)
            if best_any is None or dist < best_any[0]:
                best_any = (dist, curve, pt_cm)
        chosen = best_vis or best_any
        if chosen is not None:
            return chosen[1], chosen[2]

    return None, None


def _add_balloon_with_leader_points(
    transient_objects: Any,
    balloons_col: Any,
    btype_enum: int,
    *,
    attach_intent: Any | None,
    attach_pt_cm: Any,
    balloon_pt_cm: Any,
) -> Any:
    """Call ``Sheet.Balloons.Add`` with ``GeometryIntent`` as the first entry in ``LeaderPoints``.

    On live Inventor 2021, BOM-linked ``Sheet.Balloons.Add`` expects the ``GeometryIntent`` bound
    to a visible ``DrawingCurve`` as the first entry of ``LeaderPoints`` followed by the balloon
    placement ``Point2d``. Falls back to ``[balloon_pt_cm, attach_intent]`` if a host build or
    test mock requires reversed ordering.
    """
    pts = transient_objects.CreateObjectCollection()
    if attach_intent is not None:
        pts.Add(attach_intent)
        pts.Add(balloon_pt_cm)
    else:
        pts.Add(balloon_pt_cm)
        pts.Add(attach_pt_cm)

    try:
        balloon = balloons_col.Add(pts)
    except Exception:
        if attach_intent is not None:
            pts_alt = transient_objects.CreateObjectCollection()
            pts_alt.Add(balloon_pt_cm)
            pts_alt.Add(attach_intent)
            balloon = balloons_col.Add(pts_alt)
        else:
            raise

    set_bt = getattr(balloon, "SetBalloonType", None)
    if callable(set_bt):
        try:
            set_bt(int(btype_enum))
        except Exception:
            pass
    return balloon


def add_auto_balloons(
    app: Any,
    dwg_doc: Any,
    view_or_name: Any = None,
    *,
    sheet_name: str | None = None,
    balloon_type: str | int = "linear",
    placement_side: str = "right",
    offset_mm: float = 15.0,
    spacing_mm: float = 10.0,
    targets: Sequence[Mapping[str, Any]] | None = None,
    max_balloons: int = 40,
) -> dict[str, Any]:
    """Place aligned assembly balloons around a view per STV ``C09 §5`` (all ``mm -> cm``).

    When ``targets`` is omitted, enumerates unique visible component ``DrawingCurve`` objects on
    ``view``, binds each via ``sheet.CreateGeometryIntent(curve, attach_pt_cm)`` as the first entry
    of ``LeaderPoints``, and aligns balloons outside the view boundary so leaders do not cross.
    """
    doc = _require_drawing_document(app, dwg_doc)
    sheet = _resolve_sheet(doc, sheet_name=sheet_name)
    view = _resolve_view(sheet, view_or_name)

    if isinstance(balloon_type, int) and not isinstance(balloon_type, bool):
        btype_enum = int(balloon_type)
    else:
        bkey = str(balloon_type or "linear").strip().lower()
        if bkey not in _BALLOON_TYPE_MAP:
            raise ValueError(
                f"Unsupported balloon_type '{balloon_type}'. Expected one of: {sorted(_BALLOON_TYPE_MAP)}."
            )
        btype_enum = int(_BALLOON_TYPE_MAP[bkey])

    side_key = str(placement_side or "right").strip().lower()
    if side_key not in _BALLOON_DIRECTION_MAP:
        raise ValueError("placement_side must be 'top', 'bottom', 'left', or 'right'.")

    transient_objects = getattr(app, "TransientObjects", None)
    tg = getattr(app, "TransientGeometry", None)
    if transient_objects is None or tg is None:
        raise RuntimeError("Inventor Application.TransientObjects and TransientGeometry are required.")

    # Ensure model BOM view is enabled outside any drawing transaction before Balloons.Add
    _prepare_model_bom_view(view)

    # Compute view bounding box in mm
    v_left_mm = cm_to_mm(float(getattr(view, "Left", 0.0) or 0.0))
    v_top_mm = cm_to_mm(float(getattr(view, "Top", 0.0) or 0.0))
    v_w_mm = cm_to_mm(float(getattr(view, "Width", 6.0) or 6.0))
    v_h_mm = cm_to_mm(float(getattr(view, "Height", 6.0) or 6.0))
    v_right_mm = v_left_mm + v_w_mm
    v_bottom_mm = v_top_mm - v_h_mm

    balloons_created: list[dict[str, Any]] = []
    warnings: list[str] = []

    def _apply() -> None:
        balloons_col = getattr(sheet, "Balloons", None)
        if balloons_col is None:
            raise RuntimeError("Sheet.Balloons is unavailable.")

        if targets is not None:
            work_items = list(targets)
            for idx, item in enumerate(work_items):
                t_pt = item.get("target_point_mm") or item.get("point_mm")
                b_pt = item.get("balloon_point_mm") or item.get("position_mm")
                if not t_pt or not b_pt:
                    raise ValueError(f"targets[{idx}] requires 'target_point_mm' and 'balloon_point_mm'.")
                balloon_pt_cm = _create_point2d_mm(app, float(b_pt[0]), float(b_pt[1]))  # mm -> cm
                explicit_target_cm = _create_point2d_mm(app, float(t_pt[0]), float(t_pt[1]))  # mm -> cm

                curve, curve_pt_cm = _resolve_visible_curve_for_target(
                    view,
                    app,
                    curve_override=item.get("curve"),
                    occurrence=item.get("occurrence"),
                    component_name=item.get("component"),
                    target_point_mm=t_pt,
                )
                attach_pt_cm = curve_pt_cm if curve_pt_cm is not None else explicit_target_cm
                attached_intent = (
                    _create_curve_geometry_intent(sheet, curve, attach_pt_cm)
                    if curve is not None
                    else None
                )

                balloon = _add_balloon_with_leader_points(
                    transient_objects,
                    balloons_col,
                    btype_enum,
                    attach_intent=attached_intent,
                    attach_pt_cm=attach_pt_cm,
                    balloon_pt_cm=balloon_pt_cm,
                )
                item_no = _read_balloon_item_number(balloon)
                balloons_created.append(
                    {
                        "index": idx + 1,
                        "item_number": item_no,
                        "balloon_point_mm": [round(float(b_pt[0]), 4), round(float(b_pt[1]), 4)],
                        "target_point_mm": [round(float(t_pt[0]), 4), round(float(t_pt[1]), 4)],
                        "attached_to_curve": attached_intent is not None,
                        "balloon_type": balloon_type_name(btype_enum),
                    }
                )
            return

        # Automatic discovery from unique visible component curves in view
        all_curves = _iter_view_drawing_curves(view)
        if not all_curves:
            warnings.append(f"View '{getattr(view, 'Name', '')}' has no DrawingCurves to balloon.")
            return

        visible_by_comp: dict[str, tuple[float, float, Any, Any, str]] = {}
        hidden_by_comp: dict[str, tuple[float, float, Any, Any, str]] = {}
        fallback_non_occ: list[tuple[float, float, Any, Any, str]] = []

        for c_idx, curve in all_curves:
            model_geom = getattr(curve, "ModelGeometry", None)
            occ = getattr(model_geom, "ContainingOccurrence", None) if model_geom is not None else None
            comp_key = str(getattr(occ, "Name", "") or f"curve_{c_idx}")

            if occ is not None and comp_key in visible_by_comp:
                continue

            attach_pt_cm = _extract_curve_attach_point_cm(curve, app)
            if attach_pt_cm is None:
                continue
            cx_mm = cm_to_mm(float(attach_pt_cm.X))
            cy_mm = cm_to_mm(float(attach_pt_cm.Y))
            entry = (cx_mm, cy_mm, curve, attach_pt_cm, comp_key)
            is_vis = _is_visible_drawing_curve(curve)

            if occ is None:
                if is_vis:
                    fallback_non_occ.append(entry)
                continue

            if is_vis:
                visible_by_comp[comp_key] = entry
            elif comp_key not in hidden_by_comp:
                hidden_by_comp[comp_key] = entry

        # Prefer visible occurrence-bound curves; fall back to hidden occurrence curves, then non-occ curves
        candidates: list[tuple[float, float, Any, Any, str]] = []
        selected_keys: set[str] = set()
        for comp_key, entry in visible_by_comp.items():
            candidates.append(entry)
            selected_keys.add(comp_key)
        for comp_key, entry in hidden_by_comp.items():
            if comp_key not in selected_keys:
                candidates.append(entry)
                selected_keys.add(comp_key)
        if not candidates:
            candidates.extend(fallback_non_occ)

        candidates = candidates[: int(max_balloons)]

        # Sort candidates along alignment axis so leaders stay parallel and do not cross (STV C09 §5)
        if side_key in ("right", "left"):
            candidates.sort(key=lambda item: item[1], reverse=True)
        else:
            candidates.sort(key=lambda item: item[0])

        for idx, (cx_mm, cy_mm, curve, attach_pt_cm, comp_key) in enumerate(candidates):
            if side_key == "right":
                bx_mm = v_right_mm + float(offset_mm)
                by_mm = v_top_mm - idx * float(spacing_mm)
            elif side_key == "left":
                bx_mm = v_left_mm - float(offset_mm)
                by_mm = v_top_mm - idx * float(spacing_mm)
            elif side_key == "top":
                bx_mm = v_left_mm + idx * float(spacing_mm)
                by_mm = v_top_mm + float(offset_mm)
            else:
                bx_mm = v_left_mm + idx * float(spacing_mm)
                by_mm = v_bottom_mm - float(offset_mm)

            balloon_pt_cm = _create_point2d_mm(app, bx_mm, by_mm)  # mm -> cm
            attached_intent = _create_curve_geometry_intent(sheet, curve, attach_pt_cm)

            try:
                balloon = _add_balloon_with_leader_points(
                    transient_objects,
                    balloons_col,
                    btype_enum,
                    attach_intent=attached_intent,
                    attach_pt_cm=attach_pt_cm,
                    balloon_pt_cm=balloon_pt_cm,
                )
                balloons_created.append(
                    {
                        "index": idx + 1,
                        "component": comp_key,
                        "item_number": _read_balloon_item_number(balloon),
                        "balloon_point_mm": [round(bx_mm, 4), round(by_mm, 4)],
                        "target_point_mm": [round(cx_mm, 4), round(cy_mm, 4)],
                        "attached_to_curve": attached_intent is not None,
                        "balloon_type": balloon_type_name(btype_enum),
                    }
                )
            except Exception as exc:
                warnings.append(f"Skipped balloon for '{comp_key}': {exc}")

    _run_in_transaction(app, doc, "Add Auto Balloons", _apply)

    return {
        "ok": True,
        "sheet": str(getattr(sheet, "Name", "") or ""),
        "view": str(getattr(view, "Name", "") or ""),
        "balloon_count": len(balloons_created),
        "balloon_type": balloon_type_name(btype_enum),
        "placement_side": side_key,
        "balloons": balloons_created,
        "stv_clause": "C09 §5 (TCVN 3826 / ISO 6433)",
        "warnings": warnings,
    }


def _read_balloon_item_number(balloon: Any) -> str:
    bvs = getattr(balloon, "BalloonValueSets", None)
    if bvs is not None and int(getattr(bvs, "Count", 0)) > 0:
        first = get_com_item(bvs, 1)
        return str(getattr(first, "ItemNumber", None) or getattr(first, "Value", "") or "").strip()
    return ""


# ---------------------------------------------------------------------------
# 3. Multi-Format Release Package Orchestrator (`build_drawing_package`)
# ---------------------------------------------------------------------------


def build_drawing_package(
    app: Any,
    spec_or_doc: Any,
    output_dir: str | Path,
    *,
    basename: str | None = None,
    export_pdf: bool = True,
    export_dxf: bool = False,
    export_dwg: bool = False,
    run_review: bool = True,
    format_parts_list: bool = True,
    parts_list_style_config: Mapping[str, Any] | None = None,
    overwrite: bool = True,
    workspace_root: str | Path | None = None,
) -> dict[str, Any]:
    """Build a complete TCVN 2D release package (.idw, .pdf, optional .dxf/.dwg, review, manifest).

    Accepts either a declarative ``DrawingSpec`` (dict, JSON file path, or ``DrawingSpec``
    instance) OR a live Inventor ``DrawingDocument`` COM object. All outputs are strictly
    confined inside ``CAD-Workspace\\Inventor``.
    """
    resolved_dir = ensure_inside_cad_workspace(Path(output_dir), workspace_root=workspace_root)
    resolved_dir.mkdir(parents=True, exist_ok=True)

    is_spec = isinstance(spec_or_doc, (DrawingSpec, Mapping, str, Path))
    spec_dict: dict[str, Any] | None = None
    generation_report: dict[str, Any] | None = None
    dwg_doc: Any = None
    warnings: list[str] = []

    if is_spec:
        if isinstance(spec_or_doc, DrawingSpec):
            spec_payload = spec_or_doc.to_dict()
        elif isinstance(spec_or_doc, (str, Path)):
            spec_path = Path(spec_or_doc).expanduser().resolve()
            spec_payload = json.loads(spec_path.read_text(encoding="utf-8-sig"))
        else:
            spec_payload = dict(spec_or_doc)

        spec_dict = dict(spec_payload)
        derived_base = basename or Path(str(spec_dict.get("source_model") or "drawing")).stem or "drawing"
        idw_path = resolved_dir / f"{derived_base}.idw"

        # Inject package output path into spec outputs for .idw save (we control PDF/DXF/DWG below)
        outputs_cfg = dict(spec_dict.get("outputs") or {})
        outputs_cfg["save_idw"] = True
        outputs_cfg["idw_path"] = str(idw_path)
        outputs_cfg["export_pdf"] = False
        outputs_cfg["overwrite"] = bool(overwrite)
        spec_dict["outputs"] = outputs_cfg

        generation_report = generate_drawing_from_spec(
            app,
            spec_dict,
            dry_run=False,
            workspace_root=workspace_root,
        )
        if not generation_report.get("ok"):
            manifest = {
                "ok": False,
                "status": "blocked",
                "stage": generation_report.get("stage", "generation"),
                "generated_at": datetime.now(timezone.utc).isoformat(),
                "output_dir": str(resolved_dir),
                "basename": derived_base,
                "generation": generation_report,
                "artifacts": {},
                "manual_review_required": True,
            }
            manifest_path = resolved_dir / "drawing_package_manifest.json"
            manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
            manifest["manifest_path"] = str(manifest_path)
            return manifest

        dwg_doc = getattr(app, "ActiveDocument", None)
        resolved_base = derived_base
    else:
        dwg_doc = _require_drawing_document(app, spec_or_doc)
        display_name = str(getattr(dwg_doc, "DisplayName", "") or "drawing").strip()
        resolved_base = basename or Path(display_name).stem or "drawing"
        idw_path = resolved_dir / f"{resolved_base}.idw"

    # Format Parts List(s) via MODIFY_BK port if present on active sheet
    parts_list_report: dict[str, Any] | None = None
    if format_parts_list and dwg_doc is not None:
        sheet = _resolve_sheet(dwg_doc)
        plists = getattr(sheet, "PartsLists", None)
        if plists is not None and int(getattr(plists, "Count", 0)) > 0:
            parts_list_report = format_parts_list_tcvn(
                app,
                dwg_doc,
                sheet_name=str(getattr(sheet, "Name", "") or ""),
                parts_list_index=1,
                style_config=parts_list_style_config,
            )
            warnings.extend(parts_list_report.get("warnings", []))

    # Update & save native .idw
    artifacts: dict[str, Any] = {}
    if dwg_doc is not None:
        update2 = getattr(dwg_doc, "Update2", None)
        if callable(update2):
            try:
                update2(True)
            except Exception:
                pass
        idw_res = save_drawing(
            app,
            dwg_doc,
            idw_path,
            overwrite=overwrite,
            workspace_root=workspace_root,
        )
        artifacts["idw"] = {
            "path": idw_res.get("output_path", str(idw_path)),
            "ok": bool(idw_res.get("ok")),
            "size_bytes": idw_res.get("size_bytes", 0),
            "sha256": idw_res.get("sha256"),
        }

    # Export PDF (reusing inv_export.export_via_translator + _set_nvm_option)
    pdf_path: Path | None = None
    if export_pdf and dwg_doc is not None:
        target_pdf = resolved_dir / f"{resolved_base}.pdf"
        pdf_res = export_drawing_pdf(
            app,
            dwg_doc,
            target_pdf,
            overwrite=overwrite,
            workspace_root=workspace_root,
        )
        artifacts["pdf"] = {
            "path": pdf_res.get("output_path", str(target_pdf)),
            "ok": bool(pdf_res.get("ok")),
            "size_bytes": pdf_res.get("size_bytes", 0),
            "sha256": pdf_res.get("sha256"),
            **({"error": pdf_res["error"]} if pdf_res.get("error") else {}),
        }
        if pdf_res.get("ok"):
            pdf_path = Path(pdf_res["output_path"])

    # Optional DXF export via verified DXF Translator Add-in (_set_nvm_option safe)
    if export_dxf and dwg_doc is not None:
        target_dxf = resolved_dir / f"{resolved_base}.dxf"
        dxf_res = export_via_translator(
            app,
            dwg_doc,
            target_dxf,
            DXF_TRANSLATOR_CLSID,
            options_dict={},
            format_name="DXF",
            overwrite=overwrite,
            workspace_root=workspace_root,
        )
        artifacts["dxf"] = {
            "path": dxf_res.get("output_path", str(target_dxf)),
            "ok": bool(dxf_res.get("ok")),
            "size_bytes": dxf_res.get("size_bytes", 0),
            "sha256": dxf_res.get("sha256"),
            **({"error": dxf_res["error"]} if dxf_res.get("error") else {}),
            **({"capability_gap": dxf_res["capability_gap"]} if dxf_res.get("capability_gap") else {}),
        }

    # Optional DWG export via verified DWG Translator Add-in (_set_nvm_option safe)
    if export_dwg and dwg_doc is not None:
        target_dwg = resolved_dir / f"{resolved_base}.dwg"
        dwg_res = export_via_translator(
            app,
            dwg_doc,
            target_dwg,
            DWG_TRANSLATOR_CLSID,
            options_dict={},
            format_name="DWG",
            overwrite=overwrite,
            workspace_root=workspace_root,
        )
        artifacts["dwg"] = {
            "path": dwg_res.get("output_path", str(target_dwg)),
            "ok": bool(dwg_res.get("ok")),
            "size_bytes": dwg_res.get("size_bytes", 0),
            "sha256": dwg_res.get("sha256"),
            **({"error": dwg_res["error"]} if dwg_res.get("error") else {}),
            **({"capability_gap": dwg_res["capability_gap"]} if dwg_res.get("capability_gap") else {}),
        }

    # Automated 2D Drawing QA & STV C10 Pre-Release Gate
    review_report: dict[str, Any] | None = None
    if run_review and dwg_doc is not None:
        try:
            from inv_drawing_review import review_drawing
        except ImportError:
            from .inv_drawing_review import review_drawing  # type: ignore[no-redef]

        review_report = review_drawing(
            app,
            dwg_doc,
            pdf_path=pdf_path,
            spec=spec_dict,
            output_dir=resolved_dir,
            basename=resolved_base,
            workspace_root=workspace_root,
        )
        if review_report.get("report_path"):
            rp = Path(review_report["report_path"])
            artifacts["review_report"] = {
                "path": str(rp),
                "ok": rp.is_file(),
                "size_bytes": rp.stat().st_size if rp.is_file() else 0,
                "sha256": _sha256_file(rp),
            }

    exports_ok = all(
        bool(item.get("ok"))
        for key, item in artifacts.items()
        if key in {"idw", "pdf", "dxf", "dwg"}
    )
    review_status = review_report.get("status") if review_report else "not_run"
    if not exports_ok or review_status == "blocked":
        overall_status = "blocked"
    elif review_status == "warn":
        overall_status = "warn"
    else:
        overall_status = "pass"

    manifest = {
        "ok": overall_status != "blocked",
        "status": overall_status,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "output_dir": str(resolved_dir),
        "basename": resolved_base,
        "artifacts": artifacts,
        "generation": generation_report,
        "parts_list_formatting": parts_list_report,
        "review": review_report,
        "warnings": list(dict.fromkeys(warnings)),
        "manual_review_required": overall_status != "pass",
    }

    manifest_path = resolved_dir / "drawing_package_manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    manifest["manifest_path"] = str(manifest_path)
    return manifest
