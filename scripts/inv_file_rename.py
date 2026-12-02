"""Autodesk Inventor Reference-Safe File Rename, Part Rename-Copy & Assembly Tree Clone Engine.

1-to-1 functional port of SolidWorks ``sw_file_rename.py`` + ``sw_rename_copy.py`` +
``sw_assembly_rename.py`` adapted natively to Autodesk Inventor (2021-2027, Major 25-31):
- Read-only property-based rename preview (``{PropertyName}`` templates, prefix/suffix, or
  explicit mapping) with full Windows filename validation, reserved-name blocking, and
  cross-file / destination collision checks BEFORE touching disk (``dry_run=True``).
- Reference-safe single/batch part rename-copy (``.ipt``) strictly inside
  ``CAD-Workspace\\Inventor``, verifying SHA-256 integrity, source immutability, geometry
  snapshots (volume ``mm^3`` and bounding box ``mm``), and optional ``Part Number`` sync.
- Reference-safe assembly tree clone & batch rename (``.iam`` + child ``.ipt``/``.iam`` +
  associated ``.idw``/``.dwg``) with topological closure validation (children before parents,
  drawings after referenced models), updating references natively via TypeLib-verified
  Inventor COM:
  * ``ComponentOccurrence.Replace(FileName, ReplaceAll)``
  * ``FileDescriptor.ReplaceReference(FullFileName)`` (``Document.File.ReferencedFileDescriptors``)
  * Legacy ``ReferencedFileDescriptor.PutLogicalFileNameUsingFull(FullFileName)`` fallback
  * ``Document.Update2(True)`` + zero-broken-link (``ReferenceMissing == False``) check
  * Optional ``Design Tracking Properties`` ``Part Number`` iProperty synchronization.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import string
from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:
    from inv_connect import (
        ensure_inside_cad_workspace,
        get_cad_workspace_root,
        iter_com_collection,
        silent_operation,
    )
    from inv_delivery import collect_dependency_graph
    from inv_document_data import (
        PROPERTY_SET_DESIGN_TRACKING_NAME,
        PROPERTY_SET_USER_DEFINED_NAME,
        read_property,
        set_properties,
    )
    from inv_enums import DocumentTypeEnum
    from inv_measure import collect_bounding_box, collect_mass_properties
except ImportError:
    from .inv_connect import (  # type: ignore[no-redef]
        ensure_inside_cad_workspace,
        get_cad_workspace_root,
        iter_com_collection,
        silent_operation,
    )
    from .inv_delivery import collect_dependency_graph  # type: ignore[no-redef]
    from .inv_document_data import (  # type: ignore[no-redef]
        PROPERTY_SET_DESIGN_TRACKING_NAME,
        PROPERTY_SET_USER_DEFINED_NAME,
        read_property,
        set_properties,
    )
    from .inv_enums import DocumentTypeEnum  # type: ignore[no-redef]
    from .inv_measure import collect_bounding_box, collect_mass_properties  # type: ignore[no-redef]


NATIVE_EXTENSIONS: frozenset[str] = frozenset({".ipt", ".iam", ".idw", ".dwg"})
MODEL_EXTENSIONS: frozenset[str] = frozenset({".ipt", ".iam"})
DRAWING_EXTENSIONS: frozenset[str] = frozenset({".idw", ".dwg"})

INVALID_NAME_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
RESERVED_NAME_RE = re.compile(
    r"^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?$",
    re.IGNORECASE,
)


# ---------------------------------------------------------------------------
# 1. Template Parsing, Filename Validation & Pure Planning (sw_file_rename)
# ---------------------------------------------------------------------------


def template_fields(template: str) -> list[str]:
    """Extract and validate simple ``{PropertyName}`` placeholders from a naming template."""
    if not isinstance(template, str) or not template or len(template) > 200:
        raise ValueError("Template must be a string of 1..200 characters.")
    fields: list[str] = []
    try:
        parts = list(string.Formatter().parse(template))
    except ValueError as exc:
        raise ValueError("Invalid template braces.") from exc
    for _, name, fmt, conversion in parts:
        if name is None:
            continue
        if not name or any(ch in name for ch in ".[]{}\\/") or fmt or conversion:
            raise ValueError(
                "Template only supports simple property placeholders; attribute access, "
                "format specs, and conversions are unsupported."
            )
        if name not in fields:
            fields.append(name)
    if not fields or len(fields) > 32:
        raise ValueError("Template requires 1..32 property placeholders.")
    return fields


def is_valid_filename(name: str) -> bool:
    """Return True iff ``name`` is a safe, non-reserved single-segment Windows filename."""
    return bool(
        name
        and len(name) <= 180
        and Path(name).name == name
        and not name.startswith("~$")
        and not INVALID_NAME_RE.search(name)
        and name not in {".", ".."}
        and not name.endswith((" ", "."))
        and not RESERVED_NAME_RE.match(name)
    )


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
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


def _open_doc_checked(app: Any, path: Path, *, visible: bool = False) -> tuple[Any, bool]:
    """Open ``path`` if not already open in Inventor; return ``(doc, opened_here)``."""
    resolved = path.resolve()
    docs = getattr(app, "Documents", None)
    if docs is None:
        raise RuntimeError("Inventor Application.Documents collection is unavailable.")

    # Check if already open by normalized path
    try:
        for _idx, existing in iter_com_collection(docs):
            full = str(getattr(existing, "FullFileName", "") or "").strip()
            if full and Path(full).resolve() == resolved:
                return existing, False
    except Exception:
        pass

    with silent_operation(app):
        doc = docs.Open(str(resolved), bool(visible))
    if doc is None:
        raise RuntimeError(f"Inventor Documents.Open returned None for '{resolved}'.")
    return doc, True


def _close_if_owned(doc: Any, opened_here: bool) -> None:
    if not opened_here or doc is None:
        return
    close_fn = getattr(doc, "Close", None)
    if callable(close_fn):
        try:
            close_fn(True)  # SkipSave=True
        except Exception:
            pass


def _read_any_property(doc: Any, prop_name: str) -> str:
    """Read an iProperty from standard sets first, then User Defined Properties."""
    try:
        res = read_property(doc, prop_name)
        if res.get("exists") and res.get("value") is not None:
            return str(res["value"]).strip()
    except Exception:
        pass
    try:
        res_u = read_property(doc, prop_name, property_set=PROPERTY_SET_USER_DEFINED_NAME)
        if res_u.get("exists") and res_u.get("value") is not None:
            return str(res_u["value"]).strip()
    except Exception:
        pass
    return ""


def collect_property_entries(
    app: Any,
    folder: str | Path,
    properties: Sequence[str] = (),
) -> list[dict[str, Any]]:
    """Collect native Inventor files in ``folder`` and read requested iProperties read-only."""
    root = Path(os.path.expandvars(str(folder))).expanduser().resolve()
    if not root.is_dir():
        raise ValueError(f"Input directory not found: {root}")

    files = sorted(
        (
            p
            for p in root.iterdir()
            if not p.name.startswith("~$")
            and p.is_file()
            and not p.is_symlink()
            and p.suffix.casefold() in NATIVE_EXTENSIONS
        ),
        key=lambda p: p.name.casefold(),
    )
    if len(files) > 2000:
        raise ValueError("File count exceeds 2000; split preview into smaller batches.")

    entries: list[dict[str, Any]] = []
    for path in files:
        values: dict[str, str] = {}
        if properties and app is not None:
            doc, opened_here = _open_doc_checked(app, path, visible=False)
            try:
                for prop_name in properties:
                    val = _read_any_property(doc, prop_name)
                    if val:
                        values[prop_name] = val
            finally:
                _close_if_owned(doc, opened_here)
        entries.append({"path": str(path), "properties": values})
    return entries


def plan_renames(
    entries: Sequence[Mapping[str, Any]],
    template: str | None = None,
    *,
    prefix: str = "",
    suffix: str = "",
    mapping: Mapping[str, str] | None = None,
    output_dir: str | Path | None = None,
    overwrite: bool = False,
) -> list[dict[str, Any]]:
    """Generate a dry-run rename/copy plan with full collision and Windows-name validation.

    Supports three mutually compatible naming modes:
    1. Explicit ``mapping`` (keyed by full path, filename, or stem -> new filename or stem)
    2. ``template`` with ``{PropertyName}`` placeholders (1:1 parity with ``sw_file_rename``)
    3. ``prefix`` / ``suffix`` applied around each file's stem.

    Never touches disk or modifies CAD documents.
    """
    if len(entries) > 2000:
        raise ValueError("File count exceeds 2000; split preview into smaller batches.")

    fields = template_fields(template) if template is not None else []
    explicit_map: dict[str, str] = {
        str(k).casefold(): str(v).strip() for k, v in (mapping or {}).items()
    }
    target_dir = (
        Path(os.path.expandvars(str(output_dir))).expanduser().resolve()
        if output_dir is not None
        else None
    )

    originals_by_dir: dict[str, set[str]] = {}
    for entry in entries:
        p = Path(str(entry.get("path", "")))
        originals_by_dir.setdefault(str(p.parent).casefold(), set()).add(p.name.casefold())

    plans: list[dict[str, Any]] = []
    for entry in entries:
        path = Path(str(entry.get("path", "")))
        ext = path.suffix
        ext_l = ext.casefold()
        props = entry.get("properties") if isinstance(entry.get("properties"), Mapping) else {}

        plan: dict[str, Any] = {
            "source": str(path),
            "old_name": path.name,
            "new_name": "",
            "target_path": "",
            "status": "blocked",
            "reason": "",
        }

        if ext_l not in NATIVE_EXTENSIONS:
            plan["reason"] = f"Unsupported Autodesk Inventor native file type: '{ext}'."
            plans.append(plan)
            continue

        # Resolve target filename candidate
        mapped = (
            explicit_map.get(str(path).casefold())
            or explicit_map.get(path.name.casefold())
            or explicit_map.get(path.stem.casefold())
        )
        if mapped:
            candidate = mapped if Path(mapped).suffix else f"{mapped}{ext}"
        elif template is not None:
            missing = [key for key in fields if key not in props or not str(props[key]).strip()]
            if missing:
                plan["reason"] = "Missing properties: " + ", ".join(missing)
                plans.append(plan)
                continue
            rendered = template.format_map({key: str(props[key]).strip() for key in fields})
            candidate = f"{prefix}{rendered}{suffix}{ext}"
        else:
            candidate = f"{prefix}{path.stem}{suffix}{ext}"

        plan["new_name"] = candidate
        dest_dir = target_dir if target_dir is not None else path.parent
        dest_path = dest_dir / candidate
        plan["target_path"] = str(dest_path)

        if not is_valid_filename(candidate):
            plan["reason"] = "Target filename is invalid or a Windows reserved name."
        elif Path(candidate).suffix.casefold() != ext_l:
            plan["reason"] = f"Target extension '{Path(candidate).suffix}' does not match source '{ext}'."
        elif target_dir is None and candidate.casefold() == path.name.casefold():
            plan.update(status="unchanged", reason="Filename unchanged.")
        elif target_dir is None and candidate.casefold() in originals_by_dir.get(str(path.parent).casefold(), set()):
            plan["reason"] = "Target name conflicts with an existing file in the source directory."
        elif target_dir is not None and dest_path.exists() and not overwrite:
            plan["reason"] = f"Target file already exists in output_dir and overwrite=False: {dest_path.name}"
        else:
            plan["status"] = "planned"

        plans.append(plan)

    # Detect cross-file target collisions across planned entries
    proposed = Counter(
        str(item["target_path"]).casefold()
        for item in plans
        if item["status"] in {"planned", "unchanged"} and item["target_path"]
    )
    for plan in plans:
        if plan["status"] == "planned" and proposed[str(plan["target_path"]).casefold()] > 1:
            plan.update(status="blocked", reason="Target name conflict across multiple files.")

    return plans


# ---------------------------------------------------------------------------
# 2. Single-Part & Batch Part Rename-Copy (sw_rename_copy.py 1:1 parity)
# ---------------------------------------------------------------------------


def prepare_part_copy_plan(plans: Sequence[Mapping[str, Any]]) -> list[dict[str, str]]:
    """Validate a part rename-copy plan before touching Inventor or disk."""
    if not isinstance(plans, (list, tuple)) or not 1 <= len(plans) <= 100:
        raise ValueError("Part copy plan must contain 1..100 .ipt entries.")
    result: list[dict[str, str]] = []
    sources: set[str] = set()
    targets: set[str] = set()
    for row in plans:
        if not isinstance(row, Mapping) or row.get("status") not in {"planned", "unchanged"}:
            raise ValueError("Part copy plan contains blocked or invalid entries.")
        raw_source, new_name = row.get("source"), row.get("new_name")
        if not isinstance(raw_source, str) or not raw_source or not isinstance(new_name, str):
            raise ValueError("Invalid source path or target filename.")
        source = Path(os.path.expandvars(raw_source)).expanduser().absolute()
        if (
            source.name.startswith("~$")
            or source.is_symlink()
            or not source.is_file()
            or source.suffix.casefold() != ".ipt"
        ):
            raise ValueError(f"Only existing non-symlink .ipt part files are supported: {source}")
        if not is_valid_filename(new_name) or Path(new_name).suffix.casefold() != ".ipt":
            raise ValueError(f"Target must be a valid .ipt filename: {new_name!r}")
        src_resolved = source.resolve()
        skey, tkey = str(src_resolved).casefold(), new_name.casefold()
        if skey in sources or tkey in targets:
            raise ValueError("Duplicate source file or target filename in part copy plan.")
        sources.add(skey)
        targets.add(tkey)
        result.append({"source": str(src_resolved), "new_name": new_name})
    return result


def _part_geometry_snapshot(doc: Any) -> dict[str, Any]:
    """Capture volume (mm^3) and bounding box (mm) for copy verification."""
    mass = collect_mass_properties(doc)
    bbox = collect_bounding_box(doc)
    vol = mass.get("volume_mm3")
    size = bbox.get("size_mm")
    return {
        "volume_mm3": float(vol) if isinstance(vol, (int, float)) and math.isfinite(float(vol)) else None,
        "size_mm": [float(v) for v in size] if isinstance(size, list) and len(size) == 3 else None,
        "solid_bodies": int(bbox.get("solid_body_count", 0) or 0),
    }


def _snapshots_match(expected: Mapping[str, Any], actual: Mapping[str, Any]) -> bool:
    v1, v2 = expected.get("volume_mm3"), actual.get("volume_mm3")
    if v1 is not None and v2 is not None:
        if not math.isclose(float(v1), float(v2), rel_tol=1e-6, abs_tol=1e-4):
            return False
    s1, s2 = expected.get("size_mm"), actual.get("size_mm")
    if isinstance(s1, list) and isinstance(s2, list) and len(s1) == 3 and len(s2) == 3:
        if any(not math.isclose(a, b, rel_tol=1e-6, abs_tol=1e-4) for a, b in zip(s1, s2)):
            return False
    return True


def rename_copy_parts(
    app: Any,
    plans: Sequence[Mapping[str, Any]],
    output_dir: str | Path,
    *,
    dry_run: bool = False,
    sync_part_number: bool = False,
    verify_geometry: bool = True,
    overwrite: bool = False,
    workspace_root: str | Path | None = None,
) -> dict[str, Any]:
    """Copy and rename ``.ipt`` parts strictly inside ``CAD-Workspace\\Inventor``.

    Leaves all source files completely unmodified (verified by SHA-256).
    When ``dry_run=True``, returns the exact ``old -> new`` path map and collision
    audit without creating directories or modifying disk.
    """
    entries = prepare_part_copy_plan(plans)
    target = _resolve_workspace_path(output_dir, workspace_root=workspace_root)

    collisions: list[dict[str, Any]] = []
    path_map: list[dict[str, str]] = []
    for item in entries:
        src = Path(item["source"])
        dest = (target / item["new_name"]).resolve()
        if src.resolve() == dest:
            collisions.append(
                {"source": str(src), "target": str(dest), "reason": "Destination matches source path."}
            )
        elif dest.exists() and not overwrite:
            collisions.append(
                {"source": str(src), "target": str(dest), "reason": "Destination already exists and overwrite=False."}
            )
        path_map.append({"old_path": str(src), "new_path": str(dest), "new_name": item["new_name"]})

    if dry_run:
        return {
            "ok": not collisions,
            "dry_run": True,
            "status": "planned" if not collisions else "blocked",
            "output_dir": str(target),
            "file_count": len(path_map),
            "path_map": path_map,
            "collisions": collisions,
            "sync_part_number": bool(sync_part_number),
            "review_required": True,
        }

    if collisions:
        raise FileExistsError(
            f"Part rename-copy blocked by {len(collisions)} collision(s): {collisions[0]['reason']}"
        )

    target.mkdir(parents=True, exist_ok=True)
    report: dict[str, Any] = {
        "ok": False,
        "dry_run": False,
        "status": "blocked",
        "review_required": True,
        "output_dir": str(target),
        "outputs": [],
        "attempts": [],
        "error": None,
        "limitations": [
            "Source files are preserved unmodified and verified via SHA-256.",
            "External assemblies referencing source parts are not altered by standalone part rename-copy.",
        ],
    }

    try:
        for item in entries:
            source = Path(item["source"])
            dest = target / item["new_name"]
            attempt: dict[str, Any] = {
                "source": str(source),
                "target": str(dest),
                "status": "attempting",
            }
            report["attempts"].append(attempt)

            before_hash = _sha256_file(source)
            src_snapshot: dict[str, Any] | None = None
            if app is not None and verify_geometry:
                src_doc, opened_src = _open_doc_checked(app, source, visible=False)
                try:
                    src_snapshot = _part_geometry_snapshot(src_doc)
                finally:
                    _close_if_owned(src_doc, opened_src)

            shutil.copy2(source, dest)
            if not dest.is_file() or dest.stat().st_size == 0:
                raise RuntimeError(f"Copied .ipt file is missing or empty: {dest}")

            copied_hash = _sha256_file(dest)
            if _sha256_file(source) != before_hash or copied_hash != before_hash:
                raise RuntimeError("Source file changed or copy SHA-256 mismatch.")

            part_number_synced: str | None = None
            actual_snapshot: dict[str, Any] | None = None
            if app is not None and (verify_geometry or sync_part_number):
                copy_doc, opened_copy = _open_doc_checked(app, dest, visible=False)
                try:
                    if sync_part_number:
                        new_pn = dest.stem
                        set_properties(
                            copy_doc,
                            {"Part Number": new_pn},
                            app=app,
                            property_set=PROPERTY_SET_DESIGN_TRACKING_NAME,
                            save=False,
                        )
                        update2 = getattr(copy_doc, "Update2", None)
                        if callable(update2):
                            update2(True)
                        with silent_operation(app):
                            copy_doc.Save()
                        part_number_synced = new_pn
                        copied_hash = _sha256_file(dest)

                    if verify_geometry:
                        actual_snapshot = _part_geometry_snapshot(copy_doc)
                        if src_snapshot is not None and not _snapshots_match(src_snapshot, actual_snapshot):
                            raise RuntimeError(
                                f"Reopened copy geometry mismatch for '{dest.name}': "
                                f"expected={src_snapshot}, actual={actual_snapshot}"
                            )
                finally:
                    _close_if_owned(copy_doc, opened_copy)

            report["outputs"].append(
                {
                    "source": str(source),
                    "source_sha256": before_hash,
                    "path": str(dest),
                    "sha256": copied_hash,
                    "part_number_synced": part_number_synced,
                    "geometry": actual_snapshot,
                }
            )
            attempt["status"] = "verified"

        report["ok"] = True
        report["status"] = "review_required"
    except Exception as exc:
        report["error"] = f"{type(exc).__name__}: {exc}"
        if report["attempts"] and report["attempts"][-1]["status"] == "attempting":
            report["attempts"][-1]["status"] = "blocked"

    manifest_path = target / "copy_manifest.json"
    manifest_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    report["manifest"] = str(manifest_path)
    return report


# ---------------------------------------------------------------------------
# 3. Reference-Safe Assembly Tree Rename / Clone (sw_assembly_rename parity)
# ---------------------------------------------------------------------------


def prepare_assembly_plan(
    root: str | Path,
    plans: Sequence[Mapping[str, Any]],
    *,
    allow_drawings: bool = True,
) -> list[dict[str, str]]:
    """Validate an explicit assembly tree rename/copy plan before touching Inventor or disk."""
    root_path = Path(os.path.expandvars(str(root))).expanduser().resolve(strict=True)
    if not root_path.is_file() or root_path.suffix.casefold() != ".iam":
        raise ValueError(f"Root document must be an existing .iam assembly: {root_path}")
    if not isinstance(plans, (list, tuple)) or not 1 <= len(plans) <= 200:
        raise ValueError("Assembly plan must contain 1..200 files.")

    allowed_exts = NATIVE_EXTENSIONS if allow_drawings else MODEL_EXTENSIONS
    result: list[dict[str, str]] = []
    sources: set[str] = set()
    targets: set[str] = set()
    original_names: set[str] = set()

    for row in plans:
        if not isinstance(row, Mapping) or row.get("status") not in {"planned", "unchanged"}:
            raise ValueError("Assembly plan contains invalid or blocked entries.")
        raw_src, new_name = row.get("source"), row.get("new_name")
        if not isinstance(raw_src, str) or not raw_src or not isinstance(new_name, str):
            raise ValueError("Source path and target filename must be non-empty strings.")
        src_path = Path(os.path.expandvars(raw_src)).expanduser().absolute()
        if src_path.is_symlink() or not src_path.is_file() or src_path.name.startswith("~$"):
            raise ValueError(f"Source file missing, symlink, or lock file: {src_path}")
        ext = src_path.suffix.casefold()
        if ext not in allowed_exts:
            raise ValueError(f"Unsupported file extension '{ext}' in assembly plan.")
        if not is_valid_filename(new_name) or Path(new_name).suffix.casefold() != ext:
            raise ValueError(f"Target filename '{new_name}' is invalid or mismatches extension '{ext}'.")
        src_resolved = src_path.resolve(strict=True)
        skey, tkey = str(src_resolved).casefold(), new_name.casefold()
        if skey in sources or tkey in targets:
            raise ValueError("Duplicate source file or target filename in assembly plan.")
        if src_resolved.name.casefold() in original_names:
            raise ValueError(
                f"Duplicate source filename '{src_resolved.name}'; Inventor may collide open documents."
            )
        sources.add(skey)
        targets.add(tkey)
        original_names.add(src_resolved.name.casefold())
        result.append({"source": str(src_resolved), "new_name": new_name})

    if str(root_path).casefold() not in sources:
        raise ValueError("Assembly plan must include the root .iam assembly.")
    return result


def validate_reference_graph(
    root: str | Path,
    entries: Sequence[Mapping[str, str]],
    dependencies: Mapping[str, Sequence[str]],
) -> list[str]:
    """Validate reference closure & acyclicity; return bottom-up topological order (children first).

    Associated ``.idw`` / ``.dwg`` drawings referencing models inside the plan are
    ordered after the models they reference so every model copy exists before drawing
    references are re-pointed.
    """
    by_key = {
        str(Path(item["source"]).resolve()).casefold(): str(Path(item["source"]).resolve())
        for item in entries
    }
    root_key = str(Path(root).resolve()).casefold()
    if len(by_key) != len(entries) or root_key not in by_key:
        raise ValueError("Duplicate source file or root assembly missing from plan.")

    graph: dict[str, list[str]] = {}
    for parent, children in dependencies.items():
        pkey = str(Path(parent).resolve()).casefold()
        if pkey not in by_key or pkey in graph or not isinstance(children, (list, tuple)):
            raise ValueError(f"Invalid reference dependency map entry for '{parent}'.")
        resolved_children: list[str] = []
        for child in children:
            if not isinstance(child, str) or not Path(child).is_absolute():
                raise ValueError(f"Reference path must be an absolute path: {child!r}")
            ckey = str(Path(child).resolve()).casefold()
            if ckey not in by_key:
                raise ValueError(f"Referenced child '{child}' is not included in the rename plan.")
            if ckey != pkey and ckey not in resolved_children:
                resolved_children.append(ckey)
        graph[pkey] = resolved_children

    if set(graph) != set(by_key):
        missing = sorted(set(by_key) - set(graph))
        raise ValueError(f"Every file in the plan must have a confirmed reference list; missing: {missing}")

    state: dict[str, int] = {}
    order: list[str] = []

    def visit(key: str) -> None:
        if state.get(key) == 1:
            raise ValueError(f"Circular reference detected involving '{by_key[key]}'.")
        if state.get(key) == 2:
            return
        state[key] = 1
        for child in graph[key]:
            visit(child)
        state[key] = 2
        order.append(by_key[key])

    visit(root_key)
    # Also visit any associated drawings whose references lie inside the plan closure
    for key, path_str in by_key.items():
        if Path(path_str).suffix.casefold() in DRAWING_EXTENSIONS and state.get(key) != 2:
            visit(key)

    if len(order) != len(by_key):
        orphans = [by_key[k] for k in by_key if state.get(k) != 2]
        raise ValueError(f"Plan contains files outside the root assembly/drawing closure: {orphans}")

    return order


def _collect_direct_references(doc: Any) -> list[str]:
    """Collect direct referenced file paths from an open Inventor document."""
    source_key = str(Path(str(getattr(doc, "FullFileName", "") or "")).resolve()).casefold() if getattr(doc, "FullFileName", None) else ""
    paths: list[str] = []
    seen: set[str] = set()

    def _add(raw: str) -> None:
        cleaned = str(raw or "").strip()
        if not cleaned:
            return
        p = Path(cleaned).expanduser()
        if not p.is_absolute() or not p.is_file():
            raise ValueError(f"Referenced file missing or non-absolute: {cleaned!r}")
        resolved = str(p.resolve())
        key = resolved.casefold()
        if key != source_key and key not in seen:
            seen.add(key)
            paths.append(resolved)

    # Prefer Document.File.ReferencedFileDescriptors (direct references)
    file_obj = getattr(doc, "File", None)
    fdescs = getattr(file_obj, "ReferencedFileDescriptors", None) if file_obj is not None else None
    if fdescs is not None and int(getattr(fdescs, "Count", 0) or 0) > 0:
        for _idx, fd in iter_com_collection(fdescs):
            rpath = str(getattr(fd, "ResolvedFullFileName", "") or getattr(fd, "FullFileName", "") or "").strip()
            if rpath:
                _add(rpath)
        return paths

    # Fallback: Document.ReferencedDocumentDescriptors
    ddescs = getattr(doc, "ReferencedDocumentDescriptors", None)
    if ddescs is not None and int(getattr(ddescs, "Count", 0) or 0) > 0:
        for _idx, dd in iter_com_collection(ddescs):
            rpath = str(getattr(dd, "FullDocumentName", "") or "").strip()
            if rpath:
                _add(rpath)
        return paths

    # Fallback: Document.ReferencedDocuments (direct)
    rdocs = getattr(doc, "ReferencedDocuments", None)
    if rdocs is not None and int(getattr(rdocs, "Count", 0) or 0) > 0:
        for _idx, rdoc in iter_com_collection(rdocs):
            rpath = str(getattr(rdoc, "FullFileName", "") or "").strip()
            if rpath:
                _add(rpath)
        return paths

    return paths


def _replace_references_in_document(
    app: Any,
    doc: Any,
    replacements_by_old_key: Mapping[str, str],
) -> dict[str, Any]:
    """Update child references inside an open copied ``.iam`` or ``.idw`` document via Inventor COM.

    Uses:
    1. ``ComponentOccurrence.Replace(new_path, True)`` for assembly occurrences matching old paths
    2. ``FileDescriptor.ReplaceReference(new_path)`` on ``doc.File.ReferencedFileDescriptors``
    3. Legacy ``ReferencedFileDescriptor.PutLogicalFileNameUsingFull(new_path)`` fallback
    4. ``Document.Update2(True)`` + broken-link verification (``ReferenceMissing == False``).
    """
    replaced_events: list[dict[str, str]] = []
    replaced_old_keys: set[str] = set()

    doc_type = int(getattr(doc, "DocumentType", int(DocumentTypeEnum.kUnknownDocumentObject)))

    # Path A: Assembly ComponentOccurrence.Replace(new_path, ReplaceAll=True)
    if doc_type == int(DocumentTypeEnum.kAssemblyDocumentObject):
        comp_def = getattr(doc, "ComponentDefinition", None)
        occurrences = getattr(comp_def, "Occurrences", None) if comp_def is not None else None
        if occurrences is not None:
            for _idx, occ in iter_com_collection(occurrences):
                ref_path = ""
                occ_def = getattr(occ, "Definition", None)
                occ_doc = getattr(occ_def, "Document", None) if occ_def is not None else None
                if occ_doc is not None:
                    ref_path = str(getattr(occ_doc, "FullFileName", "") or "").strip()
                if not ref_path:
                    dd = getattr(occ, "ReferencedDocumentDescriptor", None)
                    ref_path = str(getattr(dd, "FullDocumentName", "") or "").strip()
                if not ref_path:
                    continue
                old_key = str(Path(ref_path).resolve()).casefold()
                new_path = replacements_by_old_key.get(old_key)
                if new_path and old_key not in replaced_old_keys:
                    replace_fn = getattr(occ, "Replace", None)
                    if callable(replace_fn):
                        with silent_operation(app):
                            replace_fn(str(new_path), True)
                        replaced_old_keys.add(old_key)
                        replaced_events.append(
                            {
                                "method": "ComponentOccurrence.Replace",
                                "old_reference": str(Path(ref_path).resolve()),
                                "new_reference": str(new_path),
                            }
                        )

    # Path B: Document.File.ReferencedFileDescriptors -> FileDescriptor.ReplaceReference(new_path)
    file_obj = getattr(doc, "File", None)
    fdescs = getattr(file_obj, "ReferencedFileDescriptors", None) if file_obj is not None else None
    if fdescs is not None:
        for _idx, fdesc in iter_com_collection(fdescs):
            ref_path = str(
                getattr(fdesc, "ResolvedFullFileName", "")
                or getattr(fdesc, "FullFileName", "")
                or ""
            ).strip()
            if not ref_path:
                continue
            old_key = str(Path(ref_path).resolve()).casefold()
            new_path = replacements_by_old_key.get(old_key)
            if new_path and old_key not in replaced_old_keys:
                rep_fn = getattr(fdesc, "ReplaceReference", None)
                if callable(rep_fn):
                    with silent_operation(app):
                        rep_fn(str(new_path))
                    replaced_old_keys.add(old_key)
                    replaced_events.append(
                        {
                            "method": "FileDescriptor.ReplaceReference",
                            "old_reference": str(Path(ref_path).resolve()),
                            "new_reference": str(new_path),
                        }
                    )

    # Path C: Legacy Document.ReferencedFileDescriptors -> PutLogicalFileNameUsingFull(new_path)
    legacy_descs = getattr(doc, "ReferencedFileDescriptors", None)
    if legacy_descs is not None:
        for _idx, rdesc in iter_com_collection(legacy_descs):
            ref_path = str(getattr(rdesc, "FullFileName", "") or "").strip()
            if not ref_path:
                continue
            old_key = str(Path(ref_path).resolve()).casefold()
            new_path = replacements_by_old_key.get(old_key)
            if new_path and old_key not in replaced_old_keys:
                put_fn = getattr(rdesc, "PutLogicalFileNameUsingFull", None)
                if callable(put_fn):
                    with silent_operation(app):
                        put_fn(str(new_path))
                    replaced_old_keys.add(old_key)
                    replaced_events.append(
                        {
                            "method": "ReferencedFileDescriptor.PutLogicalFileNameUsingFull",
                            "old_reference": str(Path(ref_path).resolve()),
                            "new_reference": str(new_path),
                        }
                    )

    # Verify all expected child references were replaced
    unreplaced = [
        old_key for old_key in replacements_by_old_key if old_key not in replaced_old_keys
    ]
    if unreplaced:
        raise RuntimeError(
            f"Failed to replace {len(unreplaced)} reference(s) in '{getattr(doc, 'FullFileName', '')}': {unreplaced}"
        )

    # Rebuild and check for broken links
    update2 = getattr(doc, "Update2", None)
    if callable(update2):
        update2(True)

    broken_links: list[str] = []
    if fdescs is not None:
        for _idx, fdesc in iter_com_collection(fdescs):
            if bool(getattr(fdesc, "ReferenceMissing", False)):
                broken_links.append(str(getattr(fdesc, "FullFileName", "") or ""))

    ddescs = getattr(doc, "ReferencedDocumentDescriptors", None)
    if ddescs is not None:
        for _idx, dd in iter_com_collection(ddescs):
            if bool(getattr(dd, "ReferenceMissing", False)):
                name = str(getattr(dd, "FullDocumentName", "") or "")
                if name and name not in broken_links:
                    broken_links.append(name)

    if broken_links:
        raise RuntimeError(
            f"Broken reference(s) detected after replacement in '{getattr(doc, 'FullFileName', '')}': {broken_links}"
        )

    return {
        "replacements": replaced_events,
        "broken_links": broken_links,
    }


def build_assembly_rename_plan(
    app: Any,
    root: str | Path,
    *,
    output_dir: str | Path | None = None,
    prefix: str = "",
    suffix: str = "",
    mapping: Mapping[str, str] | None = None,
    template: str | None = None,
    include_drawings: bool = True,
    overwrite: bool = False,
    dependencies_override: Mapping[str, Sequence[str]] | None = None,
) -> dict[str, Any]:
    """Inspect an assembly tree and generate a complete dry-run rename & reference-update plan."""
    root_path = Path(os.path.expandvars(str(root))).expanduser().resolve(strict=True)
    if not root_path.is_file() or root_path.suffix.casefold() != ".iam":
        raise ValueError(f"Root document must be an existing .iam assembly: {root_path}")

    dependencies: dict[str, list[str]] = {}
    all_files: list[Path] = [root_path]
    seen_files: set[str] = {str(root_path).casefold()}

    if dependencies_override is not None:
        for parent, children in dependencies_override.items():
            p_res = Path(os.path.expandvars(str(parent))).expanduser().resolve()
            if str(p_res).casefold() not in seen_files:
                seen_files.add(str(p_res).casefold())
                all_files.append(p_res)
            c_list: list[str] = []
            for ch in children:
                c_res = Path(os.path.expandvars(str(ch))).expanduser().resolve()
                c_list.append(str(c_res))
                if str(c_res).casefold() not in seen_files:
                    seen_files.add(str(c_res).casefold())
                    all_files.append(c_res)
            dependencies[str(p_res)] = c_list
        for f in all_files:
            dependencies.setdefault(str(f), [])
    else:
        if app is None:
            raise RuntimeError(
                "An Inventor Application connection is required to inspect assembly dependencies "
                "(or pass dependencies_override for offline planning)."
            )
        root_doc, opened_root = _open_doc_checked(app, root_path, visible=False)
        try:
            dep_info = collect_dependency_graph(root_doc, include_drawings=include_drawings)
            candidate_paths = [
                root_path,
                *(Path(p).resolve() for p in dep_info["dependencies"]),
                *(Path(p).resolve() for p in (dep_info["associated_drawings"] if include_drawings else ())),
            ]
            for cp in candidate_paths:
                key = str(cp).casefold()
                if key not in seen_files:
                    seen_files.add(key)
                    all_files.append(cp)

            dependencies[str(root_path)] = _collect_direct_references(root_doc)
        finally:
            _close_if_owned(root_doc, opened_root)

        for fp in all_files:
            if str(fp) in dependencies:
                continue
            if fp.suffix.casefold() == ".ipt":
                dependencies[str(fp)] = []
                continue
            sub_doc, opened_sub = _open_doc_checked(app, fp, visible=False)
            try:
                dependencies[str(fp)] = _collect_direct_references(sub_doc)
            finally:
                _close_if_owned(sub_doc, opened_sub)

    # Read properties if a template is specified
    fields = template_fields(template) if template is not None else []
    entries: list[dict[str, Any]] = []
    for fp in all_files:
        props: dict[str, str] = {}
        if fields and app is not None:
            d, opened = _open_doc_checked(app, fp, visible=False)
            try:
                for fn in fields:
                    val = _read_any_property(d, fn)
                    if val:
                        props[fn] = val
            finally:
                _close_if_owned(d, opened)
        entries.append({"path": str(fp), "properties": props})

    plans = plan_renames(
        entries,
        template=template,
        prefix=prefix,
        suffix=suffix,
        mapping=mapping,
        output_dir=output_dir,
        overwrite=overwrite,
    )

    blocked = [p for p in plans if p["status"] == "blocked"]
    order: list[str] = []
    reference_update_plan: list[dict[str, Any]] = []

    if not blocked:
        prepared = prepare_assembly_plan(root_path, plans, allow_drawings=include_drawings)
        order = validate_reference_graph(root_path, prepared, dependencies)
        target_by_src_key = {
            str(Path(p["source"]).resolve()).casefold(): str(p["target_path"]) for p in plans
        }
        for src in order:
            refs = dependencies.get(src, [])
            if refs:
                reference_update_plan.append(
                    {
                        "parent_source": src,
                        "parent_target": target_by_src_key[Path(src).resolve().as_posix().lower()]
                        if Path(src).resolve().as_posix().lower() in target_by_src_key
                        else target_by_src_key[str(Path(src).resolve()).casefold()],
                        "updates": [
                            {
                                "old_reference": r,
                                "new_reference": target_by_src_key[str(Path(r).resolve()).casefold()],
                            }
                            for r in refs
                        ],
                    }
                )

    return {
        "ok": not blocked,
        "dry_run": True,
        "status": "planned" if not blocked else "blocked",
        "root": str(root_path),
        "output_dir": str(Path(os.path.expandvars(str(output_dir))).expanduser().resolve())
        if output_dir is not None
        else str(root_path.parent),
        "plans": plans,
        "blocked_count": len(blocked),
        "topological_order": order,
        "reference_update_plan": reference_update_plan,
        "dependencies": dependencies,
        "review_required": True,
    }


def rename_copy_assembly(
    app: Any,
    root: str | Path,
    plans: Sequence[Mapping[str, Any]],
    output_dir: str | Path,
    *,
    dry_run: bool = False,
    sync_part_number: bool = False,
    include_drawings: bool = True,
    overwrite: bool = False,
    workspace_root: str | Path | None = None,
    dependencies_override: Mapping[str, Sequence[str]] | None = None,
) -> dict[str, Any]:
    """Create a reference-safe renamed copy of an assembly tree (`.iam` + `.ipt`/`.iam` + `.idw`).

    Strictly enforces ``ensure_inside_cad_workspace(output_dir)``, preserves source files
    unmodified (verified via SHA-256), updates parent references bottom-up through Inventor
    COM (``ComponentOccurrence.Replace`` / ``FileDescriptor.ReplaceReference`` + ``Update2``),
    and confirms zero broken links before writing ``assembly_rename_manifest.json``.
    """
    entries = prepare_assembly_plan(root, plans, allow_drawings=include_drawings)
    target = _resolve_workspace_path(output_dir, workspace_root=workspace_root)
    root_resolved = Path(os.path.expandvars(str(root))).expanduser().resolve(strict=True)

    # Check destination collisions before touching disk
    collisions: list[dict[str, str]] = []
    destinations_by_key: dict[str, str] = {}
    path_map: list[dict[str, str]] = []
    for item in entries:
        src = Path(item["source"]).resolve()
        dest = (target / item["new_name"]).resolve()
        destinations_by_key[str(src).casefold()] = str(dest)
        if src == dest:
            collisions.append(
                {"source": str(src), "target": str(dest), "reason": "Destination matches source path."}
            )
        elif dest.exists() and not overwrite:
            collisions.append(
                {"source": str(src), "target": str(dest), "reason": "Destination already exists and overwrite=False."}
            )
        path_map.append({"old_path": str(src), "new_path": str(dest), "new_name": item["new_name"]})

    # Collect dependencies (either via override or live Inventor COM)
    dependencies: dict[str, list[str]] = {}
    if dependencies_override is not None:
        for item in entries:
            src_str = item["source"]
            raw_deps = dependencies_override.get(src_str)
            if raw_deps is None:
                # Case-insensitive key lookup
                for k, v in dependencies_override.items():
                    if str(Path(k).resolve()).casefold() == src_str.casefold():
                        raw_deps = v
                        break
            dependencies[src_str] = [
                str(Path(os.path.expandvars(str(d))).expanduser().resolve())
                for d in (raw_deps or ())
            ]
    else:
        if app is None:
            raise RuntimeError(
                "An Inventor Application connection is required to read and update assembly references."
            )
        for item in entries:
            src_path = Path(item["source"])
            if src_path.suffix.casefold() == ".ipt":
                dependencies[str(src_path)] = []
                continue
            doc, opened = _open_doc_checked(app, src_path, visible=False)
            try:
                dependencies[str(src_path)] = _collect_direct_references(doc)
            finally:
                _close_if_owned(doc, opened)

    order = validate_reference_graph(root_resolved, entries, dependencies)
    reference_update_plan = [
        {
            "parent_source": src,
            "parent_target": destinations_by_key[src.casefold()],
            "updates": [
                {
                    "old_reference": ref,
                    "new_reference": destinations_by_key[str(Path(ref).resolve()).casefold()],
                }
                for ref in dependencies[src]
            ],
        }
        for src in order
        if dependencies[src]
    ]

    if dry_run:
        return {
            "ok": not collisions,
            "dry_run": True,
            "status": "planned" if not collisions else "blocked",
            "root": str(root_resolved),
            "output_dir": str(target),
            "file_count": len(order),
            "topological_order": order,
            "path_map": path_map,
            "reference_update_plan": reference_update_plan,
            "collisions": collisions,
            "sync_part_number": bool(sync_part_number),
            "review_required": True,
        }

    if collisions:
        raise FileExistsError(
            f"Assembly rename-copy blocked by {len(collisions)} collision(s): {collisions[0]['reason']}"
        )

    target.mkdir(parents=True, exist_ok=True)
    report: dict[str, Any] = {
        "ok": False,
        "dry_run": False,
        "status": "blocked",
        "review_required": True,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "root_source": str(root_resolved),
        "root_target": destinations_by_key[str(root_resolved).casefold()],
        "output_dir": str(target),
        "topological_order": order,
        "outputs": [],
        "reference_updates": [],
        "error": None,
        "limitations": [
            "Source files are preserved untouched and verified via before/after SHA-256 checksums.",
            "Reopen the copied root assembly and drawings in Inventor to visually confirm constraints and views.",
        ],
    }

    try:
        # 1. Record source hashes
        source_hashes = {src: _sha256_file(Path(src)) for src in order}

        # 2. Copy all files in topological order (children before parents)
        for src in order:
            src_path = Path(src)
            dest_path = Path(destinations_by_key[src.casefold()])
            dest_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_path, dest_path)
            if _sha256_file(src_path) != source_hashes[src] or _sha256_file(dest_path) != source_hashes[src]:
                raise RuntimeError(f"Copy checksum verification failed for '{src_path.name}'.")

        # 3. Update parent references bottom-up and optionally sync Part Number iProperty
        for src in order:
            dest_path = Path(destinations_by_key[src.casefold()])
            child_refs = dependencies[src]
            needs_com = bool(child_refs) or bool(sync_part_number)

            ref_log: dict[str, Any] = {"replacements": [], "broken_links": []}
            part_number_synced: str | None = None

            if needs_com:
                if app is None:
                    raise RuntimeError(
                        "Inventor Application is required to replace references or sync iProperties."
                    )
                copy_doc, opened_copy = _open_doc_checked(app, dest_path, visible=False)
                try:
                    if child_refs:
                        rep_map = {
                            str(Path(ref).resolve()).casefold(): destinations_by_key[
                                str(Path(ref).resolve()).casefold()
                            ]
                            for ref in child_refs
                        }
                        ref_log = _replace_references_in_document(app, copy_doc, rep_map)
                        report["reference_updates"].append(
                            {
                                "parent": str(dest_path),
                                **ref_log,
                            }
                        )

                    if sync_part_number:
                        new_pn = dest_path.stem
                        set_properties(
                            copy_doc,
                            {"Part Number": new_pn},
                            app=app,
                            property_set=PROPERTY_SET_DESIGN_TRACKING_NAME,
                            save=False,
                        )
                        part_number_synced = new_pn

                    update2 = getattr(copy_doc, "Update2", None)
                    if callable(update2):
                        update2(True)
                    with silent_operation(app):
                        copy_doc.Save()
                finally:
                    _close_if_owned(copy_doc, opened_copy)

            report["outputs"].append(
                {
                    "source": src,
                    "source_sha256": source_hashes[src],
                    "path": str(dest_path),
                    "sha256": _sha256_file(dest_path),
                    "part_number_synced": part_number_synced,
                    "reference_replacement_count": len(ref_log["replacements"]),
                    "broken_link_count": len(ref_log["broken_links"]),
                }
            )

        # 4. Guarantee source immutability
        for src, expected_hash in source_hashes.items():
            if _sha256_file(Path(src)) != expected_hash:
                raise RuntimeError(f"Source file changed unexpectedly during assembly clone: {src}")

        report["ok"] = True
        report["status"] = "review_required"
    except Exception as exc:
        report["error"] = f"{type(exc).__name__}: {exc}"

    manifest_path = target / "assembly_rename_manifest.json"
    manifest_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    report["manifest"] = str(manifest_path)
    return report


__all__ = [
    "DRAWING_EXTENSIONS",
    "MODEL_EXTENSIONS",
    "NATIVE_EXTENSIONS",
    "build_assembly_rename_plan",
    "collect_property_entries",
    "is_valid_filename",
    "plan_renames",
    "prepare_assembly_plan",
    "prepare_part_copy_plan",
    "rename_copy_assembly",
    "rename_copy_parts",
    "template_fields",
    "validate_reference_graph",
]
