"""TCVN / STV v1.1.0 2D Drawing Specification, Read-Only Standards Adapter, and First-Angle Layout Engine.

Provides full functional parity with SolidWorks ``drawing_spec.py`` adapted for Autodesk
Inventor 2021-2027 (Major 25-31), the company master template ``TTCN-Arial - Inventor 2021.idw``,
and strict STV Mechanical Standard v1.1.0 compliance:

- ZERO hardcoded copies of standard numerical tables from ``standards/``:
  * Paper sizes (A0..A4), border margins, and title-block dimensions are parsed read-only
    from ``standards/references/C_trinh-bay-ban-ve/C01_kho-giay-khung-ban-ve-khung-ten.md``.
  * Preferred (ISO 5455 1-2-5) and extended (TCVN 3-74) drawing scale series are parsed
    read-only from ``standards/references/C_trinh-bay-ban-ve/C02_ti-le-net-ve-chu-viet.md``.
  * General tolerance standard (TCVN 2263-1:2007-mk per STV A05 company HSTK mandate) and TCVN note
    phrases are parsed read-only from ``standards/references/A_dung-sai/A05_dung-sai-chung.md``.
  * Quantitative fit, GD&T, thread, and design calculation lookups invoke
    ``standards/scripts/*.py --json`` with ``-B`` / ``PYTHONDONTWRITEBYTECODE=1`` so the
    ``standards/`` git submodule remains untouched.
- External coordinates and dimensions are strictly in millimeters (``mm``) and degrees (``deg``).
  Internal Inventor COM ``cm`` conversions occur exclusively at the COM boundary in ``inv_drawing.py``.
- Priority order per STV Mechanical Standard:
  company template (``TTCN-Arial - Inventor 2021.idw``) -> functional requirement ->
  STV Mechanical Standard v1.1.0 -> Autodesk Inventor defaults.
"""

from __future__ import annotations

import json
import math
import os
import re
import subprocess
import sys
import unicodedata
from dataclasses import asdict, dataclass, field
from fractions import Fraction
from functools import lru_cache
from pathlib import Path
from typing import Any, Mapping, Sequence

try:
    from inv_enums import (
        DrawingSheetSizeEnum,
        DrawingViewStyleEnum,
        PageOrientationTypeEnum,
        ViewOrientationTypeEnum,
    )
except ImportError:
    from .inv_enums import (  # type: ignore[no-redef]
        DrawingSheetSizeEnum,
        DrawingViewStyleEnum,
        PageOrientationTypeEnum,
        ViewOrientationTypeEnum,
    )


SCHEMA_VERSION = "1.0"
DOCUMENT_TYPES: frozenset[str] = frozenset({"part", "assembly", "sheet_metal"})
STANDARDS: frozenset[str] = frozenset({"TCVN", "ISO"})
PROJECTIONS: frozenset[str] = frozenset({"first_angle", "third_angle"})
ORIENTATIONS: frozenset[str] = frozenset({"portrait", "landscape"})
MODEL_UP_AXES: frozenset[str] = frozenset({"Y", "Z"})

# Company master template identifiers (verbatim from references/company_template_vba_spec.md)
MASTER_DRAWING_TEMPLATE_NAME = "TTCN-Arial - Inventor 2021.idw"
ACTIVE_STANDARD_NAME = "TCVN"
ACTIVE_BORDER_NAME = "KV"
DEFAULT_DIMENSION_STYLE_NAME = "TCVN"
DEFAULT_YCKT_TEXT_STYLE = "TCVN 2.5 (YCKT)"
DEFAULT_NOTE_TEXT_STYLE = "TCVN 2.5"
DEFAULT_YCKT_HEADING = "YÊU CẦU KỸ THUẬT:"

TCVN_TEXT_STYLES: tuple[str, ...] = (
    "TCVN 2",
    "TCVN 2.5",
    "TCVN 2.5 (YCKT)",
    "TCVN 3.5",
    "TCVN 3.5 (ID)",
    "TCVN 4.5",
    "TCVN 5",
)

# 5 pre-configured sheets & TitleBlock pairs in TTCN-Arial - Inventor 2021.idw
SHEET_PRESETS: dict[str, dict[str, Any]] = {
    "BVCT": {
        "preset": "BVCT",
        "role": "part",
        "builtin_sheet_name": "BVCT-A4:5",
        "sheet_name_prefixes": ("BVCT",),
        "default_paper_size": "A4",
        "default_orientation": "portrait",
        "border": "KV",
        "primary_title_block": "KTM",
        "continuation_title_block": "KTM 2",
        "aliases": ("bvct", "part", "detail", "ban_ve_chi_tiet", "ktm"),
    },
    "Ban ve lap": {
        "preset": "Ban ve lap",
        "role": "assembly",
        "builtin_sheet_name": "Ban ve lap-A3:3",
        "sheet_name_prefixes": ("Ban ve lap",),
        "default_paper_size": "A3",
        "default_orientation": "landscape",
        "border": "KV",
        "primary_title_block": "KTM BL",
        "continuation_title_block": "KTM BL 2",
        "aliases": ("ban_ve_lap", "assembly", "asm", "bl", "ktm_bl"),
    },
    "Bang ke": {
        "preset": "Bang ke",
        "role": "bom",
        "builtin_sheet_name": "Bang ke:2",
        "sheet_name_prefixes": ("Bang ke",),
        "default_paper_size": "A4",
        "default_orientation": "portrait",
        "border": "KV",
        "primary_title_block": "KTM BK",
        "continuation_title_block": "KTM BK 2",
        "aliases": ("bang_ke", "bom", "parts_list", "bk", "ktm_bk"),
    },
    "Danh ke": {
        "preset": "Danh ke",
        "role": "index",
        "builtin_sheet_name": "Danh ke:1",
        "sheet_name_prefixes": ("Danh ke",),
        "default_paper_size": "A3",
        "default_orientation": "landscape",
        "border": "KV",
        "primary_title_block": "Danh muc bang ke DK",
        "continuation_title_block": "Danh muc bang ke DK 2",
        "aliases": ("danh_ke", "index", "dk", "danh_muc_bang_ke"),
    },
    "Ban ve so do nguyen ly": {
        "preset": "Ban ve so do nguyen ly",
        "role": "schematic",
        "builtin_sheet_name": "Ban ve nguyen ly-A3:4",
        "sheet_name_prefixes": ("Ban ve nguyen ly", "Ban ve so do nguyen ly"),
        "default_paper_size": "A3",
        "default_orientation": "landscape",
        "border": "KV",
        "primary_title_block": "Ban ve nguyen ly BS",
        "continuation_title_block": "Ban ve nguyen ly BS 2",
        "aliases": (
            "ban_ve_so_do_nguyen_ly",
            "ban_ve_nguyen_ly",
            "schematic",
            "principle",
            "bs",
        ),
    },
}

SHEET_SIZE_ENUM_BY_NAME: dict[str, int] = {
    "A0": int(DrawingSheetSizeEnum.kA0DrawingSheetSize),
    "A1": int(DrawingSheetSizeEnum.kA1DrawingSheetSize),
    "A2": int(DrawingSheetSizeEnum.kA2DrawingSheetSize),
    "A3": int(DrawingSheetSizeEnum.kA3DrawingSheetSize),
    "A4": int(DrawingSheetSizeEnum.kA4DrawingSheetSize),
}

ORIENTATION_ENUM_BY_NAME: dict[str, int] = {
    "landscape": int(PageOrientationTypeEnum.kLandscapePageOrientation),
    "portrait": int(PageOrientationTypeEnum.kPortraitPageOrientation),
}

VIEW_STYLE_ENUM_BY_NAME: dict[str, int] = {
    "hidden_line": int(DrawingViewStyleEnum.kHiddenLineDrawingViewStyle),
    "hidden_line_removed": int(DrawingViewStyleEnum.kHiddenLineRemovedDrawingViewStyle),
    "shaded": int(DrawingViewStyleEnum.kShadedDrawingViewStyle),
    "from_base": int(DrawingViewStyleEnum.kFromBaseDrawingViewStyle),
    "shaded_hidden_line": int(DrawingViewStyleEnum.kShadedHiddenLineDrawingViewStyle),
}

# Disallowed general-tolerance codes replaced by mandatory company HSTK note per STV A05
FORBIDDEN_STANDARD_CODES: tuple[str, ...] = (
    "ISO 2768-MK",
)

_STV_ALLOWED_SCRIPTS: dict[str, str] = {
    "fit_lookup": "fit_lookup.py",
    "geom_tol": "geom_tol.py",
    "thread_tol": "thread_tol.py",
    "design_calc": "design_calc.py",
}


# ---------------------------------------------------------------------------
# Read-Only STV Mechanical Standard v1.1.0 Adapter (ZERO Hardcoded Tables)
# ---------------------------------------------------------------------------


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


def get_standards_root() -> Path:
    """Return the read-only STV Mechanical Standard submodule root directory."""
    return _repo_root() / "standards"


def _normalize_token(raw: str) -> str:
    text = str(raw or "").strip()
    if not text:
        return ""
    text = text.replace("đ", "d").replace("Đ", "D")
    decomposed = unicodedata.normalize("NFKD", text)
    ascii_only = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return re.sub(r"[^a-z0-9]+", "_", ascii_only.lower()).strip("_")


def _build_sheet_preset_lookup() -> dict[str, str]:
    lookup: dict[str, str] = {}
    for canonical, info in SHEET_PRESETS.items():
        tokens = {
            _normalize_token(canonical),
            _normalize_token(info["builtin_sheet_name"]),
            _normalize_token(info["primary_title_block"]),
            *(_normalize_token(a) for a in info.get("aliases", ())),
        }
        for tok in tokens:
            if tok:
                lookup[tok] = canonical
    return lookup


_SHEET_PRESET_LOOKUP: dict[str, str] = _build_sheet_preset_lookup()


def normalize_sheet_preset(preset: str | None, *, document_type: str = "part") -> str:
    """Normalize a sheet preset name or alias into one of the 5 company template presets."""
    if preset is None or not str(preset).strip() or str(preset).strip().lower() == "auto":
        doc_key = str(document_type or "part").strip().lower()
        return "Ban ve lap" if doc_key == "assembly" else "BVCT"
    token = _normalize_token(str(preset))
    if token in _SHEET_PRESET_LOOKUP:
        return _SHEET_PRESET_LOOKUP[token]
    valid = ", ".join(SHEET_PRESETS.keys())
    raise ValueError(f"Unknown sheet_preset '{preset}'. Expected one of: {valid}.")


@lru_cache(maxsize=1)
def load_stv_version() -> str:
    """Read STV Mechanical Standard version directly from ``standards/VERSION``."""
    version_path = get_standards_root() / "VERSION"
    if not version_path.is_file():
        raise FileNotFoundError(f"STV Mechanical Standard VERSION file missing: {version_path}")
    return version_path.read_text(encoding="utf-8").strip()


@lru_cache(maxsize=1)
def load_stv_site_config() -> dict[str, Any]:
    """Read optional machine-local config ``standards/config/site.local.json`` (read-only).

    Ignores placeholder strings wrapped in ``<...>`` from ``site.example.json``.
    """
    cfg_dir = get_standards_root() / "config"
    local_path = cfg_dir / "site.local.json"
    example_path = cfg_dir / "site.example.json"
    source_path = local_path if local_path.is_file() else example_path
    if not source_path.is_file():
        return {"source": None, "is_local": False, "inventor": {}}

    raw = json.loads(source_path.read_text(encoding="utf-8"))

    def _strip_placeholders(obj: Any) -> Any:
        if isinstance(obj, dict):
            cleaned: dict[str, Any] = {}
            for key, val in obj.items():
                if str(key).startswith("_"):
                    continue
                stripped = _strip_placeholders(val)
                if stripped is not None:
                    cleaned[key] = stripped
            return cleaned
        if isinstance(obj, str):
            text = obj.strip()
            if not text or ("<" in text and ">" in text):
                return None
            return text
        return obj

    cleaned_cfg = _strip_placeholders(raw)
    return {
        "source": str(source_path),
        "is_local": source_path == local_path,
        "inventor": cleaned_cfg.get("inventor") or {},
    }


@lru_cache(maxsize=1)
def load_stv_paper_formats() -> dict[str, Any]:
    """Parse paper sizes (A0..A4), margins, and title block size read-only from STV C01.

    Source of truth: ``standards/references/C_trinh-bay-ban-ve/C01_kho-giay-khung-ban-ve-khung-ten.md``.
    """
    c01_path = (
        get_standards_root()
        / "references"
        / "C_trinh-bay-ban-ve"
        / "C01_kho-giay-khung-ban-ve-khung-ten.md"
    )
    if not c01_path.is_file():
        raise FileNotFoundError(f"STV C01 reference missing: {c01_path}")
    text = c01_path.read_text(encoding="utf-8")

    # Section 1.1: | **A0** | 841 × 1189 | 44 | 16 |
    formats: dict[str, dict[str, Any]] = {}
    row_re = re.compile(
        r"\|\s*\*\*(A[0-4])\*\*\s*\|\s*(\d+(?:[.,]\d+)?)\s*[×xX]\s*(\d+(?:[.,]\d+)?)\s*\|"
    )
    for match in row_re.finditer(text):
        size_key = match.group(1).upper()
        d1 = float(match.group(2).replace(",", "."))
        d2 = float(match.group(3).replace(",", "."))
        short_mm, long_mm = (min(d1, d2), max(d1, d2))
        default_orient = "portrait" if size_key == "A4" else "landscape"
        formats[size_key] = {
            "paper_size": size_key,
            "short_mm": short_mm,
            "long_mm": long_mm,
            "default_orientation": default_orient,
            "sheet_size_enum": SHEET_SIZE_ENUM_BY_NAME[size_key],
            "source": "standards/references/C_trinh-bay-ban-ve/C01_kho-giay-khung-ban-ve-khung-ten.md",
        }

    if len(formats) < 5:
        raise RuntimeError(f"Failed to parse A0..A4 paper table from STV C01: {c01_path}")

    # Section 2: | **TCVN 3821-83** (...) | **20 mm** | **5 mm** | ...
    margin_match = re.search(
        r"\*\*TCVN 3821-83\*\*[^|]*\|\s*\*\*(\d+(?:[.,]\d+)?)\s*mm\*\*\s*\|\s*\*\*(\d+(?:[.,]\d+)?)\s*mm\*\*",
        text,
    )
    if margin_match is None:
        raise RuntimeError(f"Failed to parse TCVN 3821-83 margins from STV C01: {c01_path}")
    left_margin_mm = float(margin_match.group(1).replace(",", "."))
    other_margin_mm = float(margin_match.group(2).replace(",", "."))

    # Section 4: **Kích thước tổng: 185 × 55 mm**
    tb_match = re.search(
        r"(\d+(?:[.,]\d+)?)\s*[×xX]\s*(\d+(?:[.,]\d+)?)\s*mm",
        text[text.find("## 4.") :] if "## 4." in text else text,
    )
    if tb_match is None:
        raise RuntimeError(f"Failed to parse TCVN 3821-83 title block size from STV C01: {c01_path}")
    tb_width_mm = float(tb_match.group(1).replace(",", "."))
    tb_height_mm = float(tb_match.group(2).replace(",", "."))

    return {
        "source": str(c01_path),
        "formats": formats,
        "margins_mm": {
            "left": left_margin_mm,
            "right": other_margin_mm,
            "top": other_margin_mm,
            "bottom": other_margin_mm,
        },
        "title_block_mm": {
            "width": tb_width_mm,
            "height": tb_height_mm,
        },
    }


def _parse_ratio_tokens(block: str) -> list[dict[str, Any]]:
    token_re = re.compile(r"(?<![A-Za-z0-9])(\d+(?:[.,]\d+)?)\s*:\s*(\d+(?:[.,]\d+)?)(?![A-Za-z0-9])")
    items: list[dict[str, Any]] = []
    seen_vals: set[float] = set()
    for match in token_re.finditer(block):
        num_str = match.group(1).replace(",", ".")
        den_str = match.group(2).replace(",", ".")
        num = float(num_str)
        den = float(den_str)
        if num <= 0 or den <= 0:
            continue
        val = num / den
        rounded_key = round(val, 10)
        if rounded_key in seen_vals:
            continue
        seen_vals.add(rounded_key)
        # Canonical ratio display string (dot for machine readability; comma form also exposed)
        clean_num = str(int(num)) if num.is_integer() else num_str
        clean_den = str(int(den)) if den.is_integer() else den_str
        label = f"{clean_num}:{clean_den}"
        label_tcvn = label.replace(".", ",")
        items.append(
            {
                "value": val,
                "label": label,
                "label_tcvn": label_tcvn,
                "numerator": num,
                "denominator": den,
            }
        )
    items.sort(key=lambda item: item["value"], reverse=True)
    return items


@lru_cache(maxsize=1)
def load_stv_drawing_scales() -> dict[str, Any]:
    """Parse preferred (ISO 5455) and extended (TCVN 3-74) scale lists read-only from STV C02.

    Source of truth: ``standards/references/C_trinh-bay-ban-ve/C02_ti-le-net-ve-chu-viet.md``.
    """
    c02_path = (
        get_standards_root()
        / "references"
        / "C_trinh-bay-ban-ve"
        / "C02_ti-le-net-ve-chu-viet.md"
    )
    if not c02_path.is_file():
        raise FileNotFoundError(f"STV C02 reference missing: {c02_path}")
    text = c02_path.read_text(encoding="utf-8")

    iso_marker = "**ISO 5455"
    tcvn_marker = "**TCVN 3-74"
    sec12_marker = "### 1.2"

    tcvn_start = text.find(tcvn_marker)
    iso_start = text.find(iso_marker)
    sec12_start = text.find(sec12_marker)
    if tcvn_start < 0 or iso_start < 0 or sec12_start < 0:
        raise RuntimeError(f"Failed to locate scale sections in STV C02: {c02_path}")

    tcvn_block = "\n".join(
        line for line in text[tcvn_start:iso_start].splitlines() if line.lstrip().startswith("|")
    )
    iso_block = "\n".join(
        line for line in text[iso_start:sec12_start].splitlines() if line.lstrip().startswith("|")
    )

    preferred = _parse_ratio_tokens(iso_block)
    tcvn_all = _parse_ratio_tokens(tcvn_block + "\n" + iso_block)

    if not preferred or not tcvn_all:
        raise RuntimeError(f"Parsed empty scale series from STV C02: {c02_path}")

    return {
        "source": str(c02_path),
        "preferred": preferred,
        "extended_tcvn": tcvn_all,
    }


@lru_cache(maxsize=1)
def load_stv_general_tolerance_defaults() -> dict[str, Any]:
    """Parse general tolerance rules & standard note phrases read-only from STV A05.

    Source of truth: ``standards/references/A_dung-sai/A05_dung-sai-chung.md``.
    Defaults exclusively to ``TCVN 2263-1:2007-mk`` per mandatory company HSTK policy.
    """
    a05_path = (
        get_standards_root()
        / "references"
        / "A_dung-sai"
        / "A05_dung-sai-chung.md"
    )
    if not a05_path.is_file():
        raise FileNotFoundError(f"STV A05 reference missing: {a05_path}")
    text = a05_path.read_text(encoding="utf-8")

    # Section 5 note templates inside backticks
    sec5_start = text.find("## 5.")
    sec6_start = text.find("## 6.")
    sec5 = text[sec5_start:sec6_start] if sec5_start >= 0 else text
    phrases = re.findall(r"`([^`]+)`", sec5)

    default_note = next(
        (p for p in phrases if "TCVN 2263-1:2007-mk" in p),
        None,
    )
    weld_note = next(
        (p for p in phrases if "ISO 2768-cL" in p),
        None,
    )
    it_note = next(
        (p for p in phrases if "IT14" in p),
        None,
    )
    if default_note is None:
        raise RuntimeError(f"Failed to parse TCVN 2263-1:2007-mk phrase from STV A05: {a05_path}")

    # Extract reference linear classes (f, m, c, v) and geometric classes (H, K, L)
    linear_classes = tuple(
        dict.fromkeys(re.findall(r"\|\s*\*\*([fmcv])\*\*\s*\|", text))
    )
    geom_classes = tuple(
        dict.fromkeys(re.findall(r"\|\s*\*\*([HKL])\*\*\s*\|", text))
    )

    return {
        "source": str(a05_path),
        "default_code": "TCVN 2263-1:2007-mk",
        "default_note": default_note,
        "weld_note": weld_note,
        "it_alternative_note": it_note,
        "linear_classes": linear_classes,
        "geometric_classes": geom_classes,
    }


def query_stv_script(
    script_name: str,
    *args: str,
    timeout_seconds: int = 15,
) -> dict[str, Any]:
    """Invoke a read-only STV Mechanical Standard script with ``--json`` and ``-B`` (no bytecode).

    Keeps ``standards/`` completely clean by forcing ``PYTHONDONTWRITEBYTECODE=1`` and UTF-8 I/O.
    """
    key = str(script_name or "").strip().lower().removesuffix(".py")
    if key not in _STV_ALLOWED_SCRIPTS:
        raise ValueError(
            f"Unsupported STV script '{script_name}'. Allowed: {sorted(_STV_ALLOWED_SCRIPTS)}."
        )
    script_path = get_standards_root() / "scripts" / _STV_ALLOWED_SCRIPTS[key]
    if not script_path.is_file():
        raise FileNotFoundError(f"STV script missing: {script_path}")

    cmd = [sys.executable, "-B", "-X", "utf8", str(script_path), *(str(a) for a in args), "--json"]
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONDONTWRITEBYTECODE"] = "1"

    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=timeout_seconds,
        env=env,
        check=False,
    )
    stdout = (proc.stdout or "").strip()
    stderr = (proc.stderr or "").strip()
    if not stdout:
        return {
            "ok": False,
            "script": key,
            "returncode": proc.returncode,
            "error": stderr or f"STV script '{key}' produced empty output.",
        }
    try:
        payload = json.loads(stdout.splitlines()[-1])
    except json.JSONDecodeError as exc:
        return {
            "ok": False,
            "script": key,
            "returncode": proc.returncode,
            "error": f"Invalid JSON from STV script '{key}': {exc}",
            "raw_stdout": stdout,
        }
    return {
        "ok": proc.returncode == 0 and "error" not in payload,
        "script": key,
        "returncode": proc.returncode,
        "data": payload,
    }


def format_tcvn_decimal(value: float, decimals: int | None = None) -> str:
    """Format a number using the TCVN comma decimal separator (STV A01 §6.1)."""
    num = float(value)
    if decimals is None:
        formatted = f"{num:g}"
    else:
        formatted = f"{num:.{int(decimals)}f}".rstrip("0").rstrip(".")
        if formatted in {"", "-0"}:
            formatted = "0"
    return formatted.replace(".", ",")


# ---------------------------------------------------------------------------
# Scale Parsing, Selection, and Y-Up Orientation Mapping
# ---------------------------------------------------------------------------


def parse_scale(scale_value: float | int | str) -> float:
    """Parse a positive drawing scale from float or ratio string (e.g. '1:2', '1:2,5', '2:1')."""
    if isinstance(scale_value, bool):
        raise ValueError("Drawing scale cannot be boolean.")
    if isinstance(scale_value, (int, float)):
        val = float(scale_value)
    elif isinstance(scale_value, str):
        text = scale_value.strip().replace(",", ".")
        if not text:
            raise ValueError("Drawing scale string cannot be empty.")
        if ":" in text:
            parts = text.split(":", 1)
            num = float(parts[0].strip())
            den = float(parts[1].strip())
            if den <= 0:
                raise ValueError(f"Drawing scale denominator must be > 0; got '{scale_value}'.")
            val = num / den
        else:
            val = float(text)
    else:
        raise ValueError(f"Unsupported scale type: {type(scale_value).__name__}")

    if not math.isfinite(val) or val <= 0:
        raise ValueError(f"Drawing scale must be a finite positive number; got {scale_value!r}.")
    return val


def format_scale_string(scale_value: float | int | str, *, comma_decimal: bool = False) -> str:
    """Format a numeric drawing scale into canonical ratio text (e.g. '1:2', '2:1', '1:2.5')."""
    val = parse_scale(scale_value)
    stv_scales = load_stv_drawing_scales()["extended_tcvn"]
    for item in stv_scales:
        if math.isclose(val, item["value"], rel_tol=1e-6, abs_tol=1e-9):
            return item["label_tcvn"] if comma_decimal else item["label"]

    ratio = Fraction(val).limit_denominator(1000)
    text = f"{ratio.numerator}:{ratio.denominator}"
    return text.replace(".", ",") if comma_decimal else text


def select_standard_scale(
    max_fit_scale: float,
    *,
    allow_extended: bool = False,
) -> dict[str, Any]:
    """Select the largest STV C02 standard scale <= ``max_fit_scale``."""
    limit = float(max_fit_scale)
    if not math.isfinite(limit) or limit <= 0:
        raise ValueError(f"max_fit_scale must be finite and positive; got {max_fit_scale!r}.")

    scale_catalog = load_stv_drawing_scales()
    series_key = "extended_tcvn" if allow_extended else "preferred"
    candidates = scale_catalog[series_key]

    chosen = next(
        (item for item in candidates if item["value"] <= limit + 1e-12),
        candidates[-1],
    )
    return {
        "scale": float(chosen["value"]),
        "label": str(chosen["label"]),
        "label_tcvn": str(chosen["label_tcvn"]),
        "series": series_key,
        "max_fit_scale": limit,
        "source": scale_catalog["source"],
    }


def resolve_base_view_orientation(
    logical_view: str = "front",
    *,
    model_up_axis: str = "Y",
) -> dict[str, Any]:
    """Map a logical view name to Inventor ``ViewOrientationTypeEnum`` honoring Inventor Y-up coords.

    In Autodesk Inventor's default **Y-up** coordinate system:
    - ``XY`` plane is Front (``+X`` right, ``+Y`` up, viewer along ``-Z`` -> ``kFrontViewOrientation``).
    - ``XZ`` plane is Top (``+X`` right, ``-Z`` up, viewer along ``-Y`` -> ``kTopViewOrientation``).
    - ``YZ`` plane is Right/Left (``kRightViewOrientation`` / ``kLeftViewOrientation``).

    When a part was authored in **Z-up** coordinates (``model_up_axis='Z'``):
    - Logical Front (``XZ`` plane with ``+Z`` pointing up on the drawing sheet) maps to
      ``kBottomViewOrientation`` (looking from ``-Y`` toward ``+Y``, where right=``+X``, up=``+Z``).
    - Logical Top (looking down onto ``XY`` plane) maps to ``kFrontViewOrientation``.
    """
    up_axis = str(model_up_axis or "Y").strip().upper()
    if up_axis not in MODEL_UP_AXES:
        raise ValueError(f"model_up_axis must be 'Y' or 'Z'; got {model_up_axis!r}.")

    key = _normalize_token(logical_view or "front")
    alias_map = {
        "front": "front",
        "main": "front",
        "base": "front",
        "top": "top",
        "plan": "top",
        "bottom": "bottom",
        "left": "left",
        "right": "right",
        "back": "back",
        "rear": "back",
        "iso": "iso_top_right",
        "isometric": "iso_top_right",
        "iso_top_right": "iso_top_right",
        "iso_top_left": "iso_top_left",
        "iso_bottom_right": "iso_bottom_right",
        "iso_bottom_left": "iso_bottom_left",
        "default": "front",
    }
    canonical = alias_map.get(key)
    if canonical is None:
        raise ValueError(
            f"Unsupported logical view orientation '{logical_view}'. "
            "Expected front, top, bottom, left, right, back, or iso_top_right/left."
        )

    if up_axis == "Y":
        table: dict[str, tuple[int, str, str, str]] = {
            "front": (int(ViewOrientationTypeEnum.kFrontViewOrientation), "X", "Y", "Z"),
            "back": (int(ViewOrientationTypeEnum.kBackViewOrientation), "X", "Y", "Z"),
            "top": (int(ViewOrientationTypeEnum.kTopViewOrientation), "X", "Z", "Y"),
            "bottom": (int(ViewOrientationTypeEnum.kBottomViewOrientation), "X", "Z", "Y"),
            "right": (int(ViewOrientationTypeEnum.kRightViewOrientation), "Z", "Y", "X"),
            "left": (int(ViewOrientationTypeEnum.kLeftViewOrientation), "Z", "Y", "X"),
            "iso_top_right": (int(ViewOrientationTypeEnum.kIsoTopRightViewOrientation), "X", "Y", "Z"),
            "iso_top_left": (int(ViewOrientationTypeEnum.kIsoTopLeftViewOrientation), "X", "Y", "Z"),
            "iso_bottom_right": (int(ViewOrientationTypeEnum.kIsoBottomRightViewOrientation), "X", "Y", "Z"),
            "iso_bottom_left": (int(ViewOrientationTypeEnum.kIsoBottomLeftViewOrientation), "X", "Y", "Z"),
        }
    else:
        # Z-up model imported/built with +Z as vertical height
        table = {
            "front": (int(ViewOrientationTypeEnum.kBottomViewOrientation), "X", "Z", "Y"),
            "back": (int(ViewOrientationTypeEnum.kTopViewOrientation), "X", "Z", "Y"),
            "top": (int(ViewOrientationTypeEnum.kFrontViewOrientation), "X", "Y", "Z"),
            "bottom": (int(ViewOrientationTypeEnum.kBackViewOrientation), "X", "Y", "Z"),
            "right": (int(ViewOrientationTypeEnum.kRightViewOrientation), "Y", "Z", "X"),
            "left": (int(ViewOrientationTypeEnum.kLeftViewOrientation), "Y", "Z", "X"),
            "iso_top_right": (int(ViewOrientationTypeEnum.kIsoTopRightViewOrientation), "X", "Z", "Y"),
            "iso_top_left": (int(ViewOrientationTypeEnum.kIsoTopLeftViewOrientation), "X", "Z", "Y"),
            "iso_bottom_right": (int(ViewOrientationTypeEnum.kIsoBottomRightViewOrientation), "X", "Z", "Y"),
            "iso_bottom_left": (int(ViewOrientationTypeEnum.kIsoBottomLeftViewOrientation), "X", "Z", "Y"),
        }

    enum_val, w_axis, h_axis, d_axis = table[canonical]
    return {
        "logical_view": canonical,
        "model_up_axis": up_axis,
        "orientation_enum": enum_val,
        "width_axis": w_axis,
        "height_axis": h_axis,
        "depth_axis": d_axis,
    }


def resolve_view_style_enum(view_style: str | int | None, *, default: str = "hidden_line_removed") -> int:
    """Resolve a view display style name or integer into ``DrawingViewStyleEnum``."""
    if view_style is None:
        return VIEW_STYLE_ENUM_BY_NAME[default]
    if isinstance(view_style, int) and not isinstance(view_style, bool):
        return int(view_style)
    key = _normalize_token(str(view_style))
    aliases = {
        "hidden_line": "hidden_line",
        "hidden": "hidden_line",
        "hidden_line_removed": "hidden_line_removed",
        "no_hidden": "hidden_line_removed",
        "removed": "hidden_line_removed",
        "shaded": "shaded",
        "from_base": "from_base",
        "inherit": "from_base",
        "shaded_hidden_line": "shaded_hidden_line",
    }
    canonical = aliases.get(key)
    if canonical is None:
        raise ValueError(
            f"Unsupported view_style '{view_style}'. Expected one of: {sorted(VIEW_STYLE_ENUM_BY_NAME)}."
        )
    return VIEW_STYLE_ENUM_BY_NAME[canonical]


# ---------------------------------------------------------------------------
# Dataclasses: Declarative Drawing Specification
# ---------------------------------------------------------------------------


@dataclass
class ViewSpec:
    """Declarative specification for a single drawing view (base, projected, section, detail)."""

    kind: str = "base"  # base | projected | section | detail | isometric
    name: str = ""
    orientation: str = "front"
    parent_view: str = "front"
    position_mm: tuple[float, float] | None = None
    scale: float | str | None = None
    view_style: str = "from_base"
    show_label: bool = False
    label: str = ""
    # Section view parameters (all mm)
    cut_start_mm: tuple[float, float] | None = None
    cut_end_mm: tuple[float, float] | None = None
    full_depth: bool = True
    section_depth_mm: float | None = None
    reverse_direction: bool = False
    aligned: bool = True
    # Detail view parameters (all mm)
    circular_fence: bool = True
    fence_center_mm: tuple[float, float] | None = None
    fence_radius_mm: float | None = None
    fence_corner_two_mm: tuple[float, float] | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class AnnotationSpec:
    """Declarative specification for drawing centermarks, centerlines, dimensions, and hole notes."""

    centermarks: bool = True
    centerlines: bool = True
    retrieve_dimensions: bool = True
    arrange_dimensions: bool = True
    hole_thread_notes: bool = True
    required_dimensions: list[dict[str, Any]] = field(default_factory=list)
    hole_note_offset_mm: tuple[float, float] = (12.0, 12.0)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class TechnicalRequirementsSpec:
    """Declarative specification for Technical Requirements (YCKT) general notes."""

    enabled: bool = True
    heading: str = DEFAULT_YCKT_HEADING
    text_style: str = DEFAULT_YCKT_TEXT_STYLE
    general_tolerance: str = "TCVN 2263-1:2007-mk"
    lines: list[str] = field(default_factory=list)
    position_mm: tuple[float, float] | None = None
    box_width_mm: float | None = None

    def render_lines(self) -> list[str]:
        """Build numbered Vietnamese TCVN YCKT lines defaulting to STV A05 general tolerance."""
        stv_tol = load_stv_general_tolerance_defaults()
        tol_code = str(self.general_tolerance or stv_tol["default_code"]).strip()

        raw_lines = [str(line).strip() for line in (self.lines or []) if str(line).strip()]
        has_tol_line = any(
            ("tcvn 2263" in line.lower())
            or ("dung sai các kích thước còn lại" in line.lower())
            or ("iso 2768" in line.lower())
            or ("dung sai chung" in line.lower())
            or ("it14" in line.lower())
            for line in raw_lines
        )

        body: list[str] = []
        if not has_tol_line and tol_code:
            tol_low = tol_code.lower()
            if tol_low in {"tcvn 2263-1:2007-mk", "tcvn 2263-1-mk", "tcvn 2263-1"}:
                body.append(stv_tol["default_note"])
            elif tol_low == "iso 2768-cl" and stv_tol.get("weld_note"):
                body.append(stv_tol["weld_note"])
            else:
                body.append(f"Dung sai các kích thước còn lại cấp 12 theo {tol_code}.")
        body.extend(raw_lines)

        numbered: list[str] = []
        if self.heading and self.heading.strip():
            numbered.append(self.heading.strip())
        for idx, line in enumerate(body, start=1):
            if re.match(r"^\d+\.\s+", line):
                numbered.append(line)
            else:
                numbered.append(f"{idx}. {line}")
        return numbered

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class OutputSpec:
    """Declarative specification for .idw and .pdf drawing delivery artifacts."""

    idw_path: str | None = None
    pdf_path: str | None = None
    save_idw: bool = True
    export_pdf: bool = True
    pdf_all_black: bool = False
    pdf_remove_line_weights: bool = False
    pdf_vector_resolution: int = 400
    pdf_sheet_range: str = "all"
    overwrite: bool = True

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class DrawingSpec:
    """Complete JSON-serializable specification for automated TCVN 2D Inventor drawing creation."""

    source_model: str
    schema_version: str = SCHEMA_VERSION
    document_type: str = "part"
    standard: str = ACTIVE_STANDARD_NAME
    projection: str = "first_angle"
    template_path: str | None = None
    sheet_preset: str = "BVCT"
    paper_size: str | None = None
    orientation: str | None = None
    prune_unused_sheets: bool = True
    auto_name_sheet: bool = True
    model_up_axis: str = "Y"
    base_view_orientation: str = "front"
    side_view: str = "left"  # 'left' (placed right of Front in First-Angle) or 'right' (placed left)
    include_top: bool = True
    include_side: bool = True
    include_isometric: bool = False
    model_size_mm: tuple[float, float, float] | None = None
    scale: float | str | None = None
    allow_extended_tcvn_scales: bool = False
    view_style: str = "hidden_line_removed"
    gap_mm: float = 20.0
    dimension_margin_mm: float = 15.0
    views: dict[str, Any] = field(default_factory=dict)
    sections: list[ViewSpec] = field(default_factory=list)
    details: list[ViewSpec] = field(default_factory=list)
    annotations: AnnotationSpec = field(default_factory=AnnotationSpec)
    technical_requirements: TechnicalRequirementsSpec = field(default_factory=TechnicalRequirementsSpec)
    title_block_metadata: dict[str, Any] = field(default_factory=dict)
    outputs: OutputSpec = field(default_factory=OutputSpec)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> DrawingSpec:
        """Build a normalized ``DrawingSpec`` from snake_case or SolidWorks camelCase dicts."""
        data = dict(payload)

        source_model = str(data.get("source_model") or data.get("sourceModel") or "").strip()
        schema_version = str(data.get("schema_version") or data.get("schemaVersion") or SCHEMA_VERSION)
        doc_type = str(data.get("document_type") or data.get("documentType") or "part").strip().lower()
        standard = str(data.get("standard") or ACTIVE_STANDARD_NAME).strip().upper()
        projection = str(data.get("projection") or "first_angle").strip().lower()
        template_path = data.get("template_path") or data.get("templatePath")

        raw_preset = data.get("sheet_preset") or data.get("sheetPreset")
        sheet_preset = normalize_sheet_preset(raw_preset, document_type=doc_type)
        preset_info = SHEET_PRESETS[sheet_preset]

        raw_paper = data.get("paper_size") or data.get("paperSize")
        paper_size = str(raw_paper).strip().upper() if raw_paper else preset_info["default_paper_size"]

        raw_orient = data.get("orientation")
        if raw_orient:
            orientation = str(raw_orient).strip().lower()
        else:
            c01_formats = load_stv_paper_formats()["formats"]
            orientation = (
                c01_formats[paper_size]["default_orientation"]
                if paper_size in c01_formats
                else preset_info["default_orientation"]
            )

        raw_size = data.get("model_size_mm") or data.get("modelSizeMm")
        model_size_mm: tuple[float, float, float] | None = None
        if isinstance(raw_size, (list, tuple)) and len(raw_size) == 3:
            model_size_mm = (float(raw_size[0]), float(raw_size[1]), float(raw_size[2]))

        views_raw = dict(data.get("views") or {})
        include_top = bool(data["include_top"]) if "include_top" in data else (
            ("top" in views_raw) if views_raw else True
        )
        if "side_view" in data:
            side_view = str(data["side_view"]).strip().lower()
        elif "left" in views_raw:
            side_view = "left"
        elif "right" in views_raw:
            side_view = "right"
        else:
            side_view = "left"

        include_side = bool(data["include_side"]) if "include_side" in data else (
            ("left" in views_raw or "right" in views_raw) if views_raw else True
        )
        include_isometric = bool(data["include_isometric"]) if "include_isometric" in data else (
            bool(views_raw.get("isometric"))
        )

        # Sections & Details from top-level or nested under views
        raw_sections = list(data.get("sections") or views_raw.get("sections") or [])
        sections: list[ViewSpec] = []
        for idx, item in enumerate(raw_sections):
            if isinstance(item, ViewSpec):
                sections.append(item)
            elif isinstance(item, Mapping):
                sections.append(
                    ViewSpec(
                        kind="section",
                        name=str(item.get("name") or f"Section_{idx + 1}"),
                        parent_view=str(item.get("parent_view") or item.get("parentView") or "front"),
                        position_mm=_as_point2(item.get("position_mm") or item.get("positionMm")),
                        scale=item.get("scale"),
                        view_style=str(item.get("view_style") or item.get("viewStyle") or "from_base"),
                        show_label=bool(item.get("show_label", item.get("showLabel", True))),
                        label=str(item.get("label") or chr(ord("A") + idx)),
                        cut_start_mm=_as_point2(item.get("cut_start_mm") or item.get("cutStartMm")),
                        cut_end_mm=_as_point2(item.get("cut_end_mm") or item.get("cutEndMm")),
                        full_depth=bool(item.get("full_depth", item.get("fullDepth", True))),
                        section_depth_mm=(
                            float(item["section_depth_mm"])
                            if item.get("section_depth_mm") is not None
                            else (
                                float(item["sectionDepthMm"])
                                if item.get("sectionDepthMm") is not None
                                else None
                            )
                        ),
                        reverse_direction=bool(
                            item.get("reverse_direction", item.get("reverseDirection", False))
                        ),
                        aligned=bool(item.get("aligned", True)),
                    )
                )

        raw_details = list(data.get("details") or views_raw.get("details") or [])
        details: list[ViewSpec] = []
        for idx, item in enumerate(raw_details):
            if isinstance(item, ViewSpec):
                details.append(item)
            elif isinstance(item, Mapping):
                details.append(
                    ViewSpec(
                        kind="detail",
                        name=str(item.get("name") or f"Detail_{idx + 1}"),
                        parent_view=str(item.get("parent_view") or item.get("parentView") or "front"),
                        position_mm=_as_point2(item.get("position_mm") or item.get("positionMm")),
                        scale=item.get("scale", 2.0),
                        view_style=str(item.get("view_style") or item.get("viewStyle") or "from_base"),
                        show_label=bool(item.get("show_label", item.get("showLabel", True))),
                        label=str(item.get("label") or chr(ord("B") + idx)),
                        circular_fence=bool(item.get("circular_fence", item.get("circularFence", True))),
                        fence_center_mm=_as_point2(item.get("fence_center_mm") or item.get("fenceCenterMm")),
                        fence_radius_mm=(
                            float(item["fence_radius_mm"])
                            if item.get("fence_radius_mm") is not None
                            else (
                                float(item["fenceRadiusMm"])
                                if item.get("fenceRadiusMm") is not None
                                else None
                            )
                        ),
                        fence_corner_two_mm=_as_point2(
                            item.get("fence_corner_two_mm") or item.get("fenceCornerTwoMm")
                        ),
                    )
                )

        ann_raw = data.get("annotations")
        if isinstance(ann_raw, AnnotationSpec):
            annotations = ann_raw
        else:
            ann_dict = dict(ann_raw or {})
            offset_raw = ann_dict.get("hole_note_offset_mm") or (12.0, 12.0)
            annotations = AnnotationSpec(
                centermarks=bool(ann_dict.get("centermarks", True)),
                centerlines=bool(ann_dict.get("centerlines", True)),
                retrieve_dimensions=bool(
                    ann_dict.get(
                        "retrieve_dimensions",
                        data.get("insertModelDimensions", True),
                    )
                ),
                arrange_dimensions=bool(ann_dict.get("arrange_dimensions", True)),
                hole_thread_notes=bool(ann_dict.get("hole_thread_notes", True)),
                required_dimensions=list(
                    ann_dict.get("required_dimensions")
                    or data.get("requiredDimensions")
                    or []
                ),
                hole_note_offset_mm=(float(offset_raw[0]), float(offset_raw[1])),
            )

        yckt_raw = data.get("technical_requirements") or data.get("technicalRequirements")
        if isinstance(yckt_raw, TechnicalRequirementsSpec):
            tech_req = yckt_raw
        else:
            yckt_dict = dict(yckt_raw or {})
            extra_notes = list(yckt_dict.get("lines") or data.get("notes") or [])
            tech_req = TechnicalRequirementsSpec(
                enabled=bool(yckt_dict.get("enabled", True)),
                heading=str(yckt_dict.get("heading", DEFAULT_YCKT_HEADING)),
                text_style=str(
                    yckt_dict.get("text_style")
                    or yckt_dict.get("textStyle")
                    or DEFAULT_YCKT_TEXT_STYLE
                ),
                general_tolerance=str(
                    yckt_dict.get("general_tolerance")
                    or yckt_dict.get("generalTolerance")
                    or load_stv_general_tolerance_defaults()["default_code"]
                ),
                lines=[str(line) for line in extra_notes],
                position_mm=_as_point2(yckt_dict.get("position_mm") or yckt_dict.get("positionMm")),
                box_width_mm=(
                    float(yckt_dict["box_width_mm"])
                    if yckt_dict.get("box_width_mm") is not None
                    else None
                ),
            )

        out_raw = data.get("outputs")
        if isinstance(out_raw, OutputSpec):
            outputs = out_raw
        else:
            out_dict = dict(out_raw or {})
            outputs = OutputSpec(
                idw_path=out_dict.get("idw_path") or out_dict.get("idwPath"),
                pdf_path=out_dict.get("pdf_path") or out_dict.get("pdfPath"),
                save_idw=bool(out_dict.get("save_idw", out_dict.get("idw", True))),
                export_pdf=bool(out_dict.get("export_pdf", out_dict.get("pdf", True))),
                pdf_all_black=bool(out_dict.get("pdf_all_black", False)),
                pdf_remove_line_weights=bool(out_dict.get("pdf_remove_line_weights", False)),
                pdf_vector_resolution=int(out_dict.get("pdf_vector_resolution", 400)),
                pdf_sheet_range=str(out_dict.get("pdf_sheet_range", "all")),
                overwrite=bool(out_dict.get("overwrite", True)),
            )

        return cls(
            source_model=source_model,
            schema_version=schema_version,
            document_type=doc_type,
            standard=standard,
            projection=projection,
            template_path=str(template_path) if template_path else None,
            sheet_preset=sheet_preset,
            paper_size=paper_size,
            orientation=orientation,
            prune_unused_sheets=bool(data.get("prune_unused_sheets", data.get("pruneUnusedSheets", True))),
            auto_name_sheet=bool(data.get("auto_name_sheet", data.get("autoNameSheet", True))),
            model_up_axis=str(data.get("model_up_axis") or data.get("modelUpAxis") or "Y").strip().upper(),
            base_view_orientation=str(
                data.get("base_view_orientation") or data.get("baseViewOrientation") or "front"
            )
            .strip()
            .lower(),
            side_view=side_view,
            include_top=include_top,
            include_side=include_side,
            include_isometric=include_isometric,
            model_size_mm=model_size_mm,
            scale=data.get("scale"),
            allow_extended_tcvn_scales=bool(data.get("allow_extended_tcvn_scales", False)),
            view_style=str(data.get("view_style") or data.get("viewStyle") or "hidden_line_removed"),
            gap_mm=float(data.get("gap_mm", 20.0)),
            dimension_margin_mm=float(data.get("dimension_margin_mm", 15.0)),
            views=views_raw,
            sections=sections,
            details=details,
            annotations=annotations,
            technical_requirements=tech_req,
            title_block_metadata=dict(
                data.get("title_block_metadata") or data.get("titleBlock") or {}
            ),
            outputs=outputs,
        )


def _as_point2(raw: Any) -> tuple[float, float] | None:
    if raw is None:
        return None
    if isinstance(raw, (list, tuple)) and len(raw) >= 2:
        return (float(raw[0]), float(raw[1]))
    return None


# ---------------------------------------------------------------------------
# Sheet Zone Geometry & First-Angle Layout Engine (All Millimeters)
# ---------------------------------------------------------------------------


def _boxes_overlap(box_a: Mapping[str, float], box_b: Mapping[str, float], eps: float = 1e-6) -> bool:
    """Return True if two axis-aligned 2D bounding boxes intersect with positive area."""
    return (
        box_a["left"] < box_b["right"] - eps
        and box_a["right"] > box_b["left"] + eps
        and box_a["bottom"] < box_b["top"] - eps
        and box_a["top"] > box_b["bottom"] + eps
    )


def compute_sheet_zones(
    paper_size: str = "A4",
    *,
    orientation: str | None = None,
    sheet_preset: str = "BVCT",
    include_yckt_zone: bool = True,
    yckt_height_mm: float = 28.0,
    yckt_gap_mm: float = 6.0,
) -> dict[str, Any]:
    """Compute sheet bounds, KV border margins, KTM title block box, YCKT anchor, and working area (mm).

    Paper dimensions, border margins (TCVN 3821-83: 20 mm left / 5 mm other), and title block
    dimensions (185 x 55 mm) are read dynamically from STV C01 (``standards/``).
    """
    c01 = load_stv_paper_formats()
    size_key = str(paper_size or "A4").strip().upper()
    if size_key not in c01["formats"]:
        raise ValueError(
            f"Unsupported paper_size '{paper_size}'. Expected one of: {sorted(c01['formats'])}."
        )

    fmt = c01["formats"][size_key]
    orient = str(orientation or fmt["default_orientation"]).strip().lower()
    if orient not in ORIENTATIONS:
        raise ValueError(f"Unsupported orientation '{orientation}'. Expected 'portrait' or 'landscape'.")

    if orient == "portrait":
        sheet_w = float(fmt["short_mm"])
        sheet_h = float(fmt["long_mm"])
    else:
        sheet_w = float(fmt["long_mm"])
        sheet_h = float(fmt["short_mm"])

    margins = c01["margins_mm"]
    left_m = float(margins["left"])
    right_m = float(margins["right"])
    top_m = float(margins["top"])
    bottom_m = float(margins["bottom"])

    inner_left = left_m
    inner_right = sheet_w - right_m
    inner_bottom = bottom_m
    inner_top = sheet_h - top_m

    tb_w = min(float(c01["title_block_mm"]["width"]), inner_right - inner_left)
    tb_h = float(c01["title_block_mm"]["height"])

    # KTM / KTM BL / KTM BK title block sits flush in bottom-right corner inside KV border
    title_block_box = {
        "left": round(inner_right - tb_w, 4),
        "bottom": round(inner_bottom, 4),
        "right": round(inner_right, 4),
        "top": round(inner_bottom + tb_h, 4),
    }

    # Technical Requirements (YCKT) sits directly above the title block (per STV C08 §4)
    yckt_left = title_block_box["left"] + 2.0
    yckt_bottom = title_block_box["top"] + yckt_gap_mm
    yckt_top = yckt_bottom + (float(yckt_height_mm) if include_yckt_zone else 0.0)
    yckt_zone = {
        "left": round(yckt_left, 4),
        "bottom": round(yckt_bottom, 4),
        "right": round(title_block_box["right"] - 2.0, 4),
        "top": round(yckt_top, 4),
        "anchor_top_left_mm": [round(yckt_left, 4), round(yckt_top, 4)],
        "width_mm": round(max(40.0, (title_block_box["right"] - 2.0) - yckt_left), 4),
    }

    # Safe orthographic working area strictly clears title block (and reserved YCKT zone above it)
    safe_bottom = yckt_top + yckt_gap_mm if include_yckt_zone else (title_block_box["top"] + yckt_gap_mm)
    working_area = {
        "left": round(inner_left, 4),
        "bottom": round(safe_bottom, 4),
        "right": round(inner_right, 4),
        "top": round(inner_top, 4),
    }

    canonical_preset = normalize_sheet_preset(sheet_preset)
    preset_info = SHEET_PRESETS[canonical_preset]

    return {
        "paper_size": size_key,
        "sheet_size_enum": fmt["sheet_size_enum"],
        "orientation": orient,
        "orientation_enum": ORIENTATION_ENUM_BY_NAME[orient],
        "sheet_preset": canonical_preset,
        "border": preset_info["border"],
        "title_block": preset_info["primary_title_block"],
        "sheet_mm": {"width": sheet_w, "height": sheet_h},
        "margins_mm": dict(margins),
        "border_box_mm": {
            "left": inner_left,
            "bottom": inner_bottom,
            "right": inner_right,
            "top": inner_top,
        },
        "title_block_box_mm": title_block_box,
        "yckt_zone_mm": yckt_zone,
        "working_area_mm": working_area,
        "source": c01["source"],
    }


def plan_standard_view_layout(
    model_size_mm: Sequence[float],
    *,
    paper_size: str = "A4",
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
    gap_mm: float = 20.0,
    dimension_margin_mm: float = 15.0,
    include_yckt_zone: bool = True,
) -> dict[str, Any]:
    """Compute a non-overlapping First-Angle TCVN standard view layout with scale auto-fitting.

    First-Angle Projection layout (``FirstAngleProjection = True``, STV C03 §1):
    - **Front (BaseView)**: Primary view.
    - **Top (ProjectedView)**: Placed **BELOW** Front view (``top.x == front.x``, ``top.y < front.y``).
    - **Left (ProjectedView)**: Placed **RIGHT** of Front view (``left.y == front.y``, ``left.x > front.x``).
    - **Right (ProjectedView)**: Placed **LEFT** of Front view (``right.y == front.y``, ``right.x < front.x``).
    - **Isometric (optional)**: Placed in the **upper-right corner**, strictly clear of all
      orthographic views and the bottom-right ``KTM`` title block zone.
    """
    proj = str(projection or "first_angle").strip().lower()
    if proj not in PROJECTIONS:
        raise ValueError(f"projection must be 'first_angle' or 'third_angle'; got {projection!r}.")

    side_key = str(side_view or "left").strip().lower()
    if side_key not in {"left", "right"}:
        raise ValueError(f"side_view must be 'left' or 'right'; got {side_view!r}.")

    try:
        dx, dy, dz = (float(model_size_mm[0]), float(model_size_mm[1]), float(model_size_mm[2]))
    except (TypeError, ValueError, IndexError) as exc:
        raise ValueError("model_size_mm must contain three positive finite numbers [dx, dy, dz].") from exc

    if min(dx, dy, dz) <= 0 or not all(math.isfinite(v) for v in (dx, dy, dz)):
        raise ValueError(f"model_size_mm values must be finite and > 0; got {model_size_mm!r}.")

    gap = float(gap_mm)
    dim_margin = float(dimension_margin_mm)
    if not math.isfinite(gap) or gap < 0:
        raise ValueError(f"gap_mm must be finite and >= 0; got {gap_mm!r}.")
    if not math.isfinite(dim_margin) or dim_margin < 0:
        raise ValueError(f"dimension_margin_mm must be finite and >= 0; got {dimension_margin_mm!r}.")

    zones = compute_sheet_zones(
        paper_size=paper_size,
        orientation=orientation,
        sheet_preset=sheet_preset,
        include_yckt_zone=include_yckt_zone,
    )
    work = zones["working_area_mm"]
    eff_left = work["left"] + dim_margin
    eff_right = work["right"] - dim_margin
    eff_bottom = work["bottom"] + dim_margin
    eff_top = work["top"] - dim_margin
    avail_w = eff_right - eff_left
    avail_h = eff_top - eff_bottom

    if avail_w <= 10.0 or avail_h <= 10.0:
        return {
            "ok": False,
            "status": "blocked",
            "error_code": "DRAWING_LAYOUT_WORKING_AREA_TOO_SMALL",
            "error": (
                f"Effective working area ({avail_w:.1f} x {avail_h:.1f} mm) is too small on "
                f"{zones['paper_size']} {zones['orientation']}."
            ),
            "zones": zones,
            "views": [],
        }

    # Resolve model extents projected onto Front view considering Inventor Y-up vs Z-up
    orient_info = resolve_base_view_orientation(
        base_view_orientation,
        model_up_axis=model_up_axis,
    )
    extents_by_axis = {"X": dx, "Y": dy, "Z": dz}
    front_model_w = extents_by_axis[orient_info["width_axis"]]
    front_model_h = extents_by_axis[orient_info["height_axis"]]
    depth_model = extents_by_axis[orient_info["depth_axis"]]

    # Isometric bounding estimate at iso_scale_factor * main_scale
    iso_scale_factor = 0.8 if (include_top or include_side) else 1.0
    iso_model_w = 0.82 * (front_model_w + depth_model)
    iso_model_h = 0.82 * (front_model_h + 0.5 * (front_model_w + depth_model))

    # Determine required total model width and height in view-grid layout
    ortho_w_model = front_model_w + (depth_model if include_side else 0.0)
    ortho_h_model = front_model_h + (depth_model if include_top else 0.0)
    ortho_w_gaps = gap if include_side else 0.0
    ortho_h_gaps = gap if include_top else 0.0

    # When Isometric is placed in upper-right corner:
    # - If Top + Left are both present, Iso can occupy a dedicated right column OR the upper-right
    #   above TitleBlock; placing Iso in a dedicated right column guarantees upper-right placement
    #   without overlapping Left view.
    iso_extra_w_model = (iso_model_w * iso_scale_factor) if include_isometric else 0.0
    iso_extra_w_gap = gap if include_isometric else 0.0

    total_w_model = ortho_w_model + iso_extra_w_model
    total_w_gaps = ortho_w_gaps + iso_extra_w_gap
    total_h_model = max(ortho_h_model, (iso_model_h * iso_scale_factor) if include_isometric else 0.0)
    total_h_gaps = ortho_h_gaps

    raw_scale_w = (avail_w - total_w_gaps) / total_w_model
    raw_scale_h = (avail_h - total_h_gaps) / total_h_model
    max_fit_scale = min(raw_scale_w, raw_scale_h)

    if max_fit_scale <= 0 or not math.isfinite(max_fit_scale):
        return {
            "ok": False,
            "status": "blocked",
            "error_code": "DRAWING_LAYOUT_SCALE_IMPOSSIBLE",
            "error": "Model + gaps cannot fit inside the selected paper format.",
            "zones": zones,
            "views": [],
        }

    if requested_scale is None:
        scale_choice = select_standard_scale(max_fit_scale, allow_extended=allow_extended_scales)
        scale = scale_choice["scale"]
        scale_label = scale_choice["label"]
        scale_label_tcvn = scale_choice["label_tcvn"]
        scale_source = scale_choice["source"]
    else:
        try:
            scale = parse_scale(requested_scale)
        except ValueError as exc:
            return {
                "ok": False,
                "status": "blocked",
                "error_code": "DRAWING_SCALE_INVALID",
                "error": str(exc),
                "zones": zones,
                "views": [],
            }
        if scale > max_fit_scale + 1e-9:
            return {
                "ok": False,
                "status": "blocked",
                "error_code": "DRAWING_SCALE_DOES_NOT_FIT",
                "error": (
                    f"Requested scale {requested_scale} ({scale:g}) exceeds max fit scale "
                    f"{max_fit_scale:.4f} on {zones['paper_size']} {zones['orientation']}."
                ),
                "requested_scale": requested_scale,
                "maximum_fit_scale": round(max_fit_scale, 6),
                "recommended_scale": select_standard_scale(
                    max_fit_scale, allow_extended=allow_extended_scales
                ),
                "zones": zones,
                "views": [],
            }
        scale_label = format_scale_string(scale, comma_decimal=False)
        scale_label_tcvn = format_scale_string(scale, comma_decimal=True)
        scale_source = "user_requested"

    front_w = front_model_w * scale
    front_h = front_model_h * scale
    top_w = front_model_w * scale
    top_h = depth_model * scale
    side_w = depth_model * scale
    side_h = front_model_h * scale
    iso_scale = scale * iso_scale_factor
    iso_w = iso_model_w * iso_scale
    iso_h = iso_model_h * iso_scale

    ortho_w = front_w + ((gap + side_w) if include_side else 0.0)
    ortho_h = front_h + ((gap + top_h) if include_top else 0.0)
    grid_w = ortho_w + ((gap + iso_w) if include_isometric else 0.0)
    grid_h = max(ortho_h, iso_h if include_isometric else 0.0)

    origin_x = eff_left + max(0.0, (avail_w - grid_w) / 2.0)
    origin_y = eff_bottom + max(0.0, (avail_h - grid_h) / 2.0)

    def _make_record(
        role: str,
        kind: str,
        left: float,
        bottom: float,
        w: float,
        h: float,
        view_scale: float,
        orientation_name: str,
    ) -> dict[str, Any]:
        cx = left + w / 2.0
        cy = bottom + h / 2.0
        return {
            "role": role,
            "kind": kind,
            "orientation": orientation_name,
            "scale": round(view_scale, 6),
            "scale_label": format_scale_string(view_scale, comma_decimal=False),
            "center_mm": [round(cx, 4), round(cy, 4)],
            "box_mm": {
                "left": round(left, 4),
                "bottom": round(bottom, 4),
                "right": round(left + w, 4),
                "top": round(bottom + h, 4),
            },
            "size_mm": {"width": round(w, 4), "height": round(h, 4)},
        }

    views: list[dict[str, Any]] = []

    if proj == "first_angle":
        # First-Angle Projection (TCVN / ISO E):
        # - Top view sits BELOW Front view
        # - Left view sits RIGHT of Front view
        # - Right view sits LEFT of Front view
        front_bottom = origin_y + ((top_h + gap) if include_top else 0.0)
        if include_side and side_key == "right":
            side_left = origin_x
            front_left = origin_x + side_w + gap
        else:
            front_left = origin_x
            side_left = front_left + front_w + gap

        front_rec = _make_record(
            "front", "base", front_left, front_bottom, front_w, front_h, scale, orient_info["logical_view"]
        )
        views.append(front_rec)

        if include_top:
            top_rec = _make_record(
                "top", "projected", front_left, origin_y, top_w, top_h, scale, "top"
            )
            views.append(top_rec)

        if include_side:
            side_rec = _make_record(
                side_key, "projected", side_left, front_bottom, side_w, side_h, scale, side_key
            )
            views.append(side_rec)
    else:
        # Third-Angle Projection (only permitted when standard='ISO'):
        # - Top view sits ABOVE Front view
        # - Right view sits RIGHT of Front view; Left view sits LEFT of Front view
        front_bottom = origin_y
        if include_side and side_key == "left":
            side_left = origin_x
            front_left = origin_x + side_w + gap
        else:
            front_left = origin_x
            side_left = front_left + front_w + gap

        front_rec = _make_record(
            "front", "base", front_left, front_bottom, front_w, front_h, scale, orient_info["logical_view"]
        )
        views.append(front_rec)

        if include_top:
            top_rec = _make_record(
                "top", "projected", front_left, front_bottom + front_h + gap, top_w, top_h, scale, "top"
            )
            views.append(top_rec)

        if include_side:
            side_rec = _make_record(
                side_key, "projected", side_left, front_bottom, side_w, side_h, scale, side_key
            )
            views.append(side_rec)

    if include_isometric:
        # Place Isometric cleanly in the upper-right corner of the effective working area
        ortho_right = max(v["box_mm"]["right"] for v in views)
        iso_left = max(ortho_right + gap, eff_right - iso_w)
        iso_left = min(iso_left, eff_right - iso_w)
        iso_bottom = max(eff_bottom, eff_top - iso_h)
        iso_rec = _make_record(
            "isometric", "isometric", iso_left, iso_bottom, iso_w, iso_h, iso_scale, "iso_top_right"
        )
        views.append(iso_rec)

    # Strict post-layout geometric verification: zero view/titleblock and zero view/view collisions
    tb_box = zones["title_block_box_mm"]
    collisions: list[str] = []
    for v in views:
        if _boxes_overlap(v["box_mm"], tb_box):
            collisions.append(f"View '{v['role']}' overlaps title block zone.")
        border = zones["border_box_mm"]
        if (
            v["box_mm"]["left"] < border["left"] - 1e-4
            or v["box_mm"]["right"] > border["right"] + 1e-4
            or v["box_mm"]["bottom"] < border["bottom"] - 1e-4
            or v["box_mm"]["top"] > border["top"] + 1e-4
        ):
            collisions.append(f"View '{v['role']}' exceeds KV border margins.")
    for i in range(len(views)):
        for j in range(i + 1, len(views)):
            if _boxes_overlap(views[i]["box_mm"], views[j]["box_mm"]):
                collisions.append(
                    f"View '{views[i]['role']}' overlaps view '{views[j]['role']}'."
                )

    ratio = Fraction(scale).limit_denominator(1000)
    return {
        "ok": len(collisions) == 0,
        "status": "pass" if not collisions else "blocked",
        "projection": proj,
        "first_angle_projection": proj == "first_angle",
        "model_size_mm": [dx, dy, dz],
        "base_orientation": orient_info,
        "scale": scale,
        "scale_label": scale_label,
        "scale_label_tcvn": scale_label_tcvn,
        "scale_ratio": [ratio.numerator, ratio.denominator],
        "scale_source": scale_source,
        "maximum_fit_scale": round(max_fit_scale, 6),
        "gap_mm": gap,
        "dimension_margin_mm": dim_margin,
        "zones": zones,
        "views": views,
        "views_by_role": {v["role"]: v for v in views},
        "collisions": collisions,
        "manual_review_required": True,
    }


# ---------------------------------------------------------------------------
# Spec Loading & Validation
# ---------------------------------------------------------------------------


def load_drawing_spec(source: str | Path | Mapping[str, Any] | DrawingSpec) -> dict[str, Any]:
    """Load a drawing specification from a ``DrawingSpec``, mapping, or JSON file path."""
    if isinstance(source, DrawingSpec):
        return source.to_dict()
    if isinstance(source, Mapping):
        return dict(source)
    path = Path(os.path.expandvars(str(source))).expanduser().resolve()
    if path.suffix.lower() != ".json" or not path.is_file():
        raise ValueError(f"DrawingSpec must be an existing .json file: {path}")
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid DrawingSpec JSON: {exc}") from exc
    if not isinstance(payload, dict):
        raise ValueError("DrawingSpec JSON root must be an object.")
    return payload


def _issue(code: str, message: str, severity: str = "error", path: str = "") -> dict[str, str]:
    return {"code": code, "message": message, "severity": severity, "path": path}


def _contains_forbidden_code(text: str) -> str | None:
    upper = str(text or "").upper()
    for code in FORBIDDEN_STANDARD_CODES:
        if code in upper:
            return code
    return None


def validate_drawing_spec(
    source: str | Path | Mapping[str, Any] | DrawingSpec,
) -> dict[str, Any]:
    """Validate a TCVN/ISO Inventor DrawingSpec against STV v1.1.0 and company template rules."""
    stv_ver = load_stv_version()
    try:
        raw = load_drawing_spec(source)
        json.dumps(raw, allow_nan=False)
    except (ValueError, TypeError) as exc:
        return {
            "ok": False,
            "status": "blocked",
            "schema_version": SCHEMA_VERSION,
            "stv_version": stv_ver,
            "issues": [_issue("DRAWING_SPEC_INVALID", str(exc))],
            "error_count": 1,
            "warning_count": 0,
            "manual_review_required": True,
        }

    issues: list[dict[str, str]] = []
    c01 = load_stv_paper_formats()
    valid_papers = set(c01["formats"].keys())

    # Pre-check raw fields before normalization
    source_model = str(raw.get("source_model") or raw.get("sourceModel") or "").strip()
    if not source_model:
        issues.append(
            _issue("DRAWING_SOURCE_MODEL_MISSING", "source_model is required.", path="source_model")
        )

    schema_ver = str(raw.get("schema_version") or raw.get("schemaVersion") or SCHEMA_VERSION)
    if schema_ver != SCHEMA_VERSION:
        issues.append(
            _issue(
                "DRAWING_SCHEMA_VERSION_UNSUPPORTED",
                f"Only schema_version='{SCHEMA_VERSION}' is supported; got '{schema_ver}'.",
                path="schema_version",
            )
        )

    doc_type = str(raw.get("document_type") or raw.get("documentType") or "part").strip().lower()
    if doc_type not in DOCUMENT_TYPES:
        issues.append(
            _issue(
                "DRAWING_DOCUMENT_TYPE_INVALID",
                f"document_type must be one of {sorted(DOCUMENT_TYPES)}; got '{doc_type}'.",
                path="document_type",
            )
        )

    standard = str(raw.get("standard") or ACTIVE_STANDARD_NAME).strip().upper()
    if standard not in STANDARDS:
        issues.append(
            _issue(
                "DRAWING_STANDARD_INVALID",
                f"standard must be one of {sorted(STANDARDS)}; got '{standard}'.",
                path="standard",
            )
        )

    projection = str(raw.get("projection") or "first_angle").strip().lower()
    if projection not in PROJECTIONS:
        issues.append(
            _issue(
                "DRAWING_PROJECTION_INVALID",
                f"projection must be 'first_angle' or 'third_angle'; got '{projection}'.",
                path="projection",
            )
        )
    elif standard == "TCVN" and projection != "first_angle":
        issues.append(
            _issue(
                "DRAWING_TCVN_PROJECTION_CONFLICT",
                "TCVN drawings mandate First-Angle projection (FirstAngleProjection=True per STV C03 §1).",
                path="projection",
            )
        )

    raw_preset = raw.get("sheet_preset") or raw.get("sheetPreset")
    if raw_preset is not None:
        try:
            normalize_sheet_preset(str(raw_preset), document_type=doc_type)
        except ValueError as exc:
            issues.append(_issue("DRAWING_SHEET_PRESET_INVALID", str(exc), path="sheet_preset"))

    raw_paper = raw.get("paper_size") or raw.get("paperSize")
    if raw_paper is not None and str(raw_paper).strip().upper() not in valid_papers:
        issues.append(
            _issue(
                "DRAWING_PAPER_SIZE_INVALID",
                f"paper_size must be one of {sorted(valid_papers)} (STV C01); got '{raw_paper}'.",
                path="paper_size",
            )
        )

    raw_orient = raw.get("orientation")
    if raw_orient is not None and str(raw_orient).strip().lower() not in ORIENTATIONS:
        issues.append(
            _issue(
                "DRAWING_ORIENTATION_INVALID",
                f"orientation must be 'portrait' or 'landscape'; got '{raw_orient}'.",
                path="orientation",
            )
        )

    up_axis = str(raw.get("model_up_axis") or raw.get("modelUpAxis") or "Y").strip().upper()
    if up_axis not in MODEL_UP_AXES:
        issues.append(
            _issue(
                "DRAWING_MODEL_UP_AXIS_INVALID",
                f"model_up_axis must be 'Y' or 'Z'; got '{up_axis}'.",
                path="model_up_axis",
            )
        )

    raw_scale = raw.get("scale")
    if raw_scale is not None:
        try:
            parse_scale(raw_scale)
        except ValueError as exc:
            issues.append(_issue("DRAWING_SCALE_INVALID", str(exc), path="scale"))

    raw_size = raw.get("model_size_mm") or raw.get("modelSizeMm")
    if raw_size is not None:
        if (
            not isinstance(raw_size, (list, tuple))
            or len(raw_size) != 3
            or any(
                isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(float(v)) or float(v) <= 0
                for v in raw_size
            )
        ):
            issues.append(
                _issue(
                    "DRAWING_MODEL_SIZE_INVALID",
                    "model_size_mm must be a 3-element list [dx, dy, dz] of finite positive numbers.",
                    path="model_size_mm",
                )
            )

    # Check STV A05 compliance: disallow replaced ISO 2768-mK wording in general tolerance or notes
    yckt_raw = raw.get("technical_requirements") or raw.get("technicalRequirements") or {}
    if isinstance(yckt_raw, TechnicalRequirementsSpec):
        yckt_raw = yckt_raw.to_dict()
    gen_tol = str(yckt_raw.get("general_tolerance") or yckt_raw.get("generalTolerance") or "")
    bad_tol = _contains_forbidden_code(gen_tol)
    if bad_tol:
        issues.append(
            _issue(
                "DRAWING_FORBIDDEN_STANDARD_CODE",
                f"General tolerance '{gen_tol}' cites disallowed code '{bad_tol}'. "
                f"Use STV A05 standard '{load_stv_general_tolerance_defaults()['default_code']}' instead.",
                path="technical_requirements.general_tolerance",
            )
        )

    for idx, line in enumerate(list(yckt_raw.get("lines") or []) + list(raw.get("notes") or [])):
        bad_line = _contains_forbidden_code(str(line))
        if bad_line:
            issues.append(
                _issue(
                    "DRAWING_FORBIDDEN_STANDARD_CODE",
                    f"Technical note cites disallowed code '{bad_line}'. Use TCVN 2263-1:2007-mk per STV A05.",
                    path=f"technical_requirements.lines[{idx}]",
                )
            )

    normalized: DrawingSpec | None = None
    layout_preview: dict[str, Any] | None = None
    if not any(item["severity"] == "error" for item in issues):
        try:
            normalized = DrawingSpec.from_dict(raw)
        except (ValueError, TypeError) as exc:
            issues.append(_issue("DRAWING_SPEC_NORMALIZATION_FAILED", str(exc)))

    if normalized is not None:
        # Validate section & detail definitions
        for idx, sec in enumerate(normalized.sections):
            if sec.cut_start_mm is None or sec.cut_end_mm is None:
                issues.append(
                    _issue(
                        "DRAWING_SECTION_CUT_LINE_MISSING",
                        "Section view requires cut_start_mm and cut_end_mm.",
                        path=f"sections[{idx}]",
                    )
                )
            if sec.position_mm is None:
                issues.append(
                    _issue(
                        "DRAWING_SECTION_POSITION_MISSING",
                        "Section view requires position_mm.",
                        path=f"sections[{idx}].position_mm",
                    )
                )
            if not sec.full_depth and (sec.section_depth_mm is None or sec.section_depth_mm <= 0):
                issues.append(
                    _issue(
                        "DRAWING_SECTION_DEPTH_INVALID",
                        "Non-full-depth section view requires positive section_depth_mm.",
                        path=f"sections[{idx}].section_depth_mm",
                    )
                )

        for idx, det in enumerate(normalized.details):
            if det.fence_center_mm is None or det.position_mm is None:
                issues.append(
                    _issue(
                        "DRAWING_DETAIL_GEOMETRY_MISSING",
                        "Detail view requires fence_center_mm and position_mm.",
                        path=f"details[{idx}]",
                    )
                )
            if det.circular_fence and (det.fence_radius_mm is None or det.fence_radius_mm <= 0):
                issues.append(
                    _issue(
                        "DRAWING_DETAIL_RADIUS_INVALID",
                        "Circular detail view requires positive fence_radius_mm.",
                        path=f"details[{idx}].fence_radius_mm",
                    )
                )
            if not det.circular_fence and det.fence_corner_two_mm is None:
                issues.append(
                    _issue(
                        "DRAWING_DETAIL_CORNER_MISSING",
                        "Rectangular detail view requires fence_corner_two_mm.",
                        path=f"details[{idx}].fence_corner_two_mm",
                    )
                )

        # Compute layout preview when model_size_mm is supplied
        if normalized.model_size_mm is not None:
            layout_preview = plan_standard_view_layout(
                normalized.model_size_mm,
                paper_size=normalized.paper_size or "A4",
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
                gap_mm=normalized.gap_mm,
                dimension_margin_mm=normalized.dimension_margin_mm,
                include_yckt_zone=normalized.technical_requirements.enabled,
            )
            if not layout_preview.get("ok"):
                issues.append(
                    _issue(
                        str(layout_preview.get("error_code") or "DRAWING_LAYOUT_FAILED"),
                        str(layout_preview.get("error") or "View layout failed."),
                        path="layout",
                    )
                )

    errors = [item for item in issues if item["severity"] == "error"]
    warnings = [item for item in issues if item["severity"] == "warning"]
    status = "blocked" if errors else ("warn" if warnings else "pass")

    return {
        "ok": len(errors) == 0,
        "status": status,
        "schema_version": SCHEMA_VERSION,
        "stv_version": stv_ver,
        "spec": raw,
        "normalized": normalized.to_dict() if normalized is not None else None,
        "layout_preview": layout_preview,
        "issues": issues,
        "error_count": len(errors),
        "warning_count": len(warnings),
        "manual_review_required": True,
    }
