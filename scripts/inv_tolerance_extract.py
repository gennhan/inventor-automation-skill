"""Read-only Tolerance, Fit, Thread, GD&T & Roughness Extractor backed by STV Mechanical Standard v1.1.0.

Provides full functional parity with SolidWorks ``sw_tolerance_extract.py`` extended for Autodesk
Inventor 2021-2027 (Major 25-31) 3D models (``.ipt``/``.iam``) and 2D drawings (``.idw``/``.dwg``):

- Extracts dimensional tolerances, hole/shaft ISO fits (e.g. ``H7/g6``, ``H7/k6``, ``H7``),
  metric thread callouts (e.g. ``M8x1.25-6H``, ``M10-6g``), GD&T Feature Control Frames,
  and Surface Texture Symbols from both 3D parts (Parameters, HoleFeatures, ThreadFeatures,
  iProperties) and 2D ``.idw`` sheets (DrawingDimensions, HoleThreadNotes, FeatureControlFrames,
  SurfaceTextureSymbols, GeneralNotes).
- ZERO hardcoded numerical tolerance tables: delegates ALL quantitative ISO 286 fit/IT lookups,
  metric thread tolerance lookups, and geometric tolerance grade lookups to
  ``standards/scripts/*.py --json`` via ``query_stv_script()`` (always executed with
  ``-B -X utf8`` and ``PYTHONDONTWRITEBYTECODE=1`` so ``standards/`` remains 100% git-clean).
- Surfaces STV status tags verbatim (``"verified"``, ``"[KN]"``, ``"Chưa có"`` when outside STV
  table range) — NEVER fabricates tolerance numbers.
- Converts Inventor internal units (``cm`` -> ``mm``, ``rad`` -> ``deg``) cleanly on every readback.
"""

from __future__ import annotations

import csv
import math
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

try:
    from inv_connect import (
        cm_to_mm,
        ensure_inside_cad_workspace,
        iter_com_collection,
        rad_to_deg,
    )
    from inv_drawing_spec import (
        FORBIDDEN_STANDARD_CODES,
        format_tcvn_decimal,
        load_stv_version,
        query_stv_script,
    )
    from inv_enums import (
        DocumentTypeEnum,
        ObjectTypeEnum,
        PROPERTY_SET_DESIGN_TRACKING_FMTID,
        PROPERTY_SET_DESIGN_TRACKING_NAME,
        PROPERTY_SET_SUMMARY_FMTID,
        PROPERTY_SET_SUMMARY_NAME,
        PROPERTY_SET_USER_DEFINED_FMTID,
        PROPERTY_SET_USER_DEFINED_NAME,
        ToleranceTypeEnum,
        document_type_name,
        geometric_characteristic_name,
        lay_direction_name,
        parameter_type_name,
        surface_texture_type_name,
        tolerance_type_name,
    )
except ImportError:
    from .inv_connect import (  # type: ignore[no-redef]
        cm_to_mm,
        ensure_inside_cad_workspace,
        iter_com_collection,
        rad_to_deg,
    )
    from .inv_drawing_spec import (  # type: ignore[no-redef]
        FORBIDDEN_STANDARD_CODES,
        format_tcvn_decimal,
        load_stv_version,
        query_stv_script,
    )
    from .inv_enums import (  # type: ignore[no-redef]
        DocumentTypeEnum,
        ObjectTypeEnum,
        PROPERTY_SET_DESIGN_TRACKING_FMTID,
        PROPERTY_SET_DESIGN_TRACKING_NAME,
        PROPERTY_SET_SUMMARY_FMTID,
        PROPERTY_SET_SUMMARY_NAME,
        PROPERTY_SET_USER_DEFINED_FMTID,
        PROPERTY_SET_USER_DEFINED_NAME,
        ToleranceTypeEnum,
        document_type_name,
        geometric_characteristic_name,
        lay_direction_name,
        parameter_type_name,
        surface_texture_type_name,
        tolerance_type_name,
    )


CSV_FIELDS: tuple[str, ...] = (
    "name",
    "owner",
    "source_kind",
    "dimension_kind",
    "unit",
    "nominal",
    "tolerance_type",
    "fit_spec",
    "lower",
    "upper",
    "stv_status",
    "status",
)

# Pattern matching ISO 286 fit or single tolerance zone (e.g. H7/g6, H7/k6, JS7, f7, IT7)
_FIT_PAIR_RE = re.compile(
    r"(?<![A-Za-z0-9])([A-Z]{1,2}\d{1,2})\s*/\s*([a-z]{1,2}\d{1,2})(?![A-Za-z0-9])"
)
_SINGLE_ZONE_RE = re.compile(
    r"(?:[\u00d8\u2300]|(?<=\d)\s*)([A-HJ-NP-Z]{1,2}\d{1,2}|[a-hj-np-z]{1,2}\d{1,2})(?![A-Za-z0-9/.,])"
)
# Metric thread callout (e.g. M8x1.25-6H, M10-6H/6g, M12x1,5 LH-6g, M6)
_METRIC_THREAD_RE = re.compile(
    r"(?<![A-Za-z0-9])(M\d+(?:[.,]\d+)?(?:\s*[xX\u00d7]\s*\d+(?:[.,]\d+)?)?)"
    r"(?:\s*[-]?\s*(LH))?"
    r"(?:\s*[-]\s*(\d[A-Ha-h](?:\d[A-Ha-h])?(?:/\d[A-Ha-h](?:\d[A-Ha-h])?)?))?"
    r"(?![A-Za-z0-9])"
)
# Non-metric threads explicitly listed as "Chưa có" in STV SKILL.md (case-sensitive so shaft zone 'g6' never matches 'G6')
_UNSUPPORTED_THREAD_RE = re.compile(
    r"(?<![A-Za-z0-9/])((?:Tr|Rc|Rp|NPT|UNC|UNF)\s*\d+(?:[.,/]\d+)?(?:\s*[xX\u00d7]\s*\d+(?:[.,]\d+)?)?"
    r"|(?:G|R)\s*(?:\d+/\d+|\d+[.,]\d+)(?:\s*[xX\u00d7]\s*\d+(?:[.,]\d+)?)?)(?![A-Za-z0-9])"
)

_LENGTH_UNIT_TOKENS = frozenset({"mm", "cm", "m", "in", "ft", "um", "micron", "mil"})
_ANGLE_UNIT_TOKENS = frozenset({"deg", "rad", "grad", "degree", "radian"})

_STV_GEOM_TOL_KIND: dict[str, str] = {
    "flatness": "phang",
    "straightness": "thang",
    "cylindricity": "tru",
    "circularity": "tron",
    "line_profile": "profin",
    "surface_profile": "profin",
    "parallelism": "songsong",
    "perpendicularity": "vuonggoc",
    "angularity": "nghieng",
    "circular_runout": "daohuongkinh",
    "total_runout": "daohuongkinh",
    "concentricity": "dongtruc",
    "symmetry": "doixung",
    "axis_intersection": "giaotruc",
}


# ---------------------------------------------------------------------------
# STV Mechanical Standard v1.1.0 Quantitative Lookups (via standards/scripts)
# ---------------------------------------------------------------------------


def resolve_fit_stv(nominal_mm: float, fit_spec: str) -> dict[str, Any]:
    """Resolve an ISO 286 / TCVN 2244 fit or zone via ``standards/scripts/fit_lookup.py --json``.

    Returns ``stv_status = "verified"`` on valid lookup or ``"Chưa có"`` when outside STV tables.
    Never fabricates numeric deviations.
    """
    spec = re.sub(r"\s+", "", str(fit_spec or "").strip())
    if not spec:
        return {
            "ok": False,
            "nominal_mm": nominal_mm,
            "fit_spec": spec,
            "stv_status": "Chưa có",
            "error": "Empty fit specification.",
            "source": "standards/scripts/fit_lookup.py",
        }
    if isinstance(nominal_mm, bool) or not isinstance(nominal_mm, (int, float)) or not math.isfinite(float(nominal_mm)) or float(nominal_mm) <= 0:
        return {
            "ok": False,
            "nominal_mm": nominal_mm,
            "fit_spec": spec,
            "stv_status": "Chưa có",
            "error": f"Nominal dimension must be finite and > 0; got {nominal_mm!r}.",
            "source": "standards/scripts/fit_lookup.py",
        }

    res = query_stv_script("fit_lookup", str(float(nominal_mm)), spec)
    if not res.get("ok"):
        err_text = (res.get("data") or {}).get("error") or res.get("error") or "Out of STV table range"
        return {
            "ok": False,
            "nominal_mm": float(nominal_mm),
            "fit_spec": spec,
            "stv_status": "Chưa có",
            "error": str(err_text),
            "source": "standards/scripts/fit_lookup.py",
        }

    data = dict(res["data"])
    out: dict[str, Any] = {
        "ok": True,
        "nominal_mm": float(data.get("D", nominal_mm)),
        "fit_spec": spec,
        "stv_status": "verified",
        "source": "standards/scripts/fit_lookup.py",
        "raw": data,
    }
    if "hole" in data and "shaft" in data:
        hole = data["hole"]
        shaft = data["shaft"]
        out.update(
            {
                "kind": "fit_pair",
                "fit_kind_vi": data.get("kind"),
                "hole": {
                    "cls": hole["cls"],
                    "upper_um": float(hole["upper_um"]),
                    "lower_um": float(hole["lower_um"]),
                    "upper_mm": round(float(hole["upper_um"]) / 1000.0, 6),
                    "lower_mm": round(float(hole["lower_um"]) / 1000.0, 6),
                    "IT_um": float(hole["IT_um"]),
                },
                "shaft": {
                    "cls": shaft["cls"],
                    "upper_um": float(shaft["upper_um"]),
                    "lower_um": float(shaft["lower_um"]),
                    "upper_mm": round(float(shaft["upper_um"]) / 1000.0, 6),
                    "lower_mm": round(float(shaft["lower_um"]) / 1000.0, 6),
                    "IT_um": float(shaft["IT_um"]),
                },
                "Smax_um": float(data["Smax_um"]),
                "Smin_um": float(data["Smin_um"]),
                "Nmax_um": float(data["Nmax_um"]),
                "Nmin_um": float(data["Nmin_um"]),
            }
        )
    elif "IT_um" in data and "upper_um" in data:
        out.update(
            {
                "kind": "single_zone",
                "cls": data.get("cls", spec),
                "feature_type": "hole" if data.get("type") == "lo" else "shaft",
                "upper_um": float(data["upper_um"]),
                "lower_um": float(data["lower_um"]),
                "upper_mm": round(float(data["upper_um"]) / 1000.0, 6),
                "lower_mm": round(float(data["lower_um"]) / 1000.0, 6),
                "IT_um": float(data["IT_um"]),
            }
        )
    elif "IT_um" in data:
        out.update(
            {
                "kind": "it_grade",
                "grade": data.get("grade", spec.upper()),
                "IT_um": float(data["IT_um"]),
                "IT_mm": round(float(data["IT_um"]) / 1000.0, 6),
            }
        )
    return out


def resolve_thread_stv(
    designation: str,
    tolerance_class: str = "6H",
    engagement_mm: float | None = None,
) -> dict[str, Any]:
    """Resolve metric thread pitch/major/minor limits via ``standards/scripts/thread_tol.py --json``.

    Tags unsupported thread types or diameters outside ``2.8 < d <= 90 mm`` as ``"Chưa có"``.
    """
    desig = re.sub(r"\s+", "", str(designation or "").strip()).replace("\u00d7", "x").replace("X", "x")
    cls = re.sub(r"\s+", "", str(tolerance_class or "6H").strip())
    if not desig:
        return {
            "ok": False,
            "designation": desig,
            "tolerance_class": cls,
            "stv_status": "Chưa có",
            "error": "Empty thread designation.",
            "source": "standards/scripts/thread_tol.py",
        }

    # Explicitly flag non-metric threads as "Chưa có" per STV SKILL.md
    if not desig.upper().startswith("M"):
        return {
            "ok": False,
            "designation": desig,
            "tolerance_class": cls,
            "stv_status": "Chưa có",
            "error": (
                f"Thread '{desig}' is outside STV metric ISO thread tables "
                "(STV status: Chưa có — trapezoidal/pipe/imperial threads are not in STV tables)."
            ),
            "source": "standards/scripts/thread_tol.py",
        }

    args = [desig, cls]
    if engagement_mm is not None and math.isfinite(float(engagement_mm)) and float(engagement_mm) > 0:
        args.append(str(float(engagement_mm)))

    res = query_stv_script("thread_tol", *args)
    if not res.get("ok"):
        err_text = (res.get("data") or {}).get("error") or res.get("error") or "Out of STV thread table range"
        return {
            "ok": False,
            "designation": desig,
            "tolerance_class": cls,
            "engagement_mm": engagement_mm,
            "stv_status": "Chưa có",
            "error": str(err_text),
            "source": "standards/scripts/thread_tol.py",
        }

    data = dict(res["data"])
    return {
        "ok": True,
        "designation": data.get("designation", desig),
        "tolerance_class": cls,
        "engagement_mm": engagement_mm,
        "classes": data.get("classes", []),
        "engagement": data.get("engagement"),
        "stv_status": "verified",
        "stv_note": "STV A09 (TCVN 1917-93 / ISO 965-1).",
        "source": "standards/scripts/thread_tol.py",
    }


def resolve_gdt_grade_stv(
    characteristic: str,
    nominal_mm: float,
    grade: int,
) -> dict[str, Any]:
    """Resolve STV B02 geometric tolerance by grade via ``standards/scripts/geom_tol.py --json``."""
    key = re.sub(r"[\s\-]+", "_", str(characteristic or "").strip().lower())
    stv_kind = _STV_GEOM_TOL_KIND.get(key)
    if stv_kind is None:
        return {
            "ok": False,
            "characteristic": key,
            "stv_status": "Chưa có",
            "error": f"No STV B02 table mapping for characteristic '{characteristic}'.",
            "source": "standards/scripts/geom_tol.py",
        }
    res = query_stv_script("geom_tol", stv_kind, str(float(nominal_mm)), str(int(grade)))
    if not res.get("ok"):
        err_text = (res.get("data") or {}).get("error") or res.get("error") or "Out of STV B02 range"
        return {
            "ok": False,
            "characteristic": key,
            "nominal_mm": float(nominal_mm),
            "grade": int(grade),
            "stv_status": "Chưa có",
            "error": str(err_text),
            "source": "standards/scripts/geom_tol.py",
        }
    data = res["data"]
    tol_um = float(data["tol_um"])
    return {
        "ok": True,
        "characteristic": key,
        "stv_kind": stv_kind,
        "nominal_mm": float(data["D"]),
        "grade": int(data["grade"]),
        "tol_um": tol_um,
        "tol_mm": round(tol_um / 1000.0, 6),
        "stv_status": "[KN]",
        "stv_note": "STV B02 (TCVN 384-93 [KN]).",
        "source": "standards/scripts/geom_tol.py",
    }


# ---------------------------------------------------------------------------
# Internal COM Safe Readers & Callout Parsers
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


def _strip_xml_tags(text: str) -> str:
    cleaned = re.sub(r"<Br\s*/?>", " ", text, flags=re.IGNORECASE)
    cleaned = re.sub(r"<[^>]+>", "", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def _parse_fit_from_text(text: str) -> str | None:
    """Extract an ISO fit pair (``H7/g6``) or single zone (``H7``, ``k6``) from annotation text."""
    plain = _strip_xml_tags(text)
    # Remove thread callouts first so pitch/size patterns (e.g. M8x1.25-6H) never false-match fit zones
    without_threads = _METRIC_THREAD_RE.sub(" ", plain)
    without_threads = _UNSUPPORTED_THREAD_RE.sub(" ", without_threads)

    m_pair = _FIT_PAIR_RE.search(without_threads)
    if m_pair:
        return f"{m_pair.group(1)}/{m_pair.group(2)}"
    for m_single in _SINGLE_ZONE_RE.finditer(without_threads):
        token = m_single.group(1)
        m_parts = re.match(r"^([A-Za-z]{1,2})(\d{1,2})$", token)
        if not m_parts:
            continue
        letters, grade = m_parts.group(1), int(m_parts.group(2))
        if not (1 <= grade <= 18):
            continue
        # Exclude standalone metric thread sizes or multiplier tokens (e.g. 4x10)
        if letters == "x" and re.search(rf"\d\s*x\s*{grade}\b", without_threads):
            continue
        if letters == "M" and grade >= 3 and re.search(rf"\b{re.escape(token)}(?:\s*[xX\u00d7-]|\b)", plain):
            continue
        return token
    return None


def _parse_threads_from_text(text: str) -> list[dict[str, Any]]:
    """Parse metric and non-metric thread callouts from a note or hole callout string."""
    plain = _strip_xml_tags(text)
    found: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()

    for m in _METRIC_THREAD_RE.finditer(plain):
        desig_raw = m.group(1)
        left_hand = bool(m.group(2))
        cls = m.group(3) or ""
        desig_norm = re.sub(r"\s+", "", desig_raw).replace("\u00d7", "x").replace("X", "x").replace(",", ".")
        # Avoid matching e.g. M1 / M2 fit zones unless followed by pitch or thread class or > M2
        size_m = re.match(r"^M(\d+(?:\.\d+)?)", desig_norm)
        if not size_m:
            continue
        size_val = float(size_m.group(1))
        if size_val < 1.0:
            continue
        if not cls and "x" not in desig_norm and re.search(rf"\b{re.escape(desig_norm)}\s*/\s*[a-z]", plain):
            continue
        key = (desig_norm, cls)
        if key in seen:
            continue
        seen.add(key)
        found.append(
            {
                "designation": desig_norm,
                "tolerance_class": cls or None,
                "left_hand": left_hand,
                "is_metric": True,
                "raw_match": m.group(0).strip(),
            }
        )

    for m in _UNSUPPORTED_THREAD_RE.finditer(plain):
        raw_t = re.sub(r"\s+", "", m.group(1))
        key = (raw_t.upper(), "")
        if key in seen:
            continue
        seen.add(key)
        found.append(
            {
                "designation": raw_t,
                "tolerance_class": None,
                "left_hand": False,
                "is_metric": False,
                "raw_match": m.group(0).strip(),
            }
        )
    return found


def _read_tolerance_object(
    tol_obj: Any,
    *,
    is_angular: bool,
    nominal: float | None,
    extra_text: str = "",
    resolve_stv: bool = True,
) -> dict[str, Any]:
    """Read an Inventor ``Tolerance`` COM object converting internal ``cm``/``rad`` -> ``mm``/``deg``."""
    scale = (180.0 / math.pi) if is_angular else 10.0  # rad->deg or cm->mm
    tol_type_code = getattr(tol_obj, "ToleranceType", None) if tol_obj is not None else None
    try:
        tol_type_int = int(tol_type_code) if tol_type_code is not None else int(ToleranceTypeEnum.kDefaultTolerance)
    except (TypeError, ValueError):
        tol_type_int = int(ToleranceTypeEnum.kDefaultTolerance)

    tol_type_label = tolerance_type_name(tol_type_int)
    hole_tol = _safe_str(getattr(tol_obj, "HoleTolerance", "")) if tol_obj is not None else ""
    shaft_tol = _safe_str(getattr(tol_obj, "ShaftTolerance", "")) if tol_obj is not None else ""

    fit_spec: str | None = None
    if hole_tol and shaft_tol:
        fit_spec = f"{hole_tol}/{shaft_tol}"
    elif hole_tol:
        fit_spec = hole_tol
    elif shaft_tol:
        fit_spec = shaft_tol
    elif extra_text:
        fit_spec = _parse_fit_from_text(extra_text)

    lower_val: float | None = None
    upper_val: float | None = None
    row_status = "not_toleranced"

    if tol_type_int not in (
        int(ToleranceTypeEnum.kDefaultTolerance),
        int(ToleranceTypeEnum.kBasicTolerance),
        int(ToleranceTypeEnum.kReferenceTolerance),
    ):
        row_status = "measured"
        raw_upper = _safe_float(getattr(tol_obj, "Upper", None)) if tol_obj is not None else None
        raw_lower = _safe_float(getattr(tol_obj, "Lower", None)) if tol_obj is not None else None
        if raw_upper is not None:
            upper_val = round(raw_upper * scale, 6)
        if raw_lower is not None:
            lower_val = round(raw_lower * scale, 6)
        if upper_val is None and lower_val is None and not fit_spec:
            row_status = "incomplete"
    elif fit_spec:
        row_status = "measured"

    stv_resolution: dict[str, Any] | None = None
    stv_status = "general_tolerance" if row_status == "not_toleranced" else "cad_explicit"
    discrepancy: str | None = None

    if resolve_stv and fit_spec and not is_angular and nominal is not None and nominal > 0:
        stv_resolution = resolve_fit_stv(nominal, fit_spec)
        stv_status = str(stv_resolution.get("stv_status", "Chưa có"))
        if stv_resolution.get("ok") and stv_resolution.get("kind") == "single_zone":
            stv_up = stv_resolution["upper_mm"]
            stv_lo = stv_resolution["lower_mm"]
            if upper_val is not None and lower_val is not None:
                if abs(upper_val - stv_up) > 0.0015 or abs(lower_val - stv_lo) > 0.0015:
                    discrepancy = (
                        f"CAD deviations ({upper_val:+.4f}/{lower_val:+.4f} mm) differ from STV "
                        f"fit_lookup.py ({stv_up:+.4f}/{stv_lo:+.4f} mm) for {nominal:g}{fit_spec}."
                    )
            else:
                upper_val = stv_up
                lower_val = stv_lo

    return {
        "tolerance_type_enum": tol_type_int,
        "tolerance_type": tol_type_label,
        "hole_tolerance": hole_tol or None,
        "shaft_tolerance": shaft_tol or None,
        "fit_spec": fit_spec,
        "lower": lower_val,
        "upper": upper_val,
        "status": row_status,
        "stv_status": stv_status,
        "stv_resolution": stv_resolution,
        "discrepancy": discrepancy,
    }


def _read_doc_iproperties(doc: Any) -> dict[str, str]:
    """Read key TCVN metadata iProperties from a Part, Assembly, or Drawing document."""
    targets = [
        ("Subject", PROPERTY_SET_SUMMARY_NAME, PROPERTY_SET_SUMMARY_FMTID, 3),
        ("Title", PROPERTY_SET_SUMMARY_NAME, PROPERTY_SET_SUMMARY_FMTID, 2),
        ("Part Number", PROPERTY_SET_DESIGN_TRACKING_NAME, PROPERTY_SET_DESIGN_TRACKING_FMTID, 5),
        ("Material", PROPERTY_SET_DESIGN_TRACKING_NAME, PROPERTY_SET_DESIGN_TRACKING_FMTID, 20),
        ("Description", PROPERTY_SET_DESIGN_TRACKING_NAME, PROPERTY_SET_DESIGN_TRACKING_FMTID, 29),
        ("Standard", PROPERTY_SET_DESIGN_TRACKING_NAME, PROPERTY_SET_DESIGN_TRACKING_FMTID, 47),
        ("GeneralTolerance", PROPERTY_SET_USER_DEFINED_NAME, PROPERTY_SET_USER_DEFINED_FMTID, None),
        ("DUNG_SAI_CHUNG", PROPERTY_SET_USER_DEFINED_NAME, PROPERTY_SET_USER_DEFINED_FMTID, None),
        ("SurfaceRoughness", PROPERTY_SET_USER_DEFINED_NAME, PROPERTY_SET_USER_DEFINED_FMTID, None),
    ]
    props_out: dict[str, str] = {}
    prop_sets = getattr(doc, "PropertySets", None)
    if prop_sets is None:
        return props_out

    for name, set_name, fmtid, prop_id in targets:
        ps = None
        item_fn = getattr(prop_sets, "Item", None)
        if callable(item_fn):
            for key in (fmtid, set_name):
                try:
                    ps = item_fn(key)
                    if ps is not None:
                        break
                except Exception:
                    continue
        if ps is None:
            try:
                for _idx, cand in iter_com_collection(prop_sets):
                    cname = _safe_str(getattr(cand, "Name", "")).lower()
                    cfmt = _safe_str(getattr(cand, "InternalName", "")).upper()
                    if cname == set_name.lower() or cfmt == fmtid.upper():
                        ps = cand
                        break
            except Exception:
                ps = None
        if ps is None:
            continue

        val = ""
        if prop_id is not None and callable(getattr(ps, "ItemByPropId", None)):
            try:
                val = _safe_str(getattr(ps.ItemByPropId(prop_id), "Value", ""))
            except Exception:
                val = ""
        if not val:
            try:
                val = _safe_str(getattr(ps.Item(name), "Value", ""))
            except Exception:
                val = ""
        if val:
            props_out[name] = val
    return props_out


def _scan_general_tolerance_text(texts: Sequence[str]) -> dict[str, Any]:
    """Detect general tolerance declaration (TCVN 2263-1:2007-mk per STV A05) and disallowed codes."""
    tcvn_matches: list[str] = []
    iso_matches: list[str] = []
    it_matches: list[str] = []
    forbidden_hits: list[str] = []

    tcvn_re = re.compile(r"TCVN\s*2263(?:[-–]\d+)?(?::\d{4})?(?:[-–][a-zA-Z]+)?", re.IGNORECASE)
    iso_re = re.compile(r"ISO\s*2768\s*[-]\s*([fmcv])\s*([HKL])?", re.IGNORECASE)
    it_re = re.compile(r"(?:IT\s*1[2-7]|±\s*IT\d+/2)", re.IGNORECASE)

    for raw in texts:
        text = _strip_xml_tags(str(raw or ""))
        if not text:
            continue
        upper = text.upper()
        for bad in FORBIDDEN_STANDARD_CODES:
            if bad in upper and bad not in forbidden_hits:
                forbidden_hits.append(bad)
        for m in tcvn_re.finditer(text):
            tok = m.group(0).strip()
            if tok not in tcvn_matches:
                tcvn_matches.append(tok)
        for m in iso_re.finditer(text):
            lin = m.group(1).lower()
            geom = (m.group(2) or "").upper()
            token = f"ISO 2768-{lin}{geom}"
            if token not in iso_matches:
                iso_matches.append(token)
        for m in it_re.finditer(text):
            tok = m.group(0).strip()
            if tok not in it_matches:
                it_matches.append(tok)

    return {
        "tcvn_2263_declared": tcvn_matches,
        "iso_2768_declared": iso_matches,
        "it_general_declared": it_matches,
        "forbidden_codes": forbidden_hits,
        "present": bool(tcvn_matches or iso_matches or it_matches),
        "stv_status": "verified" if (tcvn_matches or it_matches) else ("[KN]" if iso_matches else "missing"),
        "stv_clause": "A05 (TCVN 2263-1:2007-mk)",
    }


# ---------------------------------------------------------------------------
# 1. 3D Part / Assembly Tolerance, Fit & Thread Extraction
# ---------------------------------------------------------------------------


def extract_part_tolerances(
    doc: Any,
    *,
    resolve_stv: bool = True,
) -> dict[str, Any]:
    """Extract parameter tolerances, ISO fits, tapped holes, and thread features from a 3D document."""
    doc_type = int(getattr(doc, "DocumentType", int(DocumentTypeEnum.kUnknownDocumentObject)))
    comp_def = getattr(doc, "ComponentDefinition", None)
    if comp_def is None:
        return {
            "status": "blocked",
            "document_type": document_type_name(doc_type),
            "dimensions": [],
            "fits": [],
            "threads": [],
            "gdt_frames": [],
            "surface_textures": [],
            "iproperties": {},
            "warnings": ["Document does not expose ComponentDefinition."],
            "reviewRequired": True,
        }

    dimensions: list[dict[str, Any]] = []
    fits: list[dict[str, Any]] = []
    threads: list[dict[str, Any]] = []
    warnings: list[str] = []

    # 1. Parameters (ModelParameters, UserParameters, ReferenceParameters)
    params_col = getattr(comp_def, "Parameters", None)
    if params_col is not None:
        for _idx, param in iter_com_collection(params_col):
            pname = _safe_str(getattr(param, "Name", ""))
            units_str = _safe_str(getattr(param, "Units", "")).lower()
            is_angle = units_str in _ANGLE_UNIT_TOKENS
            is_length = units_str in _LENGTH_UNIT_TOKENS or not units_str
            if not (is_length or is_angle):
                continue

            raw_val = _safe_float(getattr(param, "ModelValue", getattr(param, "Value", None)))
            if raw_val is None:
                warnings.append(f"Parameter '{pname or '<unnamed>'}' has non-finite value.")
                continue

            nominal = round(rad_to_deg(raw_val), 6) if is_angle else round(cm_to_mm(raw_val), 6)
            comment = _safe_str(getattr(param, "Comment", ""))
            expr = _safe_str(getattr(param, "Expression", ""))
            ptype_code = getattr(param, "ParameterType", None)
            ptype_name = parameter_type_name(int(ptype_code)) if ptype_code is not None else "parameter"

            tol_info = _read_tolerance_object(
                getattr(param, "Tolerance", None),
                is_angular=is_angle,
                nominal=nominal,
                extra_text=f"{comment} {expr}",
                resolve_stv=resolve_stv,
            )

            row = {
                "name": pname,
                "owner": ptype_name,
                "source_kind": "3d_parameter",
                "dimension_kind": "angular" if is_angle else "linear",
                "unit": "deg" if is_angle else "mm",
                "nominal": nominal,
                "expression": expr,
                "comment": comment,
                **tol_info,
            }
            dimensions.append(row)
            if tol_info["fit_spec"]:
                fits.append(
                    {
                        "source": "3d_parameter",
                        "name": pname,
                        "nominal_mm": nominal,
                        "fit_spec": tol_info["fit_spec"],
                        "cad_lower_mm": tol_info["lower"],
                        "cad_upper_mm": tol_info["upper"],
                        "stv_status": tol_info["stv_status"],
                        "stv_resolution": tol_info["stv_resolution"],
                        "discrepancy": tol_info["discrepancy"],
                    }
                )
            if tol_info["discrepancy"]:
                warnings.append(tol_info["discrepancy"])

    # 2. HoleFeatures (tapped holes) & ThreadFeatures
    features = getattr(comp_def, "Features", None)
    if features is not None:
        hole_features = getattr(features, "HoleFeatures", None)
        if hole_features is not None:
            for _idx, hole in iter_com_collection(hole_features):
                if getattr(hole, "Suppressed", False):
                    continue
                if not getattr(hole, "Tapped", False):
                    continue
                hname = _safe_str(getattr(hole, "Name", "Hole"))
                tap_info = getattr(hole, "TapInfo", None)
                if tap_info is None:
                    continue
                desig = _safe_str(
                    getattr(tap_info, "ThreadDesignation", "")
                    or getattr(tap_info, "CustomThreadDesignation", "")
                )
                t_class = _safe_str(getattr(tap_info, "Class", "")) or "6H"
                depth_param = getattr(tap_info, "ThreadDepth", None) or getattr(hole, "Depth", None)
                depth_cm = _safe_float(
                    getattr(depth_param, "Value", depth_param) if depth_param is not None else None
                )
                depth_mm = round(cm_to_mm(depth_cm), 4) if depth_cm is not None and depth_cm > 0 else None
                stv_res = resolve_thread_stv(desig, t_class, depth_mm) if resolve_stv and desig else None
                threads.append(
                    {
                        "source": "3d_hole_feature",
                        "feature_name": hname,
                        "designation": desig,
                        "tolerance_class": t_class,
                        "internal": bool(getattr(tap_info, "Internal", True)),
                        "right_handed": bool(getattr(tap_info, "RightHanded", True)),
                        "engagement_mm": depth_mm,
                        "stv_status": (stv_res or {}).get("stv_status", "Chưa có"),
                        "stv_resolution": stv_res,
                    }
                )

        thread_features = getattr(features, "ThreadFeatures", None)
        if thread_features is not None:
            for _idx, tfeat in iter_com_collection(thread_features):
                if getattr(tfeat, "Suppressed", False):
                    continue
                tname = _safe_str(getattr(tfeat, "Name", "Thread"))
                tinfo = getattr(tfeat, "ThreadInfo", None)
                if tinfo is None:
                    continue
                desig = _safe_str(
                    getattr(tinfo, "ThreadDesignation", "")
                    or getattr(tinfo, "CustomThreadDesignation", "")
                )
                internal = bool(getattr(tinfo, "Internal", False))
                default_cls = "6H" if internal else "6g"
                t_class = _safe_str(getattr(tinfo, "Class", "")) or default_cls
                depth_param = getattr(tfeat, "ThreadDepth", None)
                depth_cm = _safe_float(
                    getattr(depth_param, "Value", depth_param) if depth_param is not None else None
                )
                depth_mm = round(cm_to_mm(depth_cm), 4) if depth_cm is not None and depth_cm > 0 else None
                stv_res = resolve_thread_stv(desig, t_class, depth_mm) if resolve_stv and desig else None
                threads.append(
                    {
                        "source": "3d_thread_feature",
                        "feature_name": tname,
                        "designation": desig,
                        "tolerance_class": t_class,
                        "internal": internal,
                        "right_handed": bool(getattr(tinfo, "RightHanded", True)),
                        "engagement_mm": depth_mm,
                        "stv_status": (stv_res or {}).get("stv_status", "Chưa có"),
                        "stv_resolution": stv_res,
                    }
                )

    iprops = _read_doc_iproperties(doc)
    gen_tol = _scan_general_tolerance_text(
        [iprops.get("GeneralTolerance", ""), iprops.get("DUNG_SAI_CHUNG", ""), iprops.get("Description", "")]
    )
    if gen_tol["forbidden_codes"]:
        warnings.append(
            f"Disallowed general-tolerance code(s) found in iProperties: {gen_tol['forbidden_codes']}. "
            "Use 'TCVN 2263-1:2007-mk' per STV A05."
        )

    warnings.append(
        "3D extraction covers active model parameters and non-suppressed hole/thread features; "
        "verify 2D drawing annotations separately before manufacturing release."
    )

    return {
        "status": "review_required",
        "document_type": document_type_name(doc_type),
        "document_name": _safe_str(getattr(doc, "DisplayName", "")),
        "dimensions": dimensions,
        "fits": fits,
        "threads": threads,
        "gdt_frames": [],
        "surface_textures": [],
        "iproperties": iprops,
        "general_tolerance": gen_tol,
        "warnings": list(dict.fromkeys(warnings)),
        "reviewRequired": True,
    }


# ---------------------------------------------------------------------------
# 2. 2D Drawing Sheet Tolerance, Fit, Thread, GD&T & Roughness Extraction
# ---------------------------------------------------------------------------


def extract_drawing_tolerances(
    dwg_doc: Any,
    *,
    sheet_name: str | None = None,
    resolve_stv: bool = True,
) -> dict[str, Any]:
    """Extract dimensions, fits, hole/thread notes, FCFs, and surface textures from a 2D ``.idw``."""
    sheets_col = getattr(dwg_doc, "Sheets", None)
    if sheets_col is None or int(getattr(sheets_col, "Count", 0)) == 0:
        return {
            "status": "blocked",
            "document_type": "Drawing",
            "dimensions": [],
            "fits": [],
            "threads": [],
            "gdt_frames": [],
            "surface_textures": [],
            "warnings": ["DrawingDocument contains no sheets."],
            "reviewRequired": True,
        }

    target_sheets: list[Any] = []
    for _idx, sh in iter_com_collection(sheets_col):
        sname = _safe_str(getattr(sh, "Name", ""))
        if not sheet_name or sname.lower() == sheet_name.strip().lower() or sname.lower().startswith(sheet_name.strip().lower()):
            target_sheets.append(sh)
    if not target_sheets:
        return {
            "status": "blocked",
            "document_type": "Drawing",
            "dimensions": [],
            "fits": [],
            "threads": [],
            "gdt_frames": [],
            "surface_textures": [],
            "warnings": [f"Sheet '{sheet_name}' not found in DrawingDocument."],
            "reviewRequired": True,
        }

    dimensions: list[dict[str, Any]] = []
    fits: list[dict[str, Any]] = []
    threads: list[dict[str, Any]] = []
    gdt_frames: list[dict[str, Any]] = []
    surface_textures: list[dict[str, Any]] = []
    note_texts: list[str] = []
    warnings: list[str] = []

    for sh in target_sheets:
        sname = _safe_str(getattr(sh, "Name", "Sheet"))

        # 2.1 DrawingDimensions
        dims_col = getattr(sh, "DrawingDimensions", None)
        if dims_col is not None:
            for d_idx, dim in iter_com_collection(dims_col):
                obj_type = getattr(dim, "Type", None)
                is_angle = obj_type == int(ObjectTypeEnum.kAngularGeneralDimensionObject)
                raw_val = _safe_float(getattr(dim, "ModelValue", None))
                nominal = (
                    (round(rad_to_deg(raw_val), 6) if is_angle else round(cm_to_mm(raw_val), 6))
                    if raw_val is not None
                    else None
                )
                dim_text_obj = getattr(dim, "Text", None)
                dim_text = _safe_str(
                    getattr(dim_text_obj, "Text", None)
                    or getattr(dim_text_obj, "FormattedText", None)
                    or (dim_text_obj if isinstance(dim_text_obj, str) else "")
                )
                overridden = bool(getattr(dim, "ModelValueOverridden", False))
                if overridden:
                    warnings.append(
                        f"Sheet '{sname}' dimension #{d_idx} ('{dim_text or nominal}') has overridden model value (check STV C04 §9 / C10 C6)."
                    )

                tol_info = _read_tolerance_object(
                    getattr(dim, "Tolerance", None),
                    is_angular=is_angle,
                    nominal=nominal,
                    extra_text=dim_text,
                    resolve_stv=resolve_stv,
                )
                dname = _safe_str(getattr(dim, "Name", "")) or f"Dim_{d_idx}"
                row = {
                    "name": dname,
                    "owner": sname,
                    "source_kind": "2d_dimension",
                    "dimension_kind": "angular" if is_angle else "linear",
                    "unit": "deg" if is_angle else "mm",
                    "nominal": nominal,
                    "text": _strip_xml_tags(dim_text),
                    "model_value_overridden": overridden,
                    **tol_info,
                }
                dimensions.append(row)

                if tol_info["fit_spec"]:
                    fits.append(
                        {
                            "source": "2d_dimension",
                            "sheet": sname,
                            "name": dname,
                            "nominal_mm": nominal,
                            "fit_spec": tol_info["fit_spec"],
                            "cad_lower_mm": tol_info["lower"],
                            "cad_upper_mm": tol_info["upper"],
                            "stv_status": tol_info["stv_status"],
                            "stv_resolution": tol_info["stv_resolution"],
                            "discrepancy": tol_info["discrepancy"],
                        }
                    )
                if tol_info["discrepancy"]:
                    warnings.append(tol_info["discrepancy"])

                for t_hit in _parse_threads_from_text(dim_text):
                    cls = t_hit["tolerance_class"] or "6H"
                    stv_res = resolve_thread_stv(t_hit["designation"], cls) if resolve_stv else None
                    threads.append(
                        {
                            "source": "2d_dimension",
                            "sheet": sname,
                            "name": dname,
                            "designation": t_hit["designation"],
                            "tolerance_class": cls,
                            "explicit_class": t_hit["tolerance_class"] is not None,
                            "left_hand": t_hit["left_hand"],
                            "stv_status": (stv_res or {}).get("stv_status", "Chưa có"),
                            "stv_resolution": stv_res,
                        }
                    )

        # 2.2 DrawingNotes (HoleThreadNotes, GeneralNotes, LeaderNotes)
        dnotes = getattr(sh, "DrawingNotes", None)
        if dnotes is not None:
            ht_notes = getattr(dnotes, "HoleThreadNotes", None)
            if ht_notes is not None:
                for n_idx, note in iter_com_collection(ht_notes):
                    raw_note_text = getattr(note, "Text", None)
                    if isinstance(raw_note_text, str):
                        raw_text = raw_note_text
                    elif raw_note_text is not None:
                        raw_text = _safe_str(
                            getattr(raw_note_text, "Text", None)
                            or getattr(raw_note_text, "FormattedText", None)
                            or getattr(note, "FormattedHoleThreadNote", "")
                        )
                    else:
                        raw_text = _safe_str(getattr(note, "FormattedHoleThreadNote", ""))
                    if raw_text.startswith("<COMObject"):
                        raw_text = _safe_str(getattr(note, "FormattedHoleThreadNote", ""))
                    plain = _strip_xml_tags(raw_text)
                    note_texts.append(plain)
                    for t_hit in _parse_threads_from_text(plain):
                        cls = t_hit["tolerance_class"] or ("6H" if getattr(note, "IsHoleNote", True) else "6g")
                        stv_res = resolve_thread_stv(t_hit["designation"], cls) if resolve_stv else None
                        threads.append(
                            {
                                "source": "2d_hole_thread_note",
                                "sheet": sname,
                                "name": f"HoleThreadNote_{n_idx}",
                                "raw_text": plain,
                                "designation": t_hit["designation"],
                                "tolerance_class": cls,
                                "explicit_class": t_hit["tolerance_class"] is not None,
                                "left_hand": t_hit["left_hand"],
                                "stv_status": (stv_res or {}).get("stv_status", "Chưa có"),
                                "stv_resolution": stv_res,
                            }
                        )
                    # Also detect H7/fit hole callouts (e.g. "2x Ø12 H7")
                    fit_in_note = _parse_fit_from_text(plain)
                    if fit_in_note:
                        dia_m = re.search(r"[\u00d8\u2300]\s*(\d+(?:[.,]\d+)?)", plain)
                        nom_mm = float(dia_m.group(1).replace(",", ".")) if dia_m else None
                        stv_fit = resolve_fit_stv(nom_mm, fit_in_note) if (resolve_stv and nom_mm) else None
                        fits.append(
                            {
                                "source": "2d_hole_thread_note",
                                "sheet": sname,
                                "name": f"HoleThreadNote_{n_idx}",
                                "nominal_mm": nom_mm,
                                "fit_spec": fit_in_note,
                                "stv_status": (stv_fit or {}).get("stv_status", "Chưa có"),
                                "stv_resolution": stv_fit,
                            }
                        )

            for attr in ("GeneralNotes", "LeaderNotes"):
                col = getattr(dnotes, attr, None)
                if col is not None:
                    for _idx, note in iter_com_collection(col):
                        txt = _safe_str(getattr(note, "Text", None) or getattr(note, "FormattedText", ""))
                        if txt:
                            note_texts.append(_strip_xml_tags(txt))

        # 2.3 FeatureControlFrames
        fcf_col = getattr(sh, "FeatureControlFrames", None)
        if fcf_col is not None:
            for f_idx, fcf in iter_com_collection(fcf_col):
                rows_list: list[dict[str, Any]] = []
                f_rows = getattr(fcf, "FeatureControlFrameRows", None)
                if f_rows is not None:
                    for _ridx, frow in iter_com_collection(f_rows):
                        code = getattr(frow, "GeometricCharacteristic", None)
                        rows_list.append(
                            {
                                "characteristic_enum": int(code) if code is not None else None,
                                "characteristic": geometric_characteristic_name(int(code)) if code is not None else None,
                                "tolerance": _strip_xml_tags(_safe_str(getattr(frow, "Tolerance", ""))),
                                "lower_tolerance": _strip_xml_tags(_safe_str(getattr(frow, "LowerTolerance", ""))),
                                "datum_one": _strip_xml_tags(_safe_str(getattr(frow, "DatumOne", ""))),
                                "datum_two": _strip_xml_tags(_safe_str(getattr(frow, "DatumTwo", ""))),
                                "datum_three": _strip_xml_tags(_safe_str(getattr(frow, "DatumThree", ""))),
                            }
                        )
                pos = getattr(fcf, "Position", None)
                pos_mm = (
                    [round(cm_to_mm(float(pos.X)), 4), round(cm_to_mm(float(pos.Y)), 4)]
                    if pos is not None and _safe_float(getattr(pos, "X", None)) is not None
                    else None
                )
                gdt_frames.append(
                    {
                        "sheet": sname,
                        "index": f_idx,
                        "datum_identifier": _safe_str(getattr(fcf, "DatumIdentifier", "")),
                        "all_around": bool(getattr(fcf, "AllAroundSymbol", False)),
                        "notes": _safe_str(getattr(fcf, "Notes", "")),
                        "position_mm": pos_mm,
                        "rows": rows_list,
                    }
                )

        # 2.4 SurfaceTextureSymbols
        surf_col = getattr(sh, "SurfaceTextureSymbols", None)
        if surf_col is not None:
            for s_idx, sym in iter_com_collection(surf_col):
                defn = getattr(sym, "Definition", None)
                tex_type = getattr(sym, "SurfaceTextureType", None)
                if tex_type is None and defn is not None:
                    tex_type = getattr(defn, "SurfaceTextureType", None)
                lay = getattr(sym, "LayDirection", None)
                if lay is None and defn is not None:
                    lay = getattr(defn, "LayDirection", None)
                max_r = _safe_str(
                    getattr(sym, "MaximumRoughness", "")
                    or (getattr(defn, "FirstRequirement", "") if defn is not None else "")
                )
                min_r = _safe_str(
                    getattr(sym, "MinimumRoughness", "")
                    or (getattr(defn, "SecondRequirement", "") if defn is not None else "")
                )
                pos = getattr(sym, "Position", None)
                pos_mm = (
                    [round(cm_to_mm(float(pos.X)), 4), round(cm_to_mm(float(pos.Y)), 4)]
                    if pos is not None and _safe_float(getattr(pos, "X", None)) is not None
                    else None
                )
                surface_textures.append(
                    {
                        "sheet": sname,
                        "index": s_idx,
                        "surface_texture_type": surface_texture_type_name(int(tex_type)) if tex_type is not None else None,
                        "maximum_roughness": max_r,
                        "minimum_roughness": min_r,
                        "production_method": _safe_str(getattr(sym, "ProductionMethod", "")),
                        "sampling_length": _safe_str(getattr(sym, "SamplingLength", "")),
                        "lay_direction": lay_direction_name(int(lay)) if lay else None,
                        "all_around": bool(getattr(sym, "AllAroundSymbol", False)),
                        "majority": bool(getattr(sym, "Majority", False)),
                        "position_mm": pos_mm,
                    }
                )

    iprops = _read_doc_iproperties(dwg_doc)
    gen_tol = _scan_general_tolerance_text(
        [*note_texts, iprops.get("GeneralTolerance", ""), iprops.get("DUNG_SAI_CHUNG", "")]
    )
    if gen_tol["forbidden_codes"]:
        warnings.append(
            f"Disallowed general-tolerance code(s) found on drawing: {gen_tol['forbidden_codes']}. "
            "Use 'TCVN 2263-1:2007-mk' per STV A05."
        )

    return {
        "status": "review_required",
        "document_type": "Drawing",
        "document_name": _safe_str(getattr(dwg_doc, "DisplayName", "")),
        "sheets_inspected": [_safe_str(getattr(s, "Name", "")) for s in target_sheets],
        "dimensions": dimensions,
        "fits": fits,
        "threads": threads,
        "gdt_frames": gdt_frames,
        "surface_textures": surface_textures,
        "iproperties": iprops,
        "general_tolerance": gen_tol,
        "warnings": list(dict.fromkeys(warnings)),
        "reviewRequired": True,
    }


def extract_tolerances(
    doc: Any,
    *,
    sheet_name: str | None = None,
    resolve_stv: bool = True,
) -> dict[str, Any]:
    """Auto-dispatch read-only tolerance extraction for 3D Part/Assembly or 2D Drawing."""
    if doc is None:
        return {
            "status": "blocked",
            "dimensions": [],
            "fits": [],
            "threads": [],
            "gdt_frames": [],
            "surface_textures": [],
            "warnings": ["No Inventor document object provided."],
            "reviewRequired": True,
        }
    doc_type = getattr(doc, "DocumentType", None)
    if doc_type == int(DocumentTypeEnum.kDrawingDocumentObject) or hasattr(doc, "Sheets"):
        return extract_drawing_tolerances(doc, sheet_name=sheet_name, resolve_stv=resolve_stv)
    if doc_type in (
        int(DocumentTypeEnum.kPartDocumentObject),
        int(DocumentTypeEnum.kAssemblyDocumentObject),
    ) or hasattr(doc, "ComponentDefinition"):
        return extract_part_tolerances(doc, resolve_stv=resolve_stv)
    return {
        "status": "blocked",
        "document_type": document_type_name(int(doc_type)) if doc_type is not None else "Unknown",
        "dimensions": [],
        "fits": [],
        "threads": [],
        "gdt_frames": [],
        "surface_textures": [],
        "warnings": [f"Unsupported Inventor document type: {doc_type!r}."],
        "reviewRequired": True,
    }


# ---------------------------------------------------------------------------
# 3. Structured Tolerance Summary Report (for DRC & Release Review)
# ---------------------------------------------------------------------------


def build_tolerance_summary(
    app: Any,
    doc: Any = None,
    *,
    sheet_name: str | None = None,
    resolve_stv: bool = True,
) -> dict[str, Any]:
    """Build a structured STV-backed tolerance summary suitable for DRC and release review."""
    target = doc if doc is not None else getattr(app, "ActiveDocument", None)
    if target is None:
        return {
            "ok": False,
            "status": "blocked",
            "error": "No active Autodesk Inventor document is open.",
            "reviewRequired": True,
        }

    extracted = extract_tolerances(target, sheet_name=sheet_name, resolve_stv=resolve_stv)
    if extracted.get("status") == "blocked":
        return {
            "ok": False,
            **extracted,
        }

    dims = extracted["dimensions"]
    fits = extracted["fits"]
    threads = extracted["threads"]
    fcfs = extracted["gdt_frames"]
    surfaces = extracted["surface_textures"]

    explicit_toleranced = [d for d in dims if d.get("status") == "measured"]
    incomplete_dims = [d for d in dims if d.get("status") == "incomplete"]
    discrepancies = [
        item["discrepancy"]
        for item in (*dims, *fits)
        if item.get("discrepancy")
    ]

    chua_co_items: list[dict[str, Any]] = []
    kn_items: list[dict[str, Any]] = []

    for f in fits:
        if f.get("stv_status") == "Chưa có":
            chua_co_items.append(
                {
                    "kind": "fit",
                    "name": f.get("name"),
                    "spec": f.get("fit_spec"),
                    "nominal_mm": f.get("nominal_mm"),
                    "reason": (f.get("stv_resolution") or {}).get("error") or "Out of STV table range",
                }
            )
        elif f.get("stv_status") == "[KN]":
            kn_items.append({"kind": "fit", "name": f.get("name"), "spec": f.get("fit_spec")})

    for t in threads:
        if t.get("stv_status") == "Chưa có":
            chua_co_items.append(
                {
                    "kind": "thread",
                    "name": t.get("feature_name") or t.get("name"),
                    "spec": f"{t.get('designation')}-{t.get('tolerance_class')}",
                    "reason": (t.get("stv_resolution") or {}).get("error") or "Out of STV thread table range",
                }
            )
        elif t.get("stv_status") == "[KN]":
            kn_items.append({"kind": "thread", "name": t.get("feature_name") or t.get("name")})

    gen_tol = extracted.get("general_tolerance") or {}
    if gen_tol.get("stv_status") == "[KN]":
        kn_items.append(
            {
                "kind": "general_tolerance",
                "declared": gen_tol.get("iso_2768_declared"),
                "note": "ISO 2768 class selection follows STV A05 §4 [KN].",
            }
        )

    try:
        stv_ver = load_stv_version()
    except Exception:
        stv_ver = "unknown"

    return {
        "ok": True,
        "status": "review_required",
        "stv_standard_version": stv_ver,
        "document_type": extracted.get("document_type"),
        "document_name": extracted.get("document_name"),
        "sheets_inspected": extracted.get("sheets_inspected"),
        "counts": {
            "total_dimensions": len(dims),
            "explicitly_toleranced": len(explicit_toleranced),
            "incomplete_tolerances": len(incomplete_dims),
            "fits": len(fits),
            "threads": len(threads),
            "gdt_frames": len(fcfs),
            "surface_textures": len(surfaces),
            "discrepancies": len(discrepancies),
            "stv_chua_co": len(chua_co_items),
            "stv_kn": len(kn_items),
        },
        "general_tolerance": gen_tol,
        "discrepancies": list(dict.fromkeys(discrepancies)),
        "stv_chua_co_items": chua_co_items,
        "stv_kn_items": kn_items,
        "dimensions": dims,
        "fits": fits,
        "threads": threads,
        "gdt_frames": fcfs,
        "surface_textures": surfaces,
        "iproperties": extracted.get("iproperties") or {},
        "warnings": extracted.get("warnings") or [],
        "reviewRequired": True,
    }


def write_tolerance_csv(
    rows: Sequence[Mapping[str, Any]],
    destination: str | Path,
    *,
    overwrite: bool = False,
    workspace_root: str | Path | None = None,
) -> Path:
    """Write extracted tolerance rows to CSV inside ``CAD-Workspace\\Inventor`` with formula-injection guard."""
    path = ensure_inside_cad_workspace(Path(destination), workspace_root=workspace_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    mode = "w" if overwrite else "x"
    with path.open(mode, encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_FIELDS, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            safe = {
                key: (
                    "'" + value
                    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@"))
                    else value
                )
                for key, value in row.items()
            }
            writer.writerow(safe)
    return path
