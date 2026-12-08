"""Core Autodesk Inventor COM connection, unit conversion, safety guards, and workspace helpers.

Rules enforced by this module:
- External units are MMGS (mm, deg, g/kg); Inventor COM internal units are cm, rad, kg.
- Inventor COM collections are strictly 1-based (Item(1) .. Item(Count)).
- Multi-version attach-first via GetActiveObject("Inventor.Application"); Dispatch only when
  allow_launch=True is explicitly requested.
- All generated CAD artifacts must stay strictly inside the configured CAD workspace root
  (``INV_CAD_WORKSPACE`` / ``INV_WORKSPACE_DIR``, defaulting to ``%USERPROFILE%\\Documents\\CAD-Workspace\\Inventor``).
"""

from __future__ import annotations

import math
import os
import re
import subprocess
import unicodedata
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

try:
    from inv_enums import major_to_year
except ImportError:
    from .inv_enums import major_to_year  # type: ignore[no-redef]

INVENTOR_PROGID = "Inventor.Application"
_LEGACY_CAD_WORKSPACE_ROOT = Path(r"D:\Antigravity\CAD-CAM-CAE\CAD-Workspace\Inventor")
DEFAULT_CAD_WORKSPACE_ROOT = (
    _LEGACY_CAD_WORKSPACE_ROOT
    if _LEGACY_CAD_WORKSPACE_ROOT.exists()
    else (Path.home() / "Documents" / "CAD-Workspace" / "Inventor")
)
DEFAULT_PUBLIC_AUTODESK_DIR = Path(r"C:\Users\Public\Documents\Autodesk")

EXACT_METRIC_TEMPLATE_CANDIDATES: dict[str, tuple[str, ...]] = {
    "part": ("Standard (mm).ipt", "Standard (DIN).ipt"),
    "sheet_metal": ("Sheet Metal (mm).ipt", "Sheet Metal (DIN).ipt"),
    "assembly": ("Standard (mm).iam", "Standard (DIN).iam"),
    "drawing_idw": (
        "TTCN-Arial - Inventor 2021.idw",
        "ISO.idw",
        "DIN.idw",
        "ANSI (mm).idw",
    ),
    "drawing_dwg": ("ISO.dwg", "DIN.dwg", "ANSI (mm).dwg"),
}

GENERIC_TEMPLATE_CANDIDATES: dict[str, tuple[str, ...]] = {
    "part": ("Standard.ipt",),
    "sheet_metal": ("Sheet Metal.ipt",),
    "assembly": ("Standard.iam",),
    "drawing_idw": ("Standard.idw",),
    "drawing_dwg": ("Standard.dwg", "standard.dwg"),
}

DRAWING_EXTENSION_FALLBACKS: dict[str, str] = {
    "drawing_idw": ".idw",
    "drawing_dwg": ".dwg",
}

METRIC_TEMPLATE_CANDIDATES: dict[str, tuple[str, ...]] = {
    key: EXACT_METRIC_TEMPLATE_CANDIDATES[key] + GENERIC_TEMPLATE_CANDIDATES[key]
    for key in EXACT_METRIC_TEMPLATE_CANDIDATES
}

MATERIAL_PART_TEMPLATE_PRESETS: dict[str, dict[str, Any]] = {
    "standard": {
        "filename": "Standard.ipt",
        "material": "Generic",
        "density_g_cm3": 1.00,
        "subtype": "Modeling",
        "appearance": "Default",
        "aliases": ("standard", "generic"),
    },
    "sheet_metal": {
        "filename": "Sheet Metal.ipt",
        "material": "Generic",
        "density_g_cm3": 1.00,
        "subtype": "Sheet Metal",
        "appearance": "Default",
        "aliases": ("sheet_metal", "sheetmetal", "sheet"),
    },
    "c45": {
        "filename": "Thep C45.ipt",
        "material": "Thép C45 TCVN 1766-75",
        "density_g_cm3": 7.85,
        "subtype": "Modeling",
        "appearance": "Semi-Polished(2)",
        "aliases": ("c45", "thep_c45", "steel_c45", "thep_c45_tcvn_1766_75"),
    },
    "ct38": {
        "filename": "Thep CT38.ipt",
        "material": "Thép CT38 TCVN 1765-75",
        "density_g_cm3": 7.85,
        "subtype": "Modeling",
        "appearance": "Semi-Polished(1)",
        "aliases": ("ct38", "thep_ct38", "steel_ct38", "thep_ct38_tcvn_1765_75"),
    },
    "40cr": {
        "filename": "Thep 40Cr.ipt",
        "material": "Thép 40Cr TCVN 1759-75",
        "density_g_cm3": 7.85,
        "subtype": "Modeling",
        "appearance": "Semi-Polished(3)",
        "aliases": ("40cr", "thep_40cr", "steel_40cr", "thep_40cr_tcvn_1759_75"),
    },
    "40crmo": {
        "filename": "Thep 40CrMo.ipt",
        "material": "Thép 40CrMo TCVN 1759-75",
        "density_g_cm3": 7.85,
        "subtype": "Modeling",
        "appearance": "Semi-Polished(4)",
        "aliases": ("40crmo", "thep_40crmo", "steel_40crmo", "thep_40crmo_tcvn_1759_75"),
    },
    "65mn": {
        "filename": "Thep 65Mn.ipt",
        "material": "Thép 65Mn TCVN 1767-75",
        "density_g_cm3": 7.85,
        "subtype": "Modeling",
        "appearance": "Semi-Polished(5)",
        "aliases": ("65mn", "thep_65mn", "steel_65mn", "thep_65mn_tcvn_1767_75"),
    },
    "sus304_tam": {
        "filename": "SUS 304 tam.ipt",
        "material": "SUS 304 JIS G4305:2012",
        "density_g_cm3": 8.00,
        "subtype": "Modeling",
        "appearance": "Semi-Polished(1)",
        "aliases": (
            "sus304_tam",
            "sus_304_tam",
            "sus304_plate",
            "sus304_sheet",
            "sus304",
            "sus_304",
            "304",
            "sus_304_jis_g4305_2012",
        ),
    },
    "sus304_ong": {
        "filename": "SUS 304 Ong.ipt",
        "material": "SUS 304 JIS G3459:2012",
        "density_g_cm3": 8.00,
        "subtype": "Modeling",
        "appearance": "Semi-Polished(4)",
        "aliases": (
            "sus304_ong",
            "sus_304_ong",
            "sus304_pipe",
            "sus304_tube",
            "sus_304_pipe",
            "sus_304_tube",
            "sus_304_jis_g3459_2012",
        ),
    },
    "nhom_5052": {
        "filename": "Nhom tam 5052.ipt",
        "material": "Hợp kim nhôm 5052-T651",
        "density_g_cm3": 2.70,
        "subtype": "Modeling",
        "appearance": "Aluminum - Flat(1)",
        "aliases": (
            "nhom_5052",
            "nhom_tam_5052",
            "al5052",
            "al_5052",
            "5052",
            "5052_t651",
            "hop_kim_nhom_5052",
            "hop_kim_nhom_5052_t651",
        ),
    },
    "nhom_6061": {
        "filename": "Nhom tam 6061.ipt",
        "material": "Hợp kim nhôm 6061-T651",
        "density_g_cm3": 2.70,
        "subtype": "Modeling",
        "appearance": "Aluminum - Flat",
        "aliases": (
            "nhom_6061",
            "nhom_tam_6061",
            "al6061",
            "al_6061",
            "6061",
            "6061_t6",
            "6061_t651",
            "hop_kim_nhom_6061",
            "hop_kim_nhom_6061_t651",
        ),
    },
    "hk_dong": {
        "filename": "HK Dong.ipt",
        "material": "Hợp kim đồng LCuZn20 TCVN 1659-75",
        "density_g_cm3": 8.92,
        "subtype": "Modeling",
        "appearance": "Copper - Satin(1)",
        "aliases": (
            "hk_dong",
            "brass",
            "copper",
            "lcuzn20",
            "dong",
            "hop_kim_dong",
            "hop_kim_dong_lcuzn20",
            "hop_kim_dong_lcuzn20_tcvn_1659_75",
        ),
    },
}


def _normalize_preset_token(raw: str) -> str:
    """Normalize a preset name or Vietnamese material string to lowercase ASCII snake_case."""
    text = str(raw or "").strip()
    if not text:
        return ""
    text = text.replace("đ", "d").replace("Đ", "D")
    decomposed = unicodedata.normalize("NFKD", text)
    ascii_only = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return re.sub(r"[^a-z0-9]+", "_", ascii_only.lower()).strip("_")


def _build_material_preset_alias_map() -> tuple[dict[str, str], dict[str, str]]:
    snake_map: dict[str, str] = {}
    compact_map: dict[str, str] = {}
    for canonical, spec in MATERIAL_PART_TEMPLATE_PRESETS.items():
        tokens = {
            canonical,
            _normalize_preset_token(spec["filename"].removesuffix(".ipt")),
            _normalize_preset_token(spec["material"]),
            *(_normalize_preset_token(alias) for alias in spec.get("aliases", ())),
        }
        for tok in tokens:
            if not tok:
                continue
            snake_map[tok] = canonical
            compact_map[tok.replace("_", "")] = canonical
    return snake_map, compact_map


_MATERIAL_PRESET_SNAKE_MAP, _MATERIAL_PRESET_COMPACT_MAP = _build_material_preset_alias_map()

_IGNORED_TEMPLATE_SUBDIRS = {"oldversions"}


# ---------------------------------------------------------------------------
# Unit Conversion Helpers (External MMGS <-> Internal Inventor cm / rad)
# ---------------------------------------------------------------------------


def mm_to_cm(value_mm: float) -> float:
    """Convert millimeters (external MMGS) to centimeters (Inventor COM internal)."""
    return float(value_mm) / 10.0


def cm_to_mm(value_cm: float) -> float:
    """Convert centimeters (Inventor COM internal) to millimeters (external MMGS)."""
    return float(value_cm) * 10.0


def deg_to_rad(value_deg: float) -> float:
    """Convert degrees (external MMGS) to radians (Inventor COM internal)."""
    return math.radians(float(value_deg))


def rad_to_deg(value_rad: float) -> float:
    """Convert radians (Inventor COM internal) to degrees (external MMGS)."""
    return math.degrees(float(value_rad))


# ---------------------------------------------------------------------------
# Strict 1-Based COM Collection Helpers
# ---------------------------------------------------------------------------


def get_com_item(collection: Any, index: int) -> Any:
    """Fetch an item from a 1-based Inventor COM collection.

    Raises:
        IndexError: If index < 1 or index > collection.Count.
    """
    if index < 1:
        raise IndexError(
            f"Inventor COM collections are 1-based; received invalid index {index}."
        )
    count = int(collection.Count)
    if index > count:
        raise IndexError(
            f"Index {index} is out of range for COM collection of length {count}."
        )
    return collection.Item(index)


def iter_com_collection(collection: Any) -> Iterator[tuple[int, Any]]:
    """Yield (1_based_index, item) pairs from an Inventor COM collection."""
    count = int(collection.Count)
    for idx in range(1, count + 1):
        yield idx, collection.Item(idx)


# ---------------------------------------------------------------------------
# CAD Workspace Isolation Helpers
# ---------------------------------------------------------------------------


def get_cad_workspace_root() -> Path:
    """Return the configured CAD artifacts output root directory."""
    for env_key in ("INV_CAD_WORKSPACE", "INV_WORKSPACE_DIR"):
        env_override = os.environ.get(env_key, "").strip()
        if env_override:
            return Path(env_override).expanduser().resolve()
    return DEFAULT_CAD_WORKSPACE_ROOT.resolve()


def ensure_inside_cad_workspace(
    target_path: str | Path,
    workspace_root: Path | None = None,
) -> Path:
    """Validate that target_path resolves strictly inside CAD-Workspace\\Inventor.

    Relative paths are resolved beneath workspace_root. Absolute paths outside
    workspace_root raise ValueError to prevent polluting the Git repository.
    """
    root = (workspace_root or get_cad_workspace_root()).resolve()
    raw = Path(target_path)
    resolved = (root / raw).resolve() if not raw.is_absolute() else raw.resolve()

    try:
        resolved.relative_to(root)
    except ValueError as exc:
        raise ValueError(
            f"Artifact path '{resolved}' is outside the allowed CAD workspace root '{root}'. "
            "Never save CAD models, exports, or screenshots inside the Git repository."
        ) from exc

    return resolved


# ---------------------------------------------------------------------------
# Process & COM Connection Helpers
# ---------------------------------------------------------------------------


def detect_running_inventor_processes() -> list[dict[str, Any]]:
    """Detect running Inventor.exe processes via Windows tasklist (non-intrusive)."""
    processes: list[dict[str, Any]] = []
    try:
        result = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq Inventor.exe", "/FO", "CSV", "/NH"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        for line in result.stdout.splitlines():
            line = line.strip()
            if not line or "Inventor.exe" not in line:
                continue
            parts = [part.strip().strip('"') for part in line.split('","')]
            if len(parts) >= 2:
                processes.append(
                    {
                        "image_name": parts[0],
                        "pid": int(parts[1]) if parts[1].isdigit() else parts[1],
                    }
                )
    except Exception:
        return []
    return processes


def connect_inventor(
    allow_launch: bool = False,
    visible: bool = True,
    com_client: Any = None,
) -> Any:
    """Attach to the active running Autodesk Inventor instance via COM.

    Always attempts GetActiveObject("Inventor.Application") first so multi-version
    machines (e.g., Inventor 2021 + 2023) bind to whichever version is currently open.
    Only launches a new instance via Dispatch when allow_launch=True is explicitly set.
    """
    if com_client is None:
        try:
            import pythoncom  # type: ignore[import-untyped]

            pythoncom.CoInitialize()
        except Exception:
            pass
        import win32com.client as com_client  # type: ignore[import-untyped]

    try:
        return com_client.GetActiveObject(INVENTOR_PROGID)
    except Exception as attach_exc:
        if not allow_launch:
            running = detect_running_inventor_processes()
            if running:
                pids = ", ".join(str(p["pid"]) for p in running)
                raise RuntimeError(
                    f"Failed to attach to running Autodesk Inventor via GetActiveObject('{INVENTOR_PROGID}') "
                    f"(detected Inventor.exe PID(s): {pids}). Cause: {attach_exc}. "
                    "Likely causes: (1) UAC privilege mismatch (Inventor running as Administrator while Python "
                    "runs as standard user, or vice versa), (2) Inventor is still starting up or blocked by a "
                    "modal startup dialog. Run Inventor and Python at the same privilege level and retry."
                ) from attach_exc
            raise RuntimeError(
                f"No running Autodesk Inventor instance found via GetActiveObject('{INVENTOR_PROGID}'). "
                f"Start Autodesk Inventor first or call connect_inventor(allow_launch=True). "
                f"Original error: {attach_exc}"
            ) from attach_exc

    try:
        app = com_client.Dispatch(INVENTOR_PROGID)
        app.Visible = bool(visible)
        return app
    except Exception as launch_exc:
        raise RuntimeError(
            f"Failed to launch Autodesk Inventor via Dispatch('{INVENTOR_PROGID}'): {launch_exc}"
        ) from launch_exc


# ---------------------------------------------------------------------------
# Reliability Guards
# ---------------------------------------------------------------------------


@contextmanager
def silent_operation(app: Any) -> Iterator[Any]:
    """Suppress interactive Inventor dialogs for the duration of the block.

    Always restores app.SilentOperation to its original boolean state in finally.
    When unwinding from an active exception, teardown COM/RPC errors are suppressed
    so a crashed or disconnected Inventor server never masks the root-cause exception.
    """
    previous = bool(getattr(app, "SilentOperation", False))
    app.SilentOperation = True
    unwinding = False
    try:
        yield app
    except BaseException:
        unwinding = True
        raise
    finally:
        try:
            app.SilentOperation = previous
        except Exception:
            if not unwinding:
                raise


@contextmanager
def inventor_transaction(app: Any, doc: Any, name: str) -> Iterator[Any]:
    """Wrap mutating COM calls in an atomic Inventor TransactionManager transaction.

    Calls txn.End() on normal exit and defensively calls txn.Abort() when unwinding
    from an exception so a crashed or disconnected Inventor RPC server never masks
    the root-cause exception with AttributeError or RPC unavailable errors.
    """
    txn = app.TransactionManager.StartTransaction(doc, name)
    try:
        yield txn
    except BaseException:
        try:
            abort_fn = getattr(txn, "Abort", None)
            if callable(abort_fn):
                abort_fn()
        except Exception:
            pass
        raise
    else:
        txn.End()


# ---------------------------------------------------------------------------
# Template & Design Project Resolution
# ---------------------------------------------------------------------------


def _candidate_template_dirs(templates_root: Path) -> list[Path]:
    """Build ordered priority directories for Metric templates beneath templates_root."""
    candidates = [
        templates_root / "Metric",
        templates_root / "en-US" / "Metric",
        templates_root,
        templates_root / "en-US",
    ]
    unique: list[Path] = []
    seen: set[str] = set()
    for path in candidates:
        key = str(path).lower()
        if key not in seen:
            seen.add(key)
            unique.append(path)
    return unique


def _template_search_dirs(templates_root: Path) -> list[Path]:
    """Return existing search dirs: standard Metric/root dirs followed by 1-level subfolders."""
    priority_dirs = [d for d in _candidate_template_dirs(templates_root) if d.is_dir()]
    seen: set[str] = {str(d.resolve()).lower() for d in priority_dirs}
    dirs = list(priority_dirs)

    if templates_root.is_dir():
        try:
            children = sorted(templates_root.iterdir(), key=lambda p: p.name.lower())
        except OSError:
            children = []
        for child in children:
            if not child.is_dir():
                continue
            name_lower = child.name.lower()
            if name_lower in _IGNORED_TEMPLATE_SUBDIRS or name_lower.startswith("."):
                continue
            key = str(child.resolve()).lower()
            if key not in seen:
                seen.add(key)
                dirs.append(child)

    return dirs


def _find_named_file(directory: Path, filenames: tuple[str, ...]) -> Path | None:
    """Find the first matching filename in directory (exact match, then case-insensitive)."""
    try:
        entries = list(directory.iterdir())
    except OSError:
        return None

    files = [entry for entry in entries if entry.is_file()]
    by_exact = {entry.name: entry for entry in files}
    by_lower = {entry.name.lower(): entry for entry in files}

    for filename in filenames:
        if filename in by_exact:
            return by_exact[filename]
        lowered = filename.lower()
        if lowered in by_lower:
            return by_lower[lowered]
    return None


def _find_first_by_extension(directories: list[Path], extension: str) -> Path | None:
    """Find the first file matching extension (case-insensitive) across ordered directories."""
    ext_lower = extension.lower()
    for directory in directories:
        try:
            files = sorted(
                (entry for entry in directory.iterdir() if entry.is_file()),
                key=lambda p: p.name.lower(),
            )
        except OSError:
            continue
        for candidate in files:
            if candidate.suffix.lower() == ext_lower:
                return candidate
    return None


def _infer_inventor_year(
    app: Any = None,
    templates_root: Path | None = None,
    inventor_year: int | None = None,
) -> int | None:
    """Infer Autodesk Inventor release year from explicit arg, COM app, or folder name."""
    if inventor_year is not None:
        return int(inventor_year)

    if app is not None:
        sw_ver = getattr(app, "SoftwareVersion", None)
        major = getattr(sw_ver, "Major", None) if sw_ver is not None else None
        if major is not None:
            try:
                mapped = major_to_year(int(major))
                if mapped is not None:
                    return mapped
            except (TypeError, ValueError):
                pass

    if templates_root is not None:
        match = re.search(r"\b(202[1-9])\b", str(templates_root))
        if match:
            return int(match.group(1))

    return None


def _public_metric_fallback_dirs(
    year: int | None,
    public_templates_base: Path | None = None,
) -> list[Path]:
    """Return existing Autodesk Public Documents Metric fallback directories for a given year."""
    if year is None:
        return []
    base = public_templates_base or DEFAULT_PUBLIC_AUTODESK_DIR
    candidates = [
        base / f"Inventor {year}" / "Templates" / "en-US" / "Metric",
        base / f"Inventor {year}" / "Templates" / "Metric",
    ]
    return [d for d in candidates if d.is_dir()]


def resolve_metric_templates(
    app: Any = None,
    templates_root: str | Path | None = None,
    inventor_year: int | None = None,
    allow_public_fallback: bool = True,
    public_templates_base: str | Path | None = None,
) -> dict[str, Any]:
    """Resolve Autodesk Inventor Metric templates (MMGS / ISO) with company-folder support.

    Search order for each template type:
    0. Optional `INV_DRAWING_TEMPLATE` environment override (pins `.idw` or `.dwg`).
    1. Exact preferred/Metric/ISO name (`TTCN-Arial - Inventor 2021.idw`, `Standard (mm).ipt`,
       `ISO.idw`, `ISO.dwg`, etc.) in `templates_root` (Metric/en-US/root and 1-level subfolders,
       skipping `OldVersions`).
    2. Generic name (`Standard.ipt`, `Standard.iam`, `Standard.idw`, `Standard.dwg`, etc.).
    3. First matching extension (`*.idw`, `*.dwg`) inside `templates_root` (up to 1 subfolder deep).
    4. Optional fallback to `C:\\Users\\Public\\Documents\\Autodesk\\Inventor <year>\\Templates\\en-US\\Metric\\`.

    Args:
        app: Optional live or mocked Inventor.Application COM object.
        templates_root: Optional explicit Templates root directory override.
        inventor_year: Optional explicit Inventor release year for Public Documents fallback.
        allow_public_fallback: Whether to fall back to Autodesk Public Documents Metric templates.
        public_templates_base: Optional base directory override for Public Documents fallback.

    Returns:
        Structured dictionary containing templates_root, metric_dir, resolved
        template paths, missing keys, informational notes, and readiness boolean.
    """
    root_path: Path | None = None
    if templates_root is not None:
        root_path = Path(templates_root)
    elif app is not None:
        file_options = getattr(app, "FileOptions", None)
        raw_path = getattr(file_options, "TemplatesPath", None) if file_options is not None else None
        if raw_path:
            root_path = Path(str(raw_path))

    notes: list[str] = []
    resolved: dict[str, str | None] = {key: None for key in METRIC_TEMPLATE_CANDIDATES}
    override_applied: str | None = None
    fallback_used = False

    # Stage 0: Optional INV_DRAWING_TEMPLATE environment override
    raw_override = os.environ.get("INV_DRAWING_TEMPLATE", "").strip()
    if raw_override:
        override_candidate = Path(raw_override)
        if not override_candidate.is_file() and not override_candidate.is_absolute() and root_path is not None:
            rel_candidate = root_path / override_candidate
            if rel_candidate.is_file():
                override_candidate = rel_candidate

        if override_candidate.is_file():
            ext = override_candidate.suffix.lower()
            if ext == ".idw":
                override_applied = str(override_candidate.resolve())
                resolved["drawing_idw"] = override_applied
                notes.append(f"Using INV_DRAWING_TEMPLATE override for 'drawing_idw': {override_applied}")
            elif ext == ".dwg":
                override_applied = str(override_candidate.resolve())
                resolved["drawing_dwg"] = override_applied
                notes.append(f"Using INV_DRAWING_TEMPLATE override for 'drawing_dwg': {override_applied}")
            else:
                notes.append(
                    f"INV_DRAWING_TEMPLATE '{raw_override}' has unsupported extension '{ext}' "
                    "(expected .idw or .dwg); ignoring override."
                )
        else:
            notes.append(
                f"INV_DRAWING_TEMPLATE '{raw_override}' does not exist; falling back to template discovery."
            )

    year = _infer_inventor_year(app=app, templates_root=root_path, inventor_year=inventor_year)
    fallback_base = Path(public_templates_base) if public_templates_base is not None else DEFAULT_PUBLIC_AUTODESK_DIR
    fallback_dirs = _public_metric_fallback_dirs(year, fallback_base) if allow_public_fallback else []

    if root_path is None and not fallback_dirs and override_applied is None:
        return {
            "ready": False,
            "templates_root": None,
            "metric_dir": None,
            "templates": resolved,
            "missing": list(METRIC_TEMPLATE_CANDIDATES.keys()),
            "notes": notes,
            "drawing_template_override": override_applied,
            "fallback_used": False,
            "error": "Unable to determine Inventor TemplatesPath.",
        }

    search_dirs = _template_search_dirs(root_path) if root_path is not None else []
    metric_dir: str | None = None
    for d in search_dirs:
        if d.name.lower() == "metric":
            metric_dir = str(d)
            break

    for key in METRIC_TEMPLATE_CANDIDATES:
        if resolved[key] is not None:
            continue

        found: Path | None = None

        # Stage 1: Exact preferred/Metric/ISO names in priority order across search_dirs
        for candidate_name in EXACT_METRIC_TEMPLATE_CANDIDATES[key]:
            for directory in search_dirs:
                found = _find_named_file(directory, (candidate_name,))
                if found is not None:
                    break
            if found is not None:
                break

        # Stage 2: Generic names inside templates_root (and up to 1 subfolder deep)
        if found is None:
            for directory in search_dirs:
                found = _find_named_file(directory, GENERIC_TEMPLATE_CANDIDATES[key])
                if found is not None:
                    break

        # Stage 3: First matching extension (*.idw, *.dwg) inside templates_root (up to 1 subfolder deep)
        if found is None and key in DRAWING_EXTENSION_FALLBACKS:
            found = _find_first_by_extension(search_dirs, DRAWING_EXTENSION_FALLBACKS[key])

        # Stage 4: Optional fallback to C:\Users\Public\Documents\Autodesk\Inventor <year>\Templates\en-US\Metric\
        if found is None and fallback_dirs:
            for directory in fallback_dirs:
                found = _find_named_file(directory, EXACT_METRIC_TEMPLATE_CANDIDATES[key])
                if found is None:
                    found = _find_named_file(directory, GENERIC_TEMPLATE_CANDIDATES[key])
                if found is not None:
                    fallback_used = True
                    if metric_dir is None and directory.name.lower() == "metric":
                        metric_dir = str(directory)
                    notes.append(
                        f"Resolved '{key}' via Autodesk Public Documents Metric fallback: {found}"
                    )
                    break

        resolved[key] = str(found) if found is not None else None

    missing = [key for key, value in resolved.items() if value is None]

    has_part = resolved.get("part") is not None
    has_assembly = resolved.get("assembly") is not None
    has_idw = resolved.get("drawing_idw") is not None
    has_dwg = resolved.get("drawing_dwg") is not None
    core_ready = has_part and has_assembly and (has_idw or has_dwg)

    if core_ready:
        if has_idw and not has_dwg:
            notes.append(
                "Informational: 'drawing_dwg' template was not found; 'drawing_idw' is available "
                "(set INV_DRAWING_TEMPLATE to pin a specific drawing template)."
            )
        elif has_dwg and not has_idw:
            notes.append(
                "Informational: 'drawing_idw' template was not found; 'drawing_dwg' is available "
                "(set INV_DRAWING_TEMPLATE to pin a specific drawing template)."
            )

    return {
        "ready": core_ready,
        "templates_root": str(root_path) if root_path is not None else None,
        "metric_dir": metric_dir,
        "templates": resolved,
        "missing": missing,
        "notes": notes,
        "drawing_template_override": override_applied,
        "fallback_used": fallback_used,
    }


def resolve_material_part_template(
    preset: str,
    app: Any = None,
    template_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Resolve one of the 12 company Metric `.ipt` material templates with safe fallback.

    Maps normalized aliases (e.g. ``c45``, ``al6061``, ``nhom_6061``, ``sus304_ong``,
    ``hk_dong``, ``brass``, ``sheet_metal``) to the company `.ipt` file inside
    ``template_dir`` (or ``INV_TEMPLATE_DIR`` / ``app.FileOptions.TemplatesPath``).
    If the requested preset `.ipt` does not exist, falls back safely to ``Standard.ipt``
    (or ``Sheet Metal.ipt`` for ``sheet_metal``) with ``fallback_used=True`` and a warning.
    """
    token = _normalize_preset_token(preset)
    canonical = _MATERIAL_PRESET_SNAKE_MAP.get(token) or _MATERIAL_PRESET_COMPACT_MAP.get(
        token.replace("_", "")
    )
    if canonical is None:
        valid = ", ".join(MATERIAL_PART_TEMPLATE_PRESETS.keys())
        raise ValueError(
            f"Unknown material part template preset '{preset}'. Supported presets: {valid}."
        )

    spec = MATERIAL_PART_TEMPLATE_PRESETS[canonical]
    expected_filename = str(spec["filename"])
    is_sheet_metal = canonical == "sheet_metal"

    root_path: Path | None = None
    if template_dir is not None:
        root_path = Path(os.path.expandvars(str(template_dir))).expanduser()
    else:
        env_dir = os.environ.get("INV_TEMPLATE_DIR", "").strip()
        if env_dir:
            root_path = Path(os.path.expandvars(env_dir)).expanduser()
        elif app is not None:
            file_options = getattr(app, "FileOptions", None)
            raw_path = getattr(file_options, "TemplatesPath", None) if file_options is not None else None
            if raw_path:
                root_path = Path(str(raw_path))

    search_dirs = _template_search_dirs(root_path) if root_path is not None else []
    found: Path | None = None
    for directory in search_dirs:
        found = _find_named_file(directory, (expected_filename,))
        if found is not None:
            break

    if found is not None:
        return {
            "ok": True,
            "preset": canonical,
            "requested_preset": str(preset),
            "filename": expected_filename,
            "template_path": str(found),
            "material": spec["material"],
            "density_g_cm3": spec["density_g_cm3"],
            "subtype": spec["subtype"],
            "sheet_metal": is_sheet_metal,
            "fallback_used": False,
            "fallback_target": None,
            "warning": None,
            "templates_root": str(root_path) if root_path is not None else None,
        }

    # Safe fallback to Standard.ipt (or Sheet Metal.ipt for sheet_metal)
    fallback_key = "sheet_metal" if is_sheet_metal else "part"
    fallback_default_name = "Sheet Metal.ipt" if is_sheet_metal else "Standard.ipt"
    fallback_candidates = (fallback_default_name,) + EXACT_METRIC_TEMPLATE_CANDIDATES[fallback_key]

    fallback_path: Path | None = None
    for candidate_name in fallback_candidates:
        for directory in search_dirs:
            fallback_path = _find_named_file(directory, (candidate_name,))
            if fallback_path is not None:
                break
        if fallback_path is not None:
            break

    if fallback_path is None and template_dir is None:
        metric_info = resolve_metric_templates(
            app=app,
            templates_root=root_path,
            allow_public_fallback=True,
        )
        raw_fallback = (metric_info.get("templates") or {}).get(fallback_key)
        if raw_fallback:
            fallback_path = Path(raw_fallback)

    root_label = str(root_path) if root_path is not None else "<unresolved templates directory>"
    if fallback_path is not None:
        warning = (
            f"Material preset template '{expected_filename}' (preset='{canonical}') was not found in "
            f"'{root_label}'; falling back to '{fallback_path.name}'."
        )
        return {
            "ok": True,
            "preset": canonical,
            "requested_preset": str(preset),
            "filename": expected_filename,
            "template_path": str(fallback_path),
            "material": spec["material"],
            "density_g_cm3": spec["density_g_cm3"],
            "subtype": spec["subtype"],
            "sheet_metal": is_sheet_metal,
            "fallback_used": True,
            "fallback_target": fallback_path.name,
            "warning": warning,
            "templates_root": str(root_path) if root_path is not None else None,
        }

    warning = (
        f"Material preset template '{expected_filename}' (preset='{canonical}') and fallback "
        f"'{fallback_default_name}' were not found in '{root_label}'."
    )
    return {
        "ok": False,
        "preset": canonical,
        "requested_preset": str(preset),
        "filename": expected_filename,
        "template_path": None,
        "material": spec["material"],
        "density_g_cm3": spec["density_g_cm3"],
        "subtype": spec["subtype"],
        "sheet_metal": is_sheet_metal,
        "fallback_used": True,
        "fallback_target": fallback_default_name,
        "warning": warning,
        "templates_root": str(root_path) if root_path is not None else None,
    }


def get_active_project_info(app: Any) -> dict[str, Any]:
    """Return metadata about the active Autodesk Inventor Design Project (.ipj)."""
    try:
        project_mgr = app.DesignProjectManager
        active_project = project_mgr.ActiveDesignProject
    except Exception as exc:
        return {
            "available": False,
            "name": None,
            "full_file_name": None,
            "workspace_path": None,
            "project_type": None,
            "error": str(exc),
        }

    if active_project is None:
        return {
            "available": False,
            "name": None,
            "full_file_name": None,
            "workspace_path": None,
            "project_type": None,
            "error": "No active DesignProject reported by DesignProjectManager.",
        }

    def _safe_attr(obj: Any, attr: str) -> Any:
        try:
            return getattr(obj, attr)
        except Exception:
            return None

    return {
        "available": True,
        "name": _safe_attr(active_project, "Name"),
        "full_file_name": _safe_attr(active_project, "FullFileName"),
        "workspace_path": _safe_attr(active_project, "WorkspacePath"),
        "project_type": _safe_attr(active_project, "ProjectType"),
    }
