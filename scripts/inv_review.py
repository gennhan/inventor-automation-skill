"""Autodesk Inventor model health audit, multi-angle visual PNG pack, and review report engine.

1-to-1 enterprise port of ``sw_review.py`` adapted to Autodesk Inventor
(2021-2027, Major 25-31):
- Runs ``doc.Update2(True)`` inside ``silent_operation(app)`` and audits feature tree
  ``HealthStatus`` (healthy, suppressed, warning, faulty, unknown), ``_SickNodesCount``,
  and ``_ComatoseNodesCount``.
- Integrates ``inv_sketch_quality.inspect_model_sketches()``,
  ``inv_measure.measure_part()`` / ``inspect_interference()``, and
  ``inv_document_data.read_all_properties()`` (including Vietnam TCVN title-block summary).
- Captures deterministic multi-angle PNG screenshots via ``ActiveView.Camera``
  (``ViewOrientationType``, ``Fit()``, ``ApplyWithoutTransition()``) and
  ``ActiveView.SaveAsBitmap(path, width, height)`` strictly inside
  ``CAD-Workspace\\Inventor``.
- Inspects exported PNG (pure-Python IHDR + IDAT zlib pixel sampling, plus BMP support)
  to detect blank, corrupted, undersized, or low-resolution captures.
- Emits ``*_review_report.json`` and ``*_review_summary.md`` aligned with
  ``scripts/core/verification.py`` (``pass`` / ``warn`` / ``fail`` / ``blocked``) AND
  embeds structured ``inventor_brep`` B-Rep evidence directly consumable by
  ``scripts/dfm_review.py`` without translation friction.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import struct
import sys
import zlib
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Mapping, Sequence

try:
    from inv_connect import (
        connect_inventor,
        ensure_inside_cad_workspace,
        get_cad_workspace_root,
        iter_com_collection,
        silent_operation,
    )
    from inv_document_data import read_all_properties
    from inv_enums import (
        DisplayModeEnum,
        DocumentTypeEnum,
        HealthStatusEnum,
        ViewOrientationTypeEnum,
        document_type_name,
        feature_object_type_name,
        health_status_name,
        view_orientation_name,
    )
    from inv_measure import (
        inspect_interference,
        measure_part,
        validate_hole_positions,
    )
    from inv_sketch_quality import inspect_model_sketches
    from core.verification import verify as core_verify
except ImportError:
    from .inv_connect import (  # type: ignore[no-redef]
        connect_inventor,
        ensure_inside_cad_workspace,
        get_cad_workspace_root,
        iter_com_collection,
        silent_operation,
    )
    from .inv_document_data import read_all_properties  # type: ignore[no-redef]
    from .inv_enums import (  # type: ignore[no-redef]
        DisplayModeEnum,
        DocumentTypeEnum,
        HealthStatusEnum,
        ViewOrientationTypeEnum,
        document_type_name,
        feature_object_type_name,
        health_status_name,
        view_orientation_name,
    )
    from .inv_measure import (  # type: ignore[no-redef]
        inspect_interference,
        measure_part,
        validate_hole_positions,
    )
    from .inv_sketch_quality import inspect_model_sketches  # type: ignore[no-redef]
    from .core.verification import verify as core_verify  # type: ignore[no-redef]


STANDARD_VIEWS: dict[str, int] = {
    "iso_top_right": int(ViewOrientationTypeEnum.kIsoTopRightViewOrientation),
    "isometric": int(ViewOrientationTypeEnum.kIsoTopRightViewOrientation),
    "iso": int(ViewOrientationTypeEnum.kIsoTopRightViewOrientation),
    "iso_top_left": int(ViewOrientationTypeEnum.kIsoTopLeftViewOrientation),
    "iso_bottom_right": int(ViewOrientationTypeEnum.kIsoBottomRightViewOrientation),
    "iso_bottom_left": int(ViewOrientationTypeEnum.kIsoBottomLeftViewOrientation),
    "front": int(ViewOrientationTypeEnum.kFrontViewOrientation),
    "back": int(ViewOrientationTypeEnum.kBackViewOrientation),
    "left": int(ViewOrientationTypeEnum.kLeftViewOrientation),
    "right": int(ViewOrientationTypeEnum.kRightViewOrientation),
    "top": int(ViewOrientationTypeEnum.kTopViewOrientation),
    "bottom": int(ViewOrientationTypeEnum.kBottomViewOrientation),
    "default": int(ViewOrientationTypeEnum.kDefaultViewOrientation),
    "current": int(ViewOrientationTypeEnum.kCurrentViewOrientation),
}

DISPLAY_MODES: dict[str, int] = {
    "shaded": int(DisplayModeEnum.kShadedRendering),
    "shaded_with_edges": int(DisplayModeEnum.kShadedWithEdgesRendering),
    "shaded_hidden_edges": int(DisplayModeEnum.kShadedWithHiddenEdgesRendering),
    "wireframe": int(DisplayModeEnum.kWireframeRendering),
    "wireframe_hidden_edges": int(DisplayModeEnum.kWireframeWithHiddenEdgesRendering),
    "wireframe_no_hidden": int(DisplayModeEnum.kWireframeNoHiddenEdges),
    "realistic": int(DisplayModeEnum.kRealisticRendering),
    "monochrome": int(DisplayModeEnum.kMonochromeRendering),
    "technical_illustration": int(DisplayModeEnum.kTechnicalIllustrationRendering),
}

DEFAULT_REVIEW_VIEWS: tuple[str, ...] = ("iso_top_right", "front", "top", "right")
FULL_REVIEW_VIEWS: tuple[str, ...] = (
    "iso_top_right",
    "iso_top_left",
    "front",
    "top",
    "right",
    "bottom",
    "back",
)

_ERROR_HEALTH_CODES: frozenset[int] = frozenset(
    {
        int(HealthStatusEnum.kDriverLostHealth),
        int(HealthStatusEnum.kInErrorHealth),
        int(HealthStatusEnum.kCannotComputeHealth),
        int(HealthStatusEnum.kInconsistentHealth),
        int(HealthStatusEnum.kInvalidLimitsHealth),
    }
)

_WARNING_HEALTH_CODES: frozenset[int] = frozenset(
    {
        int(HealthStatusEnum.kOutOfDateHealth),
        int(HealthStatusEnum.kRedundantHealth),
        int(HealthStatusEnum.kBeyondStopNodeHealth),
    }
)

_HEALTHY_CODES: frozenset[int] = frozenset(
    {
        int(HealthStatusEnum.kUpToDateHealth),
        int(HealthStatusEnum.kNewlyAddedHealth),
    }
)

_PDF_DIMENSION_TEXT = re.compile(
    r"(?:^\s*\d+(?:[.,]\d+)?\s*$|^\s*\d+\s*[xX]\s*[Ø⌀]?\s*\d+(?:[.,]\d+)?\s*$|[Ø⌀Rr]\s*\d|\bM\d|\d+(?:[.,]\d+)?\s*(?:(?:mm|deg)\b|°(?=\s|$))|\d+(?:[.,]\d+)?\s*[±]\s*\d)",
    re.IGNORECASE,
)


# ---------------------------------------------------------------------------
# Internal Helpers: Workspace Paths, Hashing, File Metadata
# ---------------------------------------------------------------------------


def _expand_path(path: str | Path) -> Path:
    return Path(os.path.expandvars(str(path))).expanduser().resolve()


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
    expanded = os.path.expandvars(str(target_path))
    raw = Path(expanded).expanduser()
    return ensure_inside_cad_workspace(raw, workspace_root=ws_root)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _file_info(path: str | Path) -> dict[str, Any]:
    resolved = _expand_path(path)
    exists = resolved.is_file()
    size_bytes = resolved.stat().st_size if exists else 0
    return {
        "path": str(resolved),
        "exists": exists,
        "size_bytes": size_bytes,
        "sha256": _sha256_file(resolved) if exists and size_bytes > 0 else None,
    }


# ---------------------------------------------------------------------------
# 1. Pure-Python PNG & BMP Preview Inspection (Zero Mandatory External Deps)
# ---------------------------------------------------------------------------


def _paeth_predictor(a: int, b: int, c: int) -> int:
    p = a + b - c
    pa = abs(p - a)
    pb = abs(p - b)
    pc = abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


def _parse_png_chunks(data: bytes) -> tuple[dict[str, int] | None, bytes]:
    """Parse PNG IHDR metadata and concatenated IDAT payload bytes."""
    if len(data) < 33 or data[:8] != b"\x89PNG\r\n\x1a\n":
        return None, b""

    offset = 8
    ihdr: dict[str, int] | None = None
    idat_parts: list[bytes] = []

    while offset + 12 <= len(data):
        length = struct.unpack(">I", data[offset : offset + 4])[0]
        chunk_type = data[offset + 4 : offset + 8]
        chunk_start = offset + 8
        chunk_end = chunk_start + length
        if chunk_end + 4 > len(data):
            break
        chunk_data = data[chunk_start:chunk_end]
        if chunk_type == b"IHDR" and len(chunk_data) >= 13:
            width, height, bit_depth, color_type, comp, filt, interlace = struct.unpack(
                ">IIBBBBB", chunk_data[:13]
            )
            ihdr = {
                "width": int(width),
                "height": int(height),
                "bit_depth": int(bit_depth),
                "color_type": int(color_type),
                "compression": int(comp),
                "filter": int(filt),
                "interlace": int(interlace),
            }
        elif chunk_type == b"IDAT":
            idat_parts.append(chunk_data)
        elif chunk_type == b"IEND":
            break
        offset = chunk_end + 4

    return ihdr, b"".join(idat_parts)


def _decode_png_rgb_grid(
    ihdr: Mapping[str, int],
    idat_bytes: bytes,
    *,
    max_grid: int = 96,
) -> list[tuple[int, int, int]] | None:
    """Decompress an 8-bit non-interlaced PNG IDAT stream and sample an RGB grid."""
    width = ihdr["width"]
    height = ihdr["height"]
    bit_depth = ihdr["bit_depth"]
    color_type = ihdr["color_type"]
    interlace = ihdr["interlace"]

    if width <= 0 or height <= 0 or bit_depth != 8 or interlace != 0:
        return None

    channels_map = {0: 1, 2: 3, 4: 2, 6: 4}
    bpp = channels_map.get(color_type)
    if bpp is None:
        return None

    raw = zlib.decompress(idat_bytes)
    stride = width * bpp
    expected_len = height * (stride + 1)
    if len(raw) < expected_len:
        return None

    sample_h = min(height, max_grid)
    sample_w = min(width, max_grid)
    target_rows = {
        grid_y * max(height - 1, 1) // max(sample_h - 1, 1)
        for grid_y in range(sample_h)
    }
    target_cols = [
        grid_x * max(width - 1, 1) // max(sample_w - 1, 1)
        for grid_x in range(sample_w)
    ]

    prev_row = bytearray(stride)
    samples: list[tuple[int, int, int]] = []

    pos = 0
    for y in range(height):
        filt_type = raw[pos]
        pos += 1
        scan = bytearray(raw[pos : pos + stride])
        pos += stride

        if filt_type == 1:  # Sub
            for i in range(bpp, stride):
                scan[i] = (scan[i] + scan[i - bpp]) & 0xFF
        elif filt_type == 2:  # Up
            for i in range(stride):
                scan[i] = (scan[i] + prev_row[i]) & 0xFF
        elif filt_type == 3:  # Average
            for i in range(stride):
                left = scan[i - bpp] if i >= bpp else 0
                scan[i] = (scan[i] + ((left + prev_row[i]) >> 1)) & 0xFF
        elif filt_type == 4:  # Paeth
            for i in range(stride):
                left = scan[i - bpp] if i >= bpp else 0
                up = prev_row[i]
                up_left = prev_row[i - bpp] if i >= bpp else 0
                scan[i] = (scan[i] + _paeth_predictor(left, up, up_left)) & 0xFF

        if y in target_rows:
            for x in target_cols:
                px_off = x * bpp
                if color_type in (2, 6):
                    samples.append((scan[px_off], scan[px_off + 1], scan[px_off + 2]))
                else:
                    g = scan[px_off]
                    samples.append((g, g, g))

        prev_row = scan

    return samples


def inspect_png_preview(path: str | Path) -> dict[str, Any]:
    """Inspect a PNG preview capture for existence, header dimensions, non-blank pixels, and SHA-256."""
    info = _file_info(path)
    info.update(
        {
            "format": "png",
            "width": None,
            "height": None,
            "unique_sample_values": 0,
            "dark_pixel_ratio": 0.0,
            "non_background_ratio": 0.0,
            "likely_blank": True,
        }
    )
    if not info["exists"] or info["size_bytes"] <= 0:
        return info

    try:
        data = Path(info["path"]).read_bytes()
        ihdr, idat_bytes = _parse_png_chunks(data)
        if ihdr is None:
            info["error"] = "Invalid PNG header signature or missing IHDR chunk."
            return info

        info["width"] = ihdr["width"]
        info["height"] = ihdr["height"]

        samples = _decode_png_rgb_grid(ihdr, idat_bytes) if idat_bytes else None
        if samples:
            unique_colors = set(samples)
            total = len(samples)
            dark = sum(
                1
                for r, g, b in samples
                if (0.299 * r + 0.587 * g + 0.114 * b) < 245.0
            )
            # Detect model pixels distinct from uniform or subtle-gradient viewport corners
            bg = samples[0]
            non_bg = sum(
                1
                for r, g, b in samples
                if (abs(r - bg[0]) + abs(g - bg[1]) + abs(b - bg[2])) > 24
            )
            info["unique_sample_values"] = len(unique_colors)
            info["dark_pixel_ratio"] = round(dark / total, 6) if total else 0.0
            info["non_background_ratio"] = round(non_bg / total, 6) if total else 0.0
            # Blank if virtually uniform color across sampled viewport
            info["likely_blank"] = len(unique_colors) < 4 or (
                info["non_background_ratio"] < 0.0005 and info["dark_pixel_ratio"] < 0.0005
            )
        else:
            # Fallback if bit depth != 8 or interlaced: inspect decompressed byte diversity
            payload = zlib.decompress(idat_bytes) if idat_bytes else data
            sample = payload[:200000]
            info["unique_sample_values"] = len(set(sample))
            info["likely_blank"] = info["unique_sample_values"] < 8
    except Exception as exc:
        info["error"] = str(exc)

    return info


def _read_bmp_size(path: str | Path) -> tuple[int | None, int | None]:
    try:
        with open(path, "rb") as file:
            header = file.read(26)
        if len(header) < 26 or header[:2] != b"BM":
            return None, None
        width = int.from_bytes(header[18:22], "little", signed=True)
        height = int.from_bytes(header[22:26], "little", signed=True)
        return abs(width), abs(height)
    except Exception:
        return None, None


def inspect_bmp_preview(path: str | Path, sample_limit: int = 200000) -> dict[str, Any]:
    """Inspect a BMP preview image for header size, pixel diversity, and blank detection."""
    info = _file_info(path)
    info.update(
        {
            "format": "bmp",
            "width": None,
            "height": None,
            "unique_sample_values": 0,
            "dark_pixel_ratio": 0.0,
            "likely_blank": True,
        }
    )
    if not info["exists"] or info["size_bytes"] <= 0:
        return info

    width, height = _read_bmp_size(info["path"])
    info["width"] = width
    info["height"] = height

    try:
        data = Path(info["path"]).read_bytes()
        pixel_offset = int.from_bytes(data[10:14], "little") if len(data) >= 14 else 54
        bits_per_pixel = int.from_bytes(data[28:30], "little") if len(data) >= 30 else 0
        row_stride = ((width * bits_per_pixel + 31) // 32) * 4 if width and bits_per_pixel else 0
        channels = bits_per_pixel // 8 if bits_per_pixel in (24, 32) else 0
        samples: list[tuple[int, int, int]] = []
        dark = 0
        total = 0
        if pixel_offset > 0 and row_stride > 0 and channels and width and height:
            signed_height = int.from_bytes(data[22:26], "little", signed=True)
            top_down = signed_height < 0
            sample_width = min(width, 96)
            sample_height = min(abs(signed_height), 96)
            for grid_y in range(sample_height):
                y = grid_y * max(abs(signed_height) - 1, 1) // max(sample_height - 1, 1)
                source_y = y if top_down else abs(signed_height) - 1 - y
                row_start = pixel_offset + source_y * row_stride
                for grid_x in range(sample_width):
                    x = grid_x * max(width - 1, 1) // max(sample_width - 1, 1)
                    start = row_start + x * channels
                    pixel = data[start : start + channels]
                    if len(pixel) != channels:
                        continue
                    luminance = (pixel[0] * 0.114) + (pixel[1] * 0.587) + (pixel[2] * 0.299)
                    samples.append((pixel[0], pixel[1], pixel[2]))
                    dark += int(luminance < 245)
                    total += 1
        if not samples:
            sample = data[pixel_offset : pixel_offset + sample_limit] if len(data) > pixel_offset else data
            info["unique_sample_values"] = len(set(sample))
            info["likely_blank"] = info["unique_sample_values"] < 8
        else:
            info["unique_sample_values"] = len(set(samples))
            info["dark_pixel_ratio"] = round(dark / total, 6) if total else 0.0
            info["likely_blank"] = info["dark_pixel_ratio"] < 0.0005
    except Exception as exc:
        info["error"] = str(exc)

    return info


def inspect_image_preview(path: str | Path) -> dict[str, Any]:
    """Dispatch preview image inspection by suffix (PNG default, BMP supported)."""
    suffix = Path(path).suffix.lower()
    if suffix == ".bmp":
        return inspect_bmp_preview(path)
    return inspect_png_preview(path)


# ---------------------------------------------------------------------------
# 2. Deterministic Viewport Camera Control & Multi-Angle PNG Pack Capture
# ---------------------------------------------------------------------------


def clear_selection_for_preview(doc: Any) -> bool:
    """Clear active SelectSet highlights so selection overlays do not obscure model appearance."""
    if doc is None:
        return False
    select_set = getattr(doc, "SelectSet", None)
    if select_set is None:
        return False
    clear_fn = getattr(select_set, "Clear", None)
    if callable(clear_fn):
        try:
            clear_fn()
            return True
        except Exception:
            return False
    return False


def resolve_view_orientation(view_name: str | int) -> tuple[str, int]:
    """Resolve a view name alias or ViewOrientationTypeEnum integer."""
    if isinstance(view_name, int) and not isinstance(view_name, bool):
        return view_orientation_name(view_name), int(view_name)
    key = str(view_name or "iso_top_right").strip().lower().replace("-", "_").replace(" ", "_")
    if key not in STANDARD_VIEWS:
        raise ValueError(
            f"Unsupported view orientation '{view_name}'. Allowed: {sorted(STANDARD_VIEWS)}"
        )
    return key, STANDARD_VIEWS[key]


def set_standard_view(
    app: Any,
    view_name: str | int = "iso_top_right",
    *,
    fit: bool = True,
    display_mode: str | int | None = None,
) -> dict[str, Any]:
    """Orient and fit the active Inventor viewport camera deterministically.

    Verified TypeLib sequence:
    1. ``camera = app.ActiveView.Camera``
    2. ``camera.ViewOrientationType = <ViewOrientationTypeEnum>``
    3. ``camera.Fit()``
    4. ``camera.ApplyWithoutTransition()`` (fallback ``camera.Apply()``)
    5. ``active_view.Update()``
    """
    active_view = getattr(app, "ActiveView", None)
    if active_view is None:
        raise RuntimeError("No ActiveView is open in Autodesk Inventor.")
    camera = getattr(active_view, "Camera", None)
    if camera is None:
        raise RuntimeError("ActiveView does not expose Camera.")

    label, orientation_code = resolve_view_orientation(view_name)
    camera.ViewOrientationType = orientation_code
    if fit:
        camera.Fit()

    apply_fast = getattr(camera, "ApplyWithoutTransition", None)
    if callable(apply_fast):
        apply_fast()
    else:
        apply_fn = getattr(camera, "Apply", None)
        if callable(apply_fn):
            apply_fn()

    applied_mode: int | None = None
    if display_mode is not None:
        if isinstance(display_mode, int) and not isinstance(display_mode, bool):
            applied_mode = int(display_mode)
        else:
            mode_key = str(display_mode).strip().lower().replace("-", "_").replace(" ", "_")
            if mode_key not in DISPLAY_MODES:
                raise ValueError(
                    f"Unsupported display_mode '{display_mode}'. Allowed: {sorted(DISPLAY_MODES)}"
                )
            applied_mode = DISPLAY_MODES[mode_key]
        try:
            active_view.DisplayMode = applied_mode
        except Exception:
            pass

    update_fn = getattr(active_view, "Update", None)
    if callable(update_fn):
        try:
            update_fn()
        except Exception:
            pass

    return {
        "view": label,
        "orientation_enum": orientation_code,
        "fitted": bool(fit),
        "display_mode": applied_mode,
    }


_WORK_VISIBILITY_ATTRS = ("UserWorkPlanes", "UserWorkAxes", "UserWorkPoints")


@contextmanager
def _suppress_work_feature_visibility(doc: Any) -> Iterator[dict[str, bool]]:
    """Temporarily hide user WorkPlanes/WorkAxes/WorkPoints on ``doc.ObjectVisibility`` and always restore."""
    saved: dict[str, bool] = {}
    obj_vis = getattr(doc, "ObjectVisibility", None) if doc is not None else None
    if obj_vis is not None:
        for attr in _WORK_VISIBILITY_ATTRS:
            if hasattr(obj_vis, attr):
                try:
                    saved[attr] = bool(getattr(obj_vis, attr))
                    setattr(obj_vis, attr, False)
                except Exception:
                    pass
    try:
        yield saved
    finally:
        if obj_vis is not None and saved:
            for attr, original in saved.items():
                try:
                    setattr(obj_vis, attr, original)
                except Exception:
                    pass


def capture_view_png(
    app: Any,
    output_path: str | Path,
    *,
    view_name: str | int | None = None,
    width: int = 1600,
    height: int = 1000,
    doc: Any = None,
    fit: bool = True,
    clear_selection: bool = True,
    display_mode: str | int | None = None,
    workspace_root: str | Path | None = None,
) -> dict[str, Any]:
    """Capture a viewport PNG strictly inside ``CAD-Workspace\\Inventor`` with image inspection."""
    width_int = int(width)
    height_int = int(height)
    if width_int <= 0 or height_int <= 0:
        raise ValueError(
            f"Capture dimensions must be positive integers; got width={width_int}, height={height_int}."
        )

    out = Path(output_path)
    if out.suffix.lower() != ".png":
        out = out.with_suffix(".png")
    resolved = _resolve_workspace_path(out, workspace_root=workspace_root)

    target_doc = doc if doc is not None else getattr(app, "ActiveDocument", None)
    if target_doc is not None:
        activate_fn = getattr(target_doc, "Activate", None)
        if callable(activate_fn):
            try:
                activate_fn()
            except Exception:
                pass
        if clear_selection:
            clear_selection_for_preview(target_doc)

    active_view = getattr(app, "ActiveView", None)
    if active_view is None:
        raise RuntimeError("No ActiveView is open in Autodesk Inventor to capture.")

    camera_meta: dict[str, Any] = {"view": None, "orientation_enum": None, "fitted": False}
    resolved.parent.mkdir(parents=True, exist_ok=True)
    with _suppress_work_feature_visibility(target_doc):
        if view_name is not None:
            camera_meta = set_standard_view(app, view_name, fit=fit, display_mode=display_mode)
        elif fit:
            camera = getattr(active_view, "Camera", None)
            if camera is not None:
                try:
                    camera.Fit()
                    apply_fast = getattr(camera, "ApplyWithoutTransition", None)
                    if callable(apply_fast):
                        apply_fast()
                    else:
                        apply_fn = getattr(camera, "Apply", None)
                        if callable(apply_fn):
                            apply_fn()
                    camera_meta["fitted"] = True
                except Exception:
                    pass

        if clear_selection and target_doc is not None:
            clear_selection_for_preview(target_doc)

        with silent_operation(app):
            active_view.SaveAsBitmap(str(resolved), width_int, height_int)

    inspection = inspect_png_preview(resolved)
    ok = bool(inspection.get("exists")) and int(inspection.get("size_bytes") or 0) > 0
    return {
        "ok": ok,
        "output_path": str(resolved),
        "view": camera_meta.get("view") or "current",
        "orientation_enum": camera_meta.get("orientation_enum"),
        "requested_width": width_int,
        "requested_height": height_int,
        **inspection,
    }


def capture_review_views(
    app: Any,
    output_dir: str | Path,
    *,
    basename: str = "review",
    views: Sequence[str] | None = None,
    width: int = 1600,
    height: int = 1000,
    doc: Any = None,
    clear_selection: bool = True,
    display_mode: str | int | None = None,
    workspace_root: str | Path | None = None,
) -> dict[str, Any]:
    """Capture a deterministic multi-angle PNG inspection pack strictly inside CAD workspace."""
    resolved_dir = _resolve_workspace_path(output_dir, workspace_root=workspace_root)
    resolved_dir.mkdir(parents=True, exist_ok=True)
    view_list = list(views) if views else list(DEFAULT_REVIEW_VIEWS)
    safe_base = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(basename or "review").strip()) or "review"

    target_doc = doc if doc is not None else getattr(app, "ActiveDocument", None)
    previews: list[dict[str, Any]] = []
    with _suppress_work_feature_visibility(target_doc):
        for view_name in view_list:
            view_slug = str(view_name).strip().lower().replace(" ", "_")
            target_png = resolved_dir / f"{safe_base}_{view_slug}.png"
            entry = capture_view_png(
                app,
                target_png,
                view_name=view_name,
                width=width,
                height=height,
                doc=doc,
                fit=True,
                clear_selection=clear_selection,
                display_mode=display_mode,
                workspace_root=workspace_root,
            )
            previews.append(entry)

    all_created = bool(previews) and all(
        item.get("exists") and int(item.get("size_bytes") or 0) > 0 for item in previews
    )
    all_non_blank = all_created and all(not item.get("likely_blank") for item in previews)
    return {
        "ok": all_created,
        "output_dir": str(resolved_dir),
        "basename": safe_base,
        "views": view_list,
        "preview_paths": [item["path"] for item in previews],
        "previews": previews,
        "all_created": all_created,
        "all_non_blank": all_non_blank,
    }


# ---------------------------------------------------------------------------
# 3. Feature Tree Health & Model Summary
# ---------------------------------------------------------------------------


def _classify_feature_health(feature: Any) -> dict[str, Any]:
    """Read Inventor ``PartFeature.HealthStatus`` and ``Suppressed`` into normalized health."""
    raw_health = getattr(feature, "HealthStatus", None)
    suppressed = bool(getattr(feature, "Suppressed", False))
    health_code: int | None = None
    try:
        health_code = int(raw_health) if raw_health is not None else None
    except (TypeError, ValueError):
        health_code = None

    if suppressed or health_code == int(HealthStatusEnum.kSuppressedHealth):
        bucket = "suppressed"
    elif health_code in _HEALTHY_CODES:
        bucket = "healthy"
    elif health_code in _ERROR_HEALTH_CODES:
        bucket = "error"
    elif health_code in _WARNING_HEALTH_CODES:
        bucket = "warning"
    else:
        bucket = "unknown"

    return {
        "health_code": health_code,
        "health_name": health_status_name(health_code) if health_code is not None else "unknown",
        "health_status": bucket,
        "suppressed": suppressed,
    }


def collect_model_summary(doc: Any) -> dict[str, Any]:
    """Collect Inventor document identity, sick/comatose counters, and full feature-tree health."""
    doc_type = int(getattr(doc, "DocumentType", int(DocumentTypeEnum.kUnknownDocumentObject)))
    features: list[dict[str, Any]] = []
    feature_error: str | None = None

    comp_def = getattr(doc, "ComponentDefinition", None)
    features_col = getattr(comp_def, "Features", None) if comp_def is not None else None

    if features_col is not None:
        try:
            for idx, feat in iter_com_collection(features_col):
                obj_type = getattr(feat, "Type", None)
                try:
                    feat_kind = (
                        feature_object_type_name(int(obj_type))
                        if obj_type is not None
                        else "feature"
                    )
                except (TypeError, ValueError):
                    feat_kind = "feature"
                features.append(
                    {
                        "index": idx,
                        "name": str(getattr(feat, "Name", f"Feature{idx}") or f"Feature{idx}"),
                        "type": feat_kind,
                        **_classify_feature_health(feat),
                    }
                )
        except Exception as exc:
            feature_error = str(exc)

    def _safe_int(attr: str) -> int | None:
        val = getattr(doc, attr, None)
        if val is None:
            return None
        try:
            return int(val)
        except (TypeError, ValueError):
            return None

    summary: dict[str, Any] = {
        "title": str(getattr(doc, "DisplayName", "") or ""),
        "path": str(getattr(doc, "FullFileName", "") or ""),
        "type": doc_type,
        "document_type": document_type_name(doc_type),
        "dirty": bool(getattr(doc, "Dirty", False)),
        "requires_update": bool(getattr(doc, "RequiresUpdate", False)),
        "sick_nodes_count": _safe_int("_SickNodesCount"),
        "comatose_nodes_count": _safe_int("_ComatoseNodesCount"),
        "feature_count": len(features),
        "features": features,
        "faulty_features": [item for item in features if item["health_status"] == "error"],
        "warning_features": [item for item in features if item["health_status"] == "warning"],
        "suppressed_features": [item for item in features if item["health_status"] == "suppressed"],
        "unknown_feature_health": [item for item in features if item["health_status"] == "unknown"],
    }
    if feature_error:
        summary["feature_error"] = feature_error
    return summary


# ---------------------------------------------------------------------------
# 4. Coaxial Hole Grouping, B-Rep Geometry Measurements & DFM-Ready Evidence
# ---------------------------------------------------------------------------


def _unit_vector(values: Sequence[float]) -> list[float] | None:
    if len(values) < 3:
        return None
    vec = [float(values[i]) for i in range(3)]
    length = math.sqrt(sum(v * v for v in vec))
    if length <= 1e-12 or not math.isfinite(length):
        return None
    return [v / length for v in vec]


def _axis_distance_mm(
    point_mm: Sequence[float],
    origin_mm: Sequence[float],
    axis: Sequence[float],
) -> float:
    direction = _unit_vector(axis)
    if direction is None or len(point_mm) < 3 or len(origin_mm) < 3:
        return float("inf")
    offset = [float(point_mm[i]) - float(origin_mm[i]) for i in range(3)]
    projection = sum(offset[i] * direction[i] for i in range(3))
    perpendicular = [offset[i] - projection * direction[i] for i in range(3)]
    return math.sqrt(sum(v * v for v in perpendicular))


def group_coaxial_hole_segments(
    segments: Sequence[Mapping[str, Any]],
    position_tolerance_mm: float = 0.05,
    axis_tolerance: float = 1e-5,
) -> list[dict[str, Any]]:
    """Group coaxial cylindrical hole faces into simple or compound hole features (1-to-1 with sw_review)."""
    groups: list[dict[str, Any]] = []
    for segment in segments:
        axis = _unit_vector(segment.get("axis") or [])
        origin = segment.get("position_mm") or segment.get("center_mm") or segment.get("origin_mm") or []
        if axis is None or len(origin) < 3:
            continue
        matched = None
        for group in groups:
            group_axis = group["axis"]
            parallel = abs(sum(axis[i] * group_axis[i] for i in range(3)))
            distance = _axis_distance_mm(origin, group["position_mm"], group_axis)
            if abs(1.0 - parallel) <= axis_tolerance and distance <= position_tolerance_mm:
                matched = group
                break
        if matched is None:
            matched = {"position_mm": list(origin[:3]), "axis": axis, "segments": []}
            groups.append(matched)
        matched["segments"].append(dict(segment))

    normalized: list[dict[str, Any]] = []
    for group in groups:
        diameters = sorted(
            {round(float(item.get("diameter_mm", 0.0)), 6) for item in group["segments"]}
        )
        normalized.append(
            {
                "position_mm": [round(float(v), 6) for v in group["position_mm"]],
                "axis": [round(float(v), 9) for v in group["axis"]],
                "segment_count": len(group["segments"]),
                "diameters_mm": diameters,
                "feature_kind": "compound" if len(diameters) > 1 else "simple",
                "segments": group["segments"],
            }
        )
    return normalized


def collect_geometry_measurements(
    doc: Any,
    *,
    density_kg_m3: float | None = None,
    accuracy: str = "high",
) -> dict[str, Any]:
    """Read part/assembly B-Rep envelope, body counts, mass properties, and cylindrical holes in MMGS."""
    doc_type = int(getattr(doc, "DocumentType", int(DocumentTypeEnum.kUnknownDocumentObject)))
    measurements: dict[str, Any] = {
        "units": "mm",
        "measurement_source": "Autodesk Inventor API RangeBox + B-Rep cylindrical faces",
        "envelope_mm": None,
        "bounds": None,
        "size_mm": None,
        "solid_body_count": 0,
        "surface_body_count": 0,
        "total_body_count": 0,
        "mass_properties": {},
        "holes": [],
        "hole_count": 0,
        "hole_groups": [],
        "compound_holes": [],
        "slot_arc_candidates": [],
        "bosses": [],
        "cylindrical_faces": [],
        "topology": {"solids": 0, "surfaces": 0, "holes": 0, "cylindrical_faces": 0},
        "errors": [],
    }
    if doc_type not in (
        int(DocumentTypeEnum.kPartDocumentObject),
        int(DocumentTypeEnum.kAssemblyDocumentObject),
    ):
        measurements["unsupported_doc_type"] = document_type_name(doc_type)
        return measurements

    try:
        part_metrics = measure_part(
            doc,
            density_kg_m3=density_kg_m3,
            accuracy=accuracy,
            include_holes=(doc_type == int(DocumentTypeEnum.kPartDocumentObject)),
        )
    except Exception as exc:
        measurements["errors"].append(f"Failed to run inv_measure.measure_part: {exc}")
        return measurements

    bbox = part_metrics.get("bounding_box") or {}
    size_mm = bbox.get("size_mm")
    if isinstance(size_mm, list) and len(size_mm) == 3:
        measurements["envelope_mm"] = {
            "length": round(float(size_mm[0]), 6),
            "width": round(float(size_mm[1]), 6),
            "height": round(float(size_mm[2]), 6),
            "axis_order": "model_xyz",
        }
        measurements["size_mm"] = [round(float(v), 6) for v in size_mm]
        measurements["bounds"] = {
            "min": bbox.get("min_mm"),
            "max": bbox.get("max_mm"),
            "size": measurements["size_mm"],
        }

    measurements["solid_body_count"] = int(bbox.get("solid_body_count") or 0)
    measurements["surface_body_count"] = int(bbox.get("surface_body_count") or 0)
    measurements["total_body_count"] = int(bbox.get("total_body_count") or 0)
    measurements["mass_properties"] = part_metrics.get("mass_properties") or {}

    cyl = part_metrics.get("cylindrical_features") or {}
    holes = list(cyl.get("holes") or [])
    slot_arcs = list(cyl.get("slot_arc_candidates") or [])
    bosses = list(cyl.get("bosses") or [])
    cyl_faces = list(cyl.get("cylindrical_faces") or [])

    hole_groups = group_coaxial_hole_segments(holes)
    measurements["holes"] = holes
    measurements["hole_count"] = len(holes)
    measurements["hole_groups"] = hole_groups
    measurements["compound_holes"] = [
        group for group in hole_groups if group["feature_kind"] == "compound"
    ]
    measurements["slot_arc_candidates"] = slot_arcs
    measurements["bosses"] = bosses
    measurements["cylindrical_faces"] = cyl_faces
    measurements["topology"] = {
        "solids": measurements["solid_body_count"],
        "surfaces": measurements["surface_body_count"],
        "holes": len(holes),
        "cylindrical_faces": len(cyl_faces),
    }
    measurements["errors"] = list(part_metrics.get("errors") or [])
    return measurements


def build_inventor_brep_evidence(
    doc: Any,
    measurements: Mapping[str, Any] | None = None,
    *,
    source_artifact_path: str | Path | None = None,
) -> dict[str, Any]:
    """Build a DFM-ready ``inventor_brep`` payload directly consumable by ``scripts/dfm_review.py``.

    Matches every validation check in ``dfm_review._load_brep_evidence()``:
    - ``backend == "inventor_brep"``
    - ``producedThisRun is True``
    - ``sourceArtifact`` pointing to an existing ``.ipt`` file + matching 64-char ``sourceSha256``
    - ``measurements.units == "mm"``
    - ``measurements.measurement_source`` referencing both Inventor API and B-Rep
    - ``measurements.envelope_mm`` / ``bounds`` + ``topology``
    """
    geom = dict(measurements) if measurements is not None else collect_geometry_measurements(doc)
    raw_source = (
        str(source_artifact_path).strip()
        if source_artifact_path is not None and str(source_artifact_path).strip()
        else str(getattr(doc, "FullFileName", "") or "").strip()
    )

    artifact_str: str | None = None
    source_sha256: str | None = None
    ready_for_dfm = False
    binding_note: str | None = None

    if raw_source:
        candidate = _expand_path(raw_source)
        if candidate.is_file() and candidate.suffix.lower() == ".ipt":
            artifact_str = str(candidate)
            source_sha256 = _sha256_file(candidate)
            ready_for_dfm = geom.get("envelope_mm") is not None
        else:
            artifact_str = str(candidate)
            binding_note = (
                "Source .ipt artifact is not saved on disk yet; save the .ipt file and re-run "
                "review before passing inventor_brep into inv_dfm_review."
            )
    else:
        binding_note = (
            "Active document has no saved .ipt path; save inside CAD-Workspace\\Inventor "
            "before passing inventor_brep into inv_dfm_review."
        )

    evidence: dict[str, Any] = {
        "backend": "inventor_brep",
        "producedThisRun": True,
        "sourceArtifact": artifact_str,
        "sourceSha256": source_sha256,
        "readyForDfm": ready_for_dfm,
        "measurements": {
            "units": "mm",
            "measurement_source": geom.get(
                "measurement_source",
                "Autodesk Inventor API RangeBox + B-Rep cylindrical faces",
            ),
            "envelope_mm": geom.get("envelope_mm"),
            "bounds": geom.get("bounds"),
            "topology": geom.get("topology") or {},
            "hole_count": geom.get("hole_count", 0),
            "holes": geom.get("holes") or [],
            "errors": geom.get("errors") or [],
        },
    }
    if binding_note:
        evidence["bindingNote"] = binding_note
    return evidence


# ---------------------------------------------------------------------------
# 5. Drawing Layout & PDF Vector Text Review (1-to-1 Parity with sw_review.py)
# ---------------------------------------------------------------------------


def _pdf_text_overlap_candidate(text: str) -> bool:
    """Exclude single-character zone letters and page numbers from false PDF text overlap alerts."""
    compact = re.sub(r"\s+", "", str(text or "")).strip()
    return not (len(compact) == 1 and compact.isalnum())


def _import_pdf_parser() -> Any:
    try:
        import fitz  # type: ignore[import-untyped]

        return fitz
    except ImportError as first_error:
        configured = os.environ.get("INV_PYMUPDF_PATH") or os.environ.get("CADSTUDIO_PYMUPDF_PATH")
        if configured:
            candidate = str(Path(configured).expanduser().resolve())
            if Path(candidate).is_dir() and candidate not in sys.path:
                sys.path.insert(0, candidate)
            try:
                import fitz  # type: ignore[import-untyped]

                return fitz
            except ImportError:
                pass
        raise first_error


def _drawing_boxes_overlap(
    first: Mapping[str, Any] | None,
    second: Mapping[str, Any] | None,
    padding_m: float = 0.001,
) -> bool:
    if not first or not second:
        return False
    required = {"left", "bottom", "right", "top"}
    if not required <= set(first) or not required <= set(second):
        return False
    return not (
        float(first["right"]) + padding_m <= float(second["left"])
        or float(second["right"]) + padding_m <= float(first["left"])
        or float(first["top"]) + padding_m <= float(second["bottom"])
        or float(second["top"]) + padding_m <= float(first["bottom"])
    )


def review_drawing_layout(
    structure: Mapping[str, Any],
    *,
    padding_m: float = 0.001,
    preview_evidence: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Screen 2D drawing view, dimension, note, and title-block collisions (1-to-1 with sw_review)."""
    views = list(structure.get("views") or [])
    dimensions = list(structure.get("dimensions") or [])
    notes = list(structure.get("notes") or [])
    title_block = structure.get("title_block") or {}
    title_box = title_block.get("box")
    findings: list[dict[str, Any]] = []

    def add_finding(
        code: str,
        severity: str,
        first_kind: str,
        first_name: Any,
        second_kind: str,
        second_name: Any,
        *,
        evidence_source: str = "native",
        confidence: str = "high",
    ) -> None:
        findings.append(
            {
                "code": code,
                "severity": severity,
                "first": {"kind": first_kind, "name": str(first_name or "")},
                "second": {"kind": second_kind, "name": str(second_name or "")},
                "evidence_source": evidence_source,
                "confidence": confidence,
                "confirmed_collision": evidence_source == "native",
            }
        )

    for index, view in enumerate(views):
        for other in views[index + 1 :]:
            if _drawing_boxes_overlap(view.get("box"), other.get("box"), padding_m):
                add_finding("DRAWING_VIEW_OVERLAP", "fail", "view", view.get("name"), "view", other.get("name"))
        if _drawing_boxes_overlap(view.get("box"), title_box, padding_m):
            add_finding("DRAWING_VIEW_TITLE_BLOCK_INTRUSION", "fail", "view", view.get("name"), "title_block", "title_block")

    conf_rank = {"unavailable": 0, "low": 1, "medium": 2, "high": 3}
    for index, dimension in enumerate(dimensions):
        dim_source = dimension.get("box_source") or "native"
        dim_conf = dimension.get("box_confidence") or "high"
        dim_sev = "warning" if dim_source == "estimated" else "fail"
        for other in dimensions[index + 1 :]:
            if _drawing_boxes_overlap(dimension.get("box"), other.get("box"), padding_m):
                other_source = other.get("box_source") or "native"
                source = "estimated" if "estimated" in {dim_source, other_source} else "native"
                confidence = min((dim_conf, other.get("box_confidence") or "high"), key=lambda k: conf_rank.get(k, 0))
                add_finding(
                    "DRAWING_DIMENSION_TEXT_OVERLAP",
                    "warning" if source == "estimated" else "fail",
                    "dimension",
                    dimension.get("name"),
                    "dimension",
                    other.get("name"),
                    evidence_source=source,
                    confidence=confidence,
                )
        if _drawing_boxes_overlap(dimension.get("box"), title_box, padding_m):
            add_finding(
                "DRAWING_DIMENSION_TITLE_BLOCK_INTRUSION",
                dim_sev,
                "dimension",
                dimension.get("name"),
                "title_block",
                "title_block",
                evidence_source=dim_source,
                confidence=dim_conf,
            )
        for view in views:
            if dimension.get("view") == view.get("name"):
                continue
            if _drawing_boxes_overlap(dimension.get("box"), view.get("box"), padding_m):
                add_finding(
                    "DRAWING_DIMENSION_OTHER_VIEW_INTRUSION",
                    "warning",
                    "dimension",
                    dimension.get("name"),
                    "view",
                    view.get("name"),
                    evidence_source=dim_source,
                    confidence=dim_conf,
                )

    def same_sheet(first: Mapping[str, Any], second: Mapping[str, Any]) -> bool:
        s1 = str(first.get("sheet") or "")
        s2 = str(second.get("sheet") or "")
        return not s1 or not s2 or s1 == s2

    def evidence_for(item: Mapping[str, Any]) -> tuple[str, str, str]:
        source = str(item.get("box_source") or "native")
        confidence = str(item.get("box_confidence") or "high")
        return source, confidence, "warning" if source != "native" else "fail"

    def is_owner_view_label(note: Mapping[str, Any], view: Mapping[str, Any]) -> bool:
        if note.get("note_kind") == "view_label":
            owner_name = str(note.get("owner_view") or "")
            return bool(owner_name and owner_name == str(view.get("name") or ""))
        if str(note.get("text") or "").strip():
            return False
        overlapping_special = [
            item
            for item in views
            if item.get("type") in {2, 3}
            and same_sheet(note, item)
            and _drawing_boxes_overlap(note.get("box"), item.get("box"), padding_m)
        ]
        return len(overlapping_special) == 1 and overlapping_special[0] is view

    for index, note in enumerate(notes):
        note_source, note_conf, note_sev = evidence_for(note)
        if _drawing_boxes_overlap(note.get("box"), title_box, padding_m):
            add_finding(
                "DRAWING_NOTE_TITLE_BLOCK_INTRUSION",
                note_sev,
                "note",
                note.get("text"),
                "title_block",
                "title_block",
                evidence_source=note_source,
                confidence=note_conf,
            )
        for view in views:
            if is_owner_view_label(note, view):
                continue
            if same_sheet(note, view) and _drawing_boxes_overlap(note.get("box"), view.get("box"), padding_m):
                add_finding(
                    "DRAWING_NOTE_VIEW_INTRUSION",
                    note_sev,
                    "note",
                    note.get("text"),
                    "view",
                    view.get("name"),
                    evidence_source=note_source,
                    confidence=note_conf,
                )
        for dimension in dimensions:
            if same_sheet(note, dimension) and _drawing_boxes_overlap(note.get("box"), dimension.get("box"), padding_m):
                d_src = dimension.get("box_source") or "native"
                source = "estimated" if "estimated" in {note_source, d_src} else note_source if note_source != "native" else d_src
                confidence = min((note_conf, dimension.get("box_confidence") or "high"), key=lambda k: conf_rank.get(k, 0))
                add_finding(
                    "DRAWING_NOTE_DIMENSION_OVERLAP",
                    "warning" if source != "native" else "fail",
                    "note",
                    note.get("text"),
                    "dimension",
                    dimension.get("name"),
                    evidence_source=source,
                    confidence=confidence,
                )
        for other in notes[index + 1 :]:
            if same_sheet(note, other) and _drawing_boxes_overlap(note.get("box"), other.get("box"), padding_m):
                source = note_source if note_source != "native" else other.get("box_source") or "native"
                confidence = min((note_conf, other.get("box_confidence") or "high"), key=lambda k: conf_rank.get(k, 0))
                add_finding(
                    "DRAWING_NOTE_TEXT_OVERLAP",
                    "warning" if source != "native" else "fail",
                    "note",
                    note.get("text"),
                    "note",
                    other.get("text"),
                    evidence_source=source,
                    confidence=confidence,
                )

    view_boxes_complete = bool(views) and all(item.get("box") for item in views)
    dim_boxes_complete = not dimensions or all(item.get("box") for item in dimensions)
    note_boxes_complete = not notes or all(item.get("box") for item in notes)
    estimated_dims = [item for item in dimensions if item.get("box_source") == "estimated"]
    native_dims = [item for item in dimensions if (item.get("box_source") or "native") == "native"]
    rendered_dims = [item for item in dimensions if item.get("box_source") == "pdf_vector_text"]
    rendered_notes = [item for item in notes if item.get("box_source") == "pdf_vector_text"]
    confirmed_findings = [item for item in findings if item.get("confirmed_collision")]
    estimated_risks = [item for item in findings if not item.get("confirmed_collision")]
    previews = list(preview_evidence or [])
    pixel_preview_available = bool(previews) and all(
        item.get("exists") and not item.get("likely_blank") for item in previews
    )

    checks = [
        {"id": "drawing-view-count", "status": "pass" if len(views) >= 3 else "fail", "message": f"Read {len(views)} drawing views"},
        {"id": "drawing-view-boxes", "status": "pass" if view_boxes_complete else "warning", "message": "View bounding boxes complete" if view_boxes_complete else "View bounding box evidence incomplete"},
        {
            "id": "drawing-dimension-boxes",
            "status": "pass" if dim_boxes_complete and not estimated_dims else "warning",
            "message": (
                "No dimension entities read"
                if not dimensions
                else "Dimension text bounding boxes complete (Inventor native or PDF vector text)"
                if dim_boxes_complete and not estimated_dims
                else f"Inventor native boxes {len(native_dims)}/{len(dimensions)}, PDF text boxes {len(rendered_dims)}/{len(dimensions)}, conservative estimates {len(estimated_dims)}/{len(dimensions)}"
            ),
        },
        {"id": "drawing-title-block-box", "status": "pass" if title_box else "warning", "message": "Title block region available for collision checks" if title_box else "Missing title block region evidence"},
        {"id": "drawing-note-boxes", "status": "pass" if note_boxes_complete else "warning", "message": f"Note bounding boxes complete (PDF backfilled {len(rendered_notes)} items)" if note_boxes_complete else "Some notes lack bounding boxes; note collision check incomplete"},
        {
            "id": "drawing-layout-collisions",
            "status": "fail" if confirmed_findings else "warning" if estimated_risks else "pass",
            "message": (
                f"Confirmed collisions: {len(confirmed_findings)}, estimated risks: {len(estimated_risks)}"
                if findings
                else "No structured layout collision risks found"
            ),
        },
        {
            "id": "drawing-pixel-preview",
            "status": "pass" if pixel_preview_available else "warning",
            "message": "PNG/BMP preview exists and is non-blank for visual confirmation" if pixel_preview_available else "No usable image preview evidence provided",
        },
    ]

    if len(views) < 3:
        status = "blocked"
        error_code = "DRAWING_STANDARD_VIEWS_MISSING"
    elif confirmed_findings:
        status = "review_required"
        error_code = "DRAWING_LAYOUT_COLLISION_DETECTED"
    elif estimated_risks:
        status = "review_required"
        error_code = "DRAWING_LAYOUT_ESTIMATED_COLLISION_RISK"
    elif not view_boxes_complete or not dim_boxes_complete or not title_box or not note_boxes_complete:
        status = "review_required"
        error_code = "DRAWING_LAYOUT_EVIDENCE_INCOMPLETE"
    elif estimated_dims:
        status = "review_required"
        error_code = "DRAWING_LAYOUT_ESTIMATED_EVIDENCE_REQUIRES_VISUAL_REVIEW"
    else:
        status = "pass"
        error_code = None

    return {
        "status": status,
        "stage": "review",
        "checks": checks,
        "findings": findings,
        "evidence_summary": {
            "dimension_count": len(dimensions),
            "native_dimension_box_count": len(native_dims),
            "rendered_dimension_box_count": len(rendered_dims),
            "estimated_dimension_box_count": len(estimated_dims),
            "confirmed_collision_count": len(confirmed_findings),
            "estimated_collision_risk_count": len(estimated_risks),
            "pixel_preview_available": pixel_preview_available,
            "estimated_evidence_is_native": False,
        },
        "manual_review_required": status != "pass",
        "retryable": status != "pass",
        "error_code": error_code,
    }


def inspect_pdf_text_layout(
    path: str | Path,
    *,
    maximum_spans: int = 20000,
    minimum_overlap_area_pt2: float = 0.5,
) -> dict[str, Any]:
    """Read exported Inventor PDF vector text boxes and screen for text overlaps via PyMuPDF."""
    source = _expand_path(path)
    base: dict[str, Any] = {
        "status": "blocked",
        "stage": "pdf_text_layout",
        "path": str(source),
        "source": "inventor_pdf_vector_text",
        "native_com_bounding_box_available": False,
        "pages": [],
        "text_span_count": 0,
        "numeric_text_span_count": 0,
        "overlaps": [],
        "manual_review_required": True,
        "retryable": False,
        "error_code": None,
        "limitations": [
            "PDF text boxes are exported artifact evidence, not native Inventor DrawingDimension bounding boxes.",
            "Only overlaps among extractable vector text spans are checked; collisions with geometry or borders still require visual inspection.",
        ],
    }
    if source.suffix.lower() != ".pdf" or not source.is_file() or not 0 < source.stat().st_size <= 256 * 1024 * 1024:
        base.update({"error_code": "DRAWING_PDF_INVALID", "message": "PDF does not exist, is empty, or exceeds 256 MiB."})
        return base

    try:
        fitz = _import_pdf_parser()
    except ImportError:
        base.update(
            {
                "error_code": "DRAWING_PDF_TEXT_PARSER_MISSING",
                "message": "Missing PyMuPDF (fitz); install PyMuPDF to read PDF vector text bounding boxes.",
            }
        )
        return base

    spans: list[dict[str, Any]] = []
    try:
        with fitz.open(source) as document:
            for page_index, page in enumerate(document):
                page_spans: list[dict[str, Any]] = []
                payload = page.get_text("dict")
                for block in payload.get("blocks", []):
                    for line in block.get("lines", []):
                        for span in line.get("spans", []):
                            text = str(span.get("text") or "").strip()
                            box = list(span.get("bbox") or [])
                            if not text or len(box) != 4 or not all(math.isfinite(float(v)) for v in box):
                                continue
                            record = {
                                "page": page_index + 1,
                                "text": text,
                                "bboxPt": [float(v) for v in box],
                                "font": str(span.get("font") or ""),
                                "fontSizePt": float(span.get("size") or 0.0),
                                "dimensionCandidate": bool(_PDF_DIMENSION_TEXT.search(text)),
                            }
                            page_spans.append(record)
                            spans.append(record)
                            if len(spans) > maximum_spans:
                                raise ValueError(f"PDF text spans exceed safety limit {maximum_spans}.")
                base["pages"].append(
                    {
                        "page": page_index + 1,
                        "widthPt": float(page.rect.width),
                        "heightPt": float(page.rect.height),
                        "textSpans": page_spans,
                    }
                )
    except Exception as exc:
        base.update({"error_code": "DRAWING_PDF_TEXT_PARSE_FAILED", "message": str(exc), "retryable": True})
        return base

    overlaps: list[dict[str, Any]] = []
    for page in base["pages"]:
        ordered = sorted(page["textSpans"], key=lambda item: item["bboxPt"][0])
        active: list[dict[str, Any]] = []
        for current in ordered:
            x0, y0, x1, y1 = current["bboxPt"]
            active = [item for item in active if item["bboxPt"][2] > x0]
            for other in active:
                if not _pdf_text_overlap_candidate(other["text"]) or not _pdf_text_overlap_candidate(current["text"]):
                    continue
                ox0, oy0, ox1, oy1 = other["bboxPt"]
                w = min(x1, ox1) - max(x0, ox0)
                h = min(y1, oy1) - max(y0, oy0)
                area = w * h if w > 0 and h > 0 else 0.0
                if area > minimum_overlap_area_pt2:
                    overlaps.append(
                        {
                            "page": page["page"],
                            "firstText": other["text"],
                            "secondText": current["text"],
                            "intersectionAreaPt2": round(area, 6),
                            "confirmedGeometryOverlap": True,
                            "confirmedVisualDefect": False,
                            "evidenceSource": "pdf_vector_text_bbox",
                        }
                    )
            active.append(current)

    base.update(
        {
            "status": "review_required",
            "text_span_count": len(spans),
            "numeric_text_span_count": sum(1 for item in spans if item["dimensionCandidate"]),
            "overlaps": overlaps,
            "error_code": "DRAWING_PDF_TEXT_OVERLAP_RISK" if overlaps else None,
            "message": "No vector text extracted from PDF." if not spans else "PDF vector text bounding boxes read.",
        }
    )
    if not spans:
        base["error_code"] = "DRAWING_PDF_VECTOR_TEXT_MISSING"
    return base


# ---------------------------------------------------------------------------
# 6. Full Model Review Report Builder, Rule Scorer & Persistence
# ---------------------------------------------------------------------------


def evaluate_review_report(report: Mapping[str, Any]) -> dict[str, Any]:
    """Score a structured Inventor review report and align verdict with ``scripts/core/verification.py``."""
    checks = report.get("checks") or {}
    previews = list(report.get("previews") or [])
    expected_outputs = list(report.get("expected_outputs") or [])
    issues: list[dict[str, Any]] = []
    recommendations: list[str] = []
    score = 100
    hard_fail = False
    blocked = False

    def add_issue(code: str, severity: str, message: str, recommendation: str, penalty: int) -> None:
        nonlocal score, hard_fail, blocked
        issues.append({"code": code, "severity": severity, "message": message})
        recommendations.append(recommendation)
        score -= penalty
        if severity == "fail":
            hard_fail = True
        elif severity == "blocked":
            blocked = True

    if not checks.get("model_available"):
        add_issue(
            "model_missing",
            "blocked",
            "No Autodesk Inventor document object is available for review.",
            "Attach to Inventor and open or create a valid .ipt/.iam/.idw document.",
            50,
        )

    if checks.get("rebuild_succeeded") is False:
        add_issue(
            "rebuild_failed",
            "fail",
            "Document Update2(True) failed; geometry state cannot be confirmed.",
            "Resolve feature errors in Autodesk Inventor, update, and re-run review.",
            40,
        )

    summary = report.get("model") or {}
    if summary.get("faulty_features"):
        names = ", ".join(item.get("name", "?") for item in summary["faulty_features"])
        add_issue(
            "feature_errors_present",
            "fail",
            f"Feature tree contains unhealthy/error feature(s): {names}.",
            "Repair or rollback failing features listed in model.faulty_features and re-update.",
            35,
        )
    if (summary.get("sick_nodes_count") or 0) > 0:
        add_issue(
            "sick_nodes_present",
            "fail",
            f"Document reports {summary['sick_nodes_count']} sick browser node(s).",
            "Inspect failing sketches/features in the Inventor browser and resolve sick nodes.",
            30,
        )
    if (summary.get("comatose_nodes_count") or 0) > 0:
        add_issue(
            "comatose_nodes_present",
            "warn",
            f"Document reports {summary['comatose_nodes_count']} comatose node(s).",
            "Check suppressed or unreferenced features in the Inventor browser.",
            8,
        )
    if summary.get("warning_features") or summary.get("unknown_feature_health"):
        add_issue(
            "feature_health_review_required",
            "warn",
            "One or more features report warning or unknown health status.",
            "Inspect warning_features and unknown_feature_health in the review report.",
            8,
        )
    if summary.get("suppressed_features"):
        add_issue(
            "suppressed_features_present",
            "warn",
            f"Feature tree contains {len(summary['suppressed_features'])} suppressed feature(s).",
            "Confirm suppressed features are intentional before manufacturing release.",
            4,
        )

    doc_type = summary.get("type")
    cad_spec = report.get("cad_spec") or {}
    envelope = cad_spec.get("envelope_mm")
    if doc_type == int(DocumentTypeEnum.kPartDocumentObject):
        if cad_spec.get("solid_body_count", 0) == 0:
            add_issue(
                "no_solid_body",
                "fail",
                "PartDocument contains 0 solid bodies (empty or surface-only part).",
                "Verify base extrusion/revolve completed cleanly and produced a solid body.",
                35,
            )
        if envelope:
            try:
                vals = [float(envelope[k]) for k in ("length", "width", "height")]
                valid = all(math.isfinite(v) and v >= 0.0 for v in vals) and any(v > 1e-6 for v in vals)
            except (KeyError, TypeError, ValueError):
                valid = False
            if not valid:
                add_issue(
                    "degenerate_envelope",
                    "fail",
                    "Part B-Rep envelope is degenerate or non-finite.",
                    "Verify that a valid non-zero solid body exists.",
                    35,
                )
        else:
            add_issue(
                "envelope_unavailable",
                "warn",
                "Part bounding box envelope could not be measured.",
                "Ensure the part contains measurable SurfaceBodies and re-run review.",
                12,
            )

    interference = report.get("interference")
    if interference:
        if interference.get("status") == "blocked":
            add_issue(
                "interference_check_blocked",
                "warn",
                "Failed to read assembly interference evidence.",
                "Verify full component resolution and assembly state.",
                8,
            )
        elif interference.get("interference_count"):
            add_issue(
                "interference_detected",
                "warn",
                f"Assembly interference detected ({interference['interference_count']} pair(s)); inspect volume and components.",
                "Confirm whether interference is an intentional press fit; otherwise fix constraints.",
                20,
            )

    sketch_quality = report.get("sketch_quality")
    if sketch_quality and sketch_quality.get("status") not in {"pass", None}:
        sev = "fail" if sketch_quality.get("status") == "fail" else "warn"
        add_issue(
            "sketch_quality_review_required",
            sev,
            f"Modeling sketch audit returned status='{sketch_quality.get('status')}'.",
            "Check PlanarSketch constraint status, Ground/Fix overuse, and open contours via inv_check_sketch_quality.",
            15 if sev == "fail" else 10,
        )

    if checks.get("previews_created") is False:
        add_issue(
            "previews_missing",
            "fail",
            "Multi-angle PNG preview images were not generated successfully.",
            "Verify ActiveView, SaveAsBitmap, and CAD-Workspace\\Inventor directory permissions.",
            35,
        )

    if checks.get("previews_created") and not checks.get("previews_not_blank"):
        add_issue(
            "previews_blank",
            "fail",
            "At least one captured PNG preview appears blank.",
            "Check that the model is non-empty, not stuck in sketch edit mode, and Camera.Fit() succeeded.",
            35,
        )

    if checks.get("expected_outputs_exist") is False:
        add_issue(
            "expected_outputs_missing",
            "fail",
            "One or more declared expected output files are missing or zero-byte.",
            "Verify inv_export / inv_save_document paths and translator activation.",
            30,
        )

    if checks.get("expected_outputs_exist") is None:
        add_issue(
            "expected_outputs_not_declared",
            "warn",
            "Expected deliverable outputs were not declared; file completeness was not verified.",
            "Pass expected_outputs (e.g. .ipt, .step, .stl) when calling run_review().",
            5,
        )

    if not checks.get("feature_summary_available"):
        add_issue(
            "feature_summary_unavailable",
            "warn",
            "Unable to read PartFeatures summary.",
            "Verify ComponentDefinition.Features accessibility on the active document.",
            8,
        )

    if previews and len(previews) < 2:
        add_issue(
            "too_few_previews",
            "warn",
            "Too few preview angles captured to thoroughly verify 3D geometry.",
            "Capture at least four views: iso_top_right, front, top, and right.",
            8,
        )

    for preview in previews:
        if preview.get("exists") and int(preview.get("size_bytes") or 0) < 2048:
            add_issue(
                "preview_file_too_small",
                "warn",
                f"Preview image file is suspiciously small ({preview.get('size_bytes')} bytes): {preview.get('path')}",
                "Inspect the PNG and re-capture at 1600x1000 if truncated.",
                5,
            )
        if preview.get("width") and preview.get("height"):
            if int(preview["width"]) < 640 or int(preview["height"]) < 480:
                add_issue(
                    "preview_resolution_low",
                    "warn",
                    f"Preview image resolution is low ({preview['width']}x{preview['height']}): {preview.get('path')}",
                    "Capture review views at 1600x1000 resolution or higher.",
                    4,
                )

    for output in expected_outputs:
        if output.get("exists") and int(output.get("size_bytes") or 0) < 64:
            add_issue(
                "output_file_too_small",
                "warn",
                f"Expected output file is unusually small ({output.get('size_bytes')} bytes): {output.get('path')}",
                "Verify the exported file is not an empty stub.",
                6,
            )

    score = max(0, min(100, score))
    if blocked:
        status = "blocked"
    elif hard_fail:
        status = "fail"
    elif issues:
        status = "warn"
    else:
        status = "pass"

    # Normalize verdict via scripts/core/verification.py for guaranteed governance alignment
    normalized_checks = [
        {"id": item["code"], "status": item["severity"], "message": item["message"]}
        for item in issues
    ]
    verdict = core_verify(
        capability_id="inv_review",
        reviewer_result={
            "status": status,
            "checks": normalized_checks,
            "manual_review_required": True,
            "manual_review_reason": (
                "Rule-based scoring catches geometric/health failures; visually inspect the "
                "captured multi-angle PNGs to confirm shape, proportions, and features match design intent."
            ),
        },
    )

    return {
        "status": status,
        "verification_status": verdict.status.value,
        "score": score,
        "issues": issues,
        "recommendations": list(dict.fromkeys(recommendations)),
        "manual_review_required": True,
        "manual_review_reason": (
            "Rule-based scoring catches obvious geometry/health defects; inspect the captured "
            "PNG views to visually confirm the 3D model matches engineering intent."
        ),
    }


def build_review_report(
    app: Any,
    doc: Any,
    output_dir: str | Path,
    *,
    basename: str = "review",
    views: Sequence[str] | None = None,
    expected_outputs: Sequence[str | Path] | None = None,
    width: int = 1600,
    height: int = 1000,
    capture_views: bool = True,
    density_kg_m3: float | None = None,
    workspace_root: str | Path | None = None,
) -> dict[str, Any]:
    """Execute full Inventor model health, sketch, metrology, iProperty, and visual PNG audit."""
    resolved_dir = _resolve_workspace_path(output_dir, workspace_root=workspace_root)
    resolved_dir.mkdir(parents=True, exist_ok=True)

    target_doc = doc if doc is not None else getattr(app, "ActiveDocument", None)
    rebuild_ok = False
    rebuild_error: str | None = None

    if target_doc is not None:
        with silent_operation(app):
            try:
                update2 = getattr(target_doc, "Update2", None)
                if callable(update2):
                    res = update2(True)
                    rebuild_ok = True if res is None else bool(res)
                else:
                    update_fn = getattr(target_doc, "Update", None)
                    if callable(update_fn):
                        update_fn()
                    rebuild_ok = True
            except Exception as exc:
                rebuild_ok = False
                rebuild_error = str(exc)

    summary = collect_model_summary(target_doc) if target_doc is not None else {}
    doc_type = summary.get("type")

    geometry = (
        collect_geometry_measurements(target_doc, density_kg_m3=density_kg_m3)
        if target_doc is not None
        else {"units": "mm", "envelope_mm": None, "errors": ["No document available."]}
    )

    sketch_quality: dict[str, Any] | None = None
    if target_doc is not None and doc_type == int(DocumentTypeEnum.kPartDocumentObject):
        try:
            sketch_quality = inspect_model_sketches(target_doc, check_profiles=True)
        except Exception as exc:
            sketch_quality = {"status": "blocked", "error": str(exc)}

    interference: dict[str, Any] | None = None
    if target_doc is not None and doc_type == int(DocumentTypeEnum.kAssemblyDocumentObject):
        try:
            interference = inspect_interference(target_doc, app=app)
        except Exception as exc:
            interference = {"status": "blocked", "errors": [str(exc)]}

    iproperties_summary: dict[str, Any] | None = None
    if target_doc is not None:
        try:
            iproperties_summary = read_all_properties(target_doc, include_empty=False)
        except Exception as exc:
            iproperties_summary = {"ok": False, "error": str(exc)}

    previews: list[dict[str, Any]] = []
    preview_paths: list[str] = []
    preview_capture_error: str | None = None
    if capture_views and target_doc is not None:
        try:
            capture_pack = capture_review_views(
                app,
                resolved_dir,
                basename=basename,
                views=views,
                width=width,
                height=height,
                doc=target_doc,
                workspace_root=workspace_root,
            )
            previews = capture_pack["previews"]
            preview_paths = capture_pack["preview_paths"]
        except Exception as exc:
            preview_capture_error = str(exc)

    expected = [_file_info(path) for path in (expected_outputs or [])]

    # Bind inventor_brep sourceArtifact to saved .ipt path (or matching expected .ipt output)
    ipt_candidate: str | Path | None = None
    for item in expected:
        if item.get("exists") and str(item.get("path", "")).lower().endswith(".ipt"):
            ipt_candidate = item["path"]
            break
    inventor_brep = (
        build_inventor_brep_evidence(target_doc, geometry, source_artifact_path=ipt_candidate)
        if target_doc is not None
        else None
    )

    checks: dict[str, Any] = {
        "rebuild_succeeded": rebuild_ok,
        "model_available": target_doc is not None,
        "previews_created": (
            bool(previews) and all(item.get("exists") and int(item.get("size_bytes") or 0) > 0 for item in previews)
            if capture_views
            else None
        ),
        "previews_not_blank": (
            bool(previews) and all(not item.get("likely_blank") for item in previews)
            if capture_views
            else None
        ),
        "expected_outputs_exist": (
            all(item["exists"] and item["size_bytes"] > 0 for item in expected)
            if expected
            else None
        ),
        "feature_summary_available": "feature_error" not in summary and target_doc is not None,
        "geometry_measurements_available": geometry.get("envelope_mm") is not None,
        "geometry_measurements_error_free": not geometry.get("errors"),
        "feature_errors_absent": not summary.get("faulty_features") and (summary.get("sick_nodes_count") or 0) == 0,
        "solid_body_present": (
            geometry.get("solid_body_count", 0) > 0
            if doc_type == int(DocumentTypeEnum.kPartDocumentObject)
            else None
        ),
    }

    review_notes = [
        "Visually inspect every captured multi-angle PNG to confirm main body, proportions, orientation, hole piercing, and absence of floating or intersecting bodies.",
        "If previews_not_blank is false, verify the model is non-empty, exit sketch edit mode, and confirm Camera.Fit() + SaveAsBitmap succeeded.",
        "inventor_brep evidence is structured for direct consumption by inv_dfm_review once the .ipt document is saved inside CAD-Workspace\\Inventor.",
    ]

    report: dict[str, Any] = {
        "model": summary,
        "cad_spec": geometry,
        "inventor_brep": inventor_brep,
        "sketch_quality": sketch_quality,
        "interference": interference,
        "iproperties": iproperties_summary,
        "previews": previews,
        "preview_paths": preview_paths,
        "expected_outputs": expected,
        "checks": checks,
        "review_notes": review_notes,
    }
    if rebuild_error:
        report["rebuild_error"] = rebuild_error
    if preview_capture_error:
        report["preview_capture_error"] = preview_capture_error

    report["evaluation"] = evaluate_review_report(report)
    return report


def write_review_report(
    report: Mapping[str, Any],
    output_path: str | Path,
    *,
    workspace_root: str | Path | None = None,
) -> str:
    """Write ``*_review_report.json`` strictly inside ``CAD-Workspace\\Inventor``."""
    resolved = _resolve_workspace_path(output_path, workspace_root=workspace_root)
    resolved.parent.mkdir(parents=True, exist_ok=True)
    resolved.write_text(
        json.dumps(report, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return str(resolved)


def write_markdown_summary(
    report: Mapping[str, Any],
    output_path: str | Path,
    *,
    workspace_root: str | Path | None = None,
) -> str:
    """Write a concise English Markdown review summary strictly inside ``CAD-Workspace\\Inventor``."""
    resolved = _resolve_workspace_path(output_path, workspace_root=workspace_root)
    resolved.parent.mkdir(parents=True, exist_ok=True)

    evaluation = report.get("evaluation") or {}
    checks = report.get("checks") or {}
    model = report.get("model") or {}
    cad_spec = report.get("cad_spec") or {}
    envelope = cad_spec.get("envelope_mm") or {}
    mass_props = cad_spec.get("mass_properties") or {}

    lines = [
        "# Autodesk Inventor Review Summary",
        "",
        f"- Document: `{model.get('title', 'unknown')}` (`{model.get('document_type', 'unknown')}`)",
        f"- Status: `{evaluation.get('status', 'unknown')}` (verification: `{evaluation.get('verification_status', 'unknown')}`)",
        f"- Score: `{evaluation.get('score', 0)}` / 100",
        f"- Manual visual review required: `{evaluation.get('manual_review_required', True)}`",
    ]
    if envelope:
        lines.append(
            f"- Envelope (mm): `{envelope.get('length')} x {envelope.get('width')} x {envelope.get('height')}` "
            f"(solids: `{cad_spec.get('solid_body_count', 0)}`, holes: `{cad_spec.get('hole_count', 0)}`)"
        )
    if mass_props.get("mass_g") is not None:
        lines.append(
            f"- Mass: `{mass_props.get('mass_g')} g` (`{mass_props.get('mass_kg')} kg`, material: `{mass_props.get('material')}`)"
        )

    lines.extend(["", "## Checks", ""])
    for key, value in checks.items():
        lines.append(f"- `{key}`: `{value}`")

    lines.extend(["", "## Issues", ""])
    issues = evaluation.get("issues") or []
    if issues:
        for issue in issues:
            lines.append(f"- `{issue.get('severity')}` `{issue.get('code')}`: {issue.get('message')}")
    else:
        lines.append("- No rule-based issues detected.")

    lines.extend(["", "## Recommendations", ""])
    recommendations = evaluation.get("recommendations") or []
    if recommendations:
        for item in recommendations:
            lines.append(f"- {item}")
    else:
        lines.append("- Inspect captured multi-angle PNG views to visually confirm geometry.")

    lines.extend(["", "## Previews", ""])
    previews = report.get("previews") or []
    if previews:
        for preview in previews:
            lines.append(
                f"- `{preview.get('view', 'view')}`: `{preview.get('path')}` "
                f"({preview.get('width')}x{preview.get('height')}, blank=`{preview.get('likely_blank')}`)"
            )
    else:
        lines.append("- No preview images captured.")

    resolved.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return str(resolved)


def run_review(
    app: Any,
    doc: Any,
    output_dir: str | Path,
    *,
    basename: str = "review",
    views: Sequence[str] | None = None,
    expected_outputs: Sequence[str | Path] | None = None,
    width: int = 1600,
    height: int = 1000,
    capture_views: bool = True,
    density_kg_m3: float | None = None,
    workspace_root: str | Path | None = None,
) -> tuple[dict[str, Any], str]:
    """Run one-shot Inventor model review, writing PNGs, ``*_review_report.json``, and ``*_review_summary.md``."""
    resolved_dir = _resolve_workspace_path(output_dir, workspace_root=workspace_root)
    safe_base = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(basename or "review").strip()) or "review"

    report = build_review_report(
        app,
        doc,
        output_dir=resolved_dir,
        basename=safe_base,
        views=views,
        expected_outputs=expected_outputs,
        width=width,
        height=height,
        capture_views=capture_views,
        density_kg_m3=density_kg_m3,
        workspace_root=workspace_root,
    )
    report_path = write_review_report(
        report,
        resolved_dir / f"{safe_base}_review_report.json",
        workspace_root=workspace_root,
    )
    summary_path = write_markdown_summary(
        report,
        resolved_dir / f"{safe_base}_review_summary.md",
        workspace_root=workspace_root,
    )
    report["report_path"] = report_path
    report["summary_path"] = summary_path
    write_review_report(report, report_path, workspace_root=workspace_root)
    return report, report_path


# ---------------------------------------------------------------------------
# CLI Entry Point
# ---------------------------------------------------------------------------


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run Autodesk Inventor model health audit, capture multi-angle PNG views, and emit review_report.json."
    )
    parser.add_argument("--file", help="Optional .ipt/.iam file to open; omit to review the active document.")
    parser.add_argument("--output-dir", required=True, help="Output directory strictly inside CAD-Workspace\\Inventor.")
    parser.add_argument("--basename", default="review", help="Output filename prefix.")
    parser.add_argument(
        "--views",
        default="iso_top_right,front,top,right",
        help="Comma-separated view orientations (e.g. iso_top_right,iso_top_left,front,top,right,bottom,back).",
    )
    parser.add_argument("--width", type=int, default=1600, help="PNG width in pixels.")
    parser.add_argument("--height", type=int, default=1000, help="PNG height in pixels.")
    parser.add_argument("--expected", action="append", default=[], help="Expected deliverable path (repeatable).")
    parser.add_argument("--fail-on-warn", action="store_true", help="Exit with code 1 when evaluation status is warn.")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    app = connect_inventor(allow_launch=False)
    doc = getattr(app, "ActiveDocument", None)
    if args.file:
        with silent_operation(app):
            doc = app.Documents.Open(str(_expand_path(args.file)), True)
    if doc is None:
        raise RuntimeError("No active Autodesk Inventor document available for review.")

    views = [item.strip() for item in args.views.split(",") if item.strip()]
    report, report_path = run_review(
        app,
        doc,
        output_dir=args.output_dir,
        basename=args.basename,
        views=views,
        expected_outputs=args.expected,
        width=args.width,
        height=args.height,
    )
    evaluation = report["evaluation"]
    print(f"Report: {report_path}")
    print(f"Summary: {report.get('summary_path')}")
    print(f"Status: {evaluation['status']} ({evaluation['verification_status']}) / Score: {evaluation['score']}")
    if evaluation["issues"]:
        print("Issues:")
        for issue in evaluation["issues"]:
            print(f"- [{issue['severity']}] {issue['code']}: {issue['message']}")
    if evaluation["status"] in {"fail", "blocked"}:
        return 2
    if args.fail_on_warn and evaluation["status"] == "warn":
        return 1
    return 0


__all__ = [
    "DEFAULT_REVIEW_VIEWS",
    "DISPLAY_MODES",
    "FULL_REVIEW_VIEWS",
    "STANDARD_VIEWS",
    "build_inventor_brep_evidence",
    "build_review_report",
    "capture_review_views",
    "capture_view_png",
    "clear_selection_for_preview",
    "collect_geometry_measurements",
    "collect_model_summary",
    "evaluate_review_report",
    "group_coaxial_hole_segments",
    "inspect_bmp_preview",
    "inspect_image_preview",
    "inspect_pdf_text_layout",
    "inspect_png_preview",
    "resolve_view_orientation",
    "review_drawing_layout",
    "run_review",
    "set_standard_view",
    "validate_hole_positions",
    "write_markdown_summary",
    "write_review_report",
]


if __name__ == "__main__":
    raise SystemExit(main())
