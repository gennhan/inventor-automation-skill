"""Autodesk Inventor Delivery, Release Package, BOM Traceability & Pack-and-Go Engine.

1-to-1 functional port of ``sw_delivery.py`` adapted natively to Autodesk Inventor
(2021-2027, Major 25-31):
- Full dependency graph collection via ``Document.AllReferencedDocuments``,
  ``Document.ReferencedDocumentDescriptors``, ``Document.File.ReferencedFileDescriptors``
  (strict 1-based iteration), plus automatic discovery of associated ``.idw`` / ``.dwg``
  drawings.
- Native Inventor Pack & Go execution through TypeLib-verified ``PackAndGoLib``
  (``DTPackAndGo.tlb`` / ``DTInterop.dll``, ``PackAndGoComponent`` CLSID
  ``{F2D4F4E5-EEA1-46FF-A83B-A270C92DAE4B}`` -> ``CreatePackAndGo`` ->
  ``SearchForReferencedFiles`` -> ``AddFilesToPackage`` -> ``CreatePackage``),
  with deterministic reference-preserving staged copy fallback when ``PackAndGoComponent``
  is unavailable, headless, or omits required dependencies.
- Release package orchestrator exporting neutral manufacturing deliverables
  (STEP AP214/AP242, PDF, DXF/DWG, and Sheet Metal flat-pattern DXFs via
  ``FlatPattern.DataIO`` for sheet metal parts/children) with SHA-256 checksums,
  BOM CSV & traceability matrix, structured ``delivery_manifest.json``, and optional ZIP.
- Strict CAD workspace boundary isolation via ``ensure_inside_cad_workspace()`` on EVERY
  target folder, deliverable, manifest, and ZIP archive.
- Explicit ``SoftwareVersion.Major >= 31`` (Inventor 2027) capability gating for
  ``replace_bom_view()`` (returns structured ``capability_gap`` skip notice on Major 25).
"""

from __future__ import annotations

import csv
import hashlib
import json
import math
import os
import shutil
import zipfile
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:
    from core.capability import capability_gap, get_capability_status
    from inv_assembly import extract_assembly_bom
    from inv_connect import (
        ensure_inside_cad_workspace,
        get_active_project_info,
        get_cad_workspace_root,
        iter_com_collection,
        silent_operation,
    )
    from inv_document_data import (
        PROPERTY_SET_DESIGN_TRACKING_NAME,
        PROPERTY_SET_SUMMARY_NAME,
        read_property,
    )
    from inv_enums import (
        BOMStructureEnum,
        DocumentTypeEnum,
        PACK_AND_GO_COMPONENT_CLSID,
        SHEET_METAL_SUBTYPE_GUID,
        bom_structure_name,
        document_type_name,
        file_type_name,
        reference_status_name,
    )
    from inv_export import export_dwg, export_dxf, export_pdf, export_step
    from inv_sheet_metal import export_flat_pattern_dxf, is_sheet_metal_document
except ImportError:
    from .core.capability import capability_gap, get_capability_status  # type: ignore[no-redef]
    from .inv_assembly import extract_assembly_bom  # type: ignore[no-redef]
    from .inv_connect import (  # type: ignore[no-redef]
        ensure_inside_cad_workspace,
        get_active_project_info,
        get_cad_workspace_root,
        iter_com_collection,
        silent_operation,
    )
    from .inv_document_data import (  # type: ignore[no-redef]
        PROPERTY_SET_DESIGN_TRACKING_NAME,
        PROPERTY_SET_SUMMARY_NAME,
        read_property,
    )
    from .inv_enums import (  # type: ignore[no-redef]
        BOMStructureEnum,
        DocumentTypeEnum,
        PACK_AND_GO_COMPONENT_CLSID,
        SHEET_METAL_SUBTYPE_GUID,
        bom_structure_name,
        document_type_name,
        file_type_name,
        reference_status_name,
    )
    from .inv_export import export_dwg, export_dxf, export_pdf, export_step  # type: ignore[no-redef]
    from .inv_sheet_metal import export_flat_pattern_dxf, is_sheet_metal_document  # type: ignore[no-redef]


NATIVE_MODEL_EXTENSIONS: frozenset[str] = frozenset({".ipt", ".iam"})
NATIVE_DRAWING_EXTENSIONS: frozenset[str] = frozenset({".idw", ".dwg"})
NATIVE_ALL_EXTENSIONS: frozenset[str] = NATIVE_MODEL_EXTENSIONS | NATIVE_DRAWING_EXTENSIONS

_EXCLUDED_BOM_STRUCTURES: frozenset[int] = frozenset(
    {
        int(BOMStructureEnum.kReferenceBOMStructure),
        int(BOMStructureEnum.kPhantomBOMStructure),
    }
)


# ---------------------------------------------------------------------------
# Internal File, Hashing & Workspace Helpers
# ---------------------------------------------------------------------------


def _file_signature(path: Path) -> tuple[int, int] | None:
    if not path.is_file():
        return None
    stat = path.stat()
    return stat.st_size, stat.st_mtime_ns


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


def _require_document(app: Any, doc: Any = None) -> Any:
    target = doc if doc is not None else getattr(app, "ActiveDocument", None)
    if target is None:
        raise RuntimeError("No active Autodesk Inventor document is open.")
    return target


def _doc_path(doc: Any) -> str:
    return str(getattr(doc, "FullFileName", "") or "").strip()


def _is_external_reference(path: str, source_path: str) -> bool | None:
    """Return True when ``path`` sits outside ``source_path``'s parent directory tree."""
    try:
        Path(path).expanduser().resolve().relative_to(
            Path(source_path).expanduser().resolve().parent
        )
        return False
    except ValueError:
        return True
    except (OSError, RuntimeError):
        return None


def _is_content_center_or_library(path: str, library_name: str = "") -> tuple[str, str]:
    """Classify Content Center / Library files (Inventor equivalent of SolidWorks Toolbox)."""
    if library_name and str(library_name).strip():
        return "library", "FileDescriptor.LibraryName"
    normalized = str(path).replace("/", "\\").casefold()
    if any(
        marker in normalized
        for marker in ("\\content center files\\", "\\content center\\", "\\libraries\\", "\\library\\")
    ):
        return "candidate", "path_heuristic"
    return "not_library", "path_check"


def _read_doc_prop(doc: Any, name: str, prop_set: str = PROPERTY_SET_DESIGN_TRACKING_NAME) -> str:
    if doc is None:
        return ""
    try:
        res = read_property(doc, name, property_set=prop_set)
        if res.get("exists") and res.get("value") is not None:
            return str(res["value"]).strip()
    except Exception:
        pass
    return ""


def _collect_new_outputs(
    target: Path,
    existing_files: Mapping[str, tuple[int, int] | None],
) -> list[dict[str, Any]]:
    """Collect all regular files written or updated inside ``target`` during this run."""
    outputs: list[dict[str, Any]] = []
    if not target.is_dir():
        return outputs
    for path in sorted(item for item in target.rglob("*") if item.is_file()):
        after = _file_signature(path)
        before = existing_files.get(str(path))
        produced = after is not None and after != before
        if produced and after is not None:
            outputs.append(
                {
                    "path": str(path),
                    "relative_path": str(path.relative_to(target)),
                    "size_bytes": after[0],
                    "sha256": _sha256_file(path),
                    "produced_this_run": True,
                }
            )
    return outputs


def _associated_drawing_paths(
    source_path: str,
    dependencies: Sequence[str],
    *,
    search_dirs: Sequence[str | Path] | None = None,
) -> list[str]:
    """Find same-stem ``.idw`` / ``.dwg`` drawings next to the source or its dependencies."""
    found: list[str] = []
    seen: set[str] = set()
    extra_dirs = [
        Path(os.path.expandvars(str(d))).expanduser().resolve()
        for d in (search_dirs or ())
        if Path(os.path.expandvars(str(d))).expanduser().is_dir()
    ]

    for raw_path in [source_path, *dependencies]:
        model_path = Path(raw_path).expanduser()
        if model_path.suffix.casefold() not in NATIVE_MODEL_EXTENSIONS:
            continue
        candidate_dirs: list[Path] = []
        if model_path.parent.is_dir():
            candidate_dirs.append(model_path.parent)
        candidate_dirs.extend(extra_dirs)
        for directory in candidate_dirs:
            try:
                entries = list(directory.iterdir())
            except OSError:
                continue
            for candidate in sorted(entries, key=lambda p: p.name.casefold()):
                if (
                    candidate.is_file()
                    and candidate.stem.casefold() == model_path.stem.casefold()
                    and candidate.suffix.casefold() in NATIVE_DRAWING_EXTENSIONS
                ):
                    resolved = str(candidate.resolve())
                    key = resolved.casefold()
                    if key not in seen:
                        seen.add(key)
                        found.append(resolved)
    return found


# ---------------------------------------------------------------------------
# 1. Assembly BOM Collection, CSV Export & Traceability (sw_delivery parity)
# ---------------------------------------------------------------------------


def _read_component_mass_kg(
    comp_def: Any = None,
    ref_doc: Any = None,
    occ: Any = None,
) -> float | None:
    """Read component mass in kg from ``MassProperties.Mass`` (matching ``inv_assembly.extract_assembly_bom``)."""
    candidates: list[Any] = []
    if comp_def is not None:
        candidates.append(comp_def)
    if ref_doc is not None:
        ref_cd = getattr(ref_doc, "ComponentDefinition", None)
        if ref_cd is not None and ref_cd is not comp_def:
            candidates.append(ref_cd)
    if occ is not None:
        candidates.append(occ)

    for target in candidates:
        mp = getattr(target, "MassProperties", None)
        if mp is None:
            continue
        try:
            raw_val = getattr(mp, "Mass", None)
            if raw_val is None or isinstance(raw_val, bool):
                continue
            mass_kg = float(raw_val)
            if math.isfinite(mass_kg) and mass_kg >= 0.0:
                rounded = round(mass_kg, 6)
                return 0.0 if rounded == 0.0 else rounded
        except Exception:
            continue
    return None


def collect_assembly_bom(
    doc: Any,
    *,
    include_excluded: bool = False,
    view_type: str = "structured",
) -> list[dict[str, Any]]:
    """Collect normalized assembly BOM rows for delivery traceability.

    Prefers native ``BOM.BOMViews`` via ``inv_assembly.extract_assembly_bom`` and
    falls back cleanly to top-level ``ComponentOccurrences`` aggregation when BOM
    views are disabled or mocked.
    """
    doc_type = int(getattr(doc, "DocumentType", int(DocumentTypeEnum.kUnknownDocumentObject)))
    if doc_type != int(DocumentTypeEnum.kAssemblyDocumentObject):
        raise ValueError(
            f"BOM collection only supports AssemblyDocument (.iam); got {document_type_name(doc_type)} ({doc_type})."
        )

    comp_def = getattr(doc, "ComponentDefinition", None)
    rows: list[dict[str, Any]] = []

    bom_obj = getattr(comp_def, "BOM", None) if comp_def is not None else None
    bom_views = getattr(bom_obj, "BOMViews", None) if bom_obj is not None else None
    if bom_views is not None and int(getattr(bom_views, "Count", 0) or 0) > 0:
        extracted = extract_assembly_bom(
            doc,
            view_type=view_type,
            first_level_only=False,
            include_mass=True,
        )
        for idx, item in enumerate(extracted.get("rows") or (), start=1):
            bom_struct = str(item.get("bom_structure") or "normal").lower()
            excluded = bom_struct in {"reference", "phantom"}
            if excluded and not include_excluded:
                continue
            mass_kg = item.get("mass_kg")
            if mass_kg is None:
                mass_kg = item.get("unit_mass_kg")
            if mass_kg is None:
                mass_kg = item.get("total_mass_kg")
            rows.append(
                {
                    "item": item.get("item_number") or str(idx),
                    "part_number": str(item.get("part_number") or ""),
                    "stock_number": str(item.get("stock_number") or ""),
                    "description": str(item.get("description") or item.get("subject") or ""),
                    "material": str(item.get("material") or ""),
                    "quantity": int(item.get("quantity") or item.get("total_quantity") or 1),
                    "mass_kg": mass_kg,
                    "file": str(item.get("file_path") or ""),
                    "component": str(item.get("display_name") or item.get("part_number") or ""),
                    "bom_structure": bom_struct,
                    "excluded_from_bom": excluded,
                }
            )
        if rows:
            return rows

    # Fallback: aggregate ComponentOccurrences directly
    occurrences = getattr(comp_def, "Occurrences", None) if comp_def is not None else None
    if occurrences is None:
        return []

    grouped: dict[str, dict[str, Any]] = {}
    for _idx, occ in iter_com_collection(occurrences):
        raw_struct = getattr(occ, "BOMStructure", int(BOMStructureEnum.kNormalBOMStructure))
        try:
            struct_code = int(raw_struct)
        except (TypeError, ValueError):
            struct_code = int(BOMStructureEnum.kNormalBOMStructure)
        excluded = struct_code in _EXCLUDED_BOM_STRUCTURES
        if excluded and not include_excluded:
            continue

        occ_def = getattr(occ, "Definition", None)
        ref_doc = getattr(occ_def, "Document", None) if occ_def is not None else None
        ref_path = _doc_path(ref_doc)
        if not ref_path:
            desc = getattr(occ, "ReferencedDocumentDescriptor", None)
            ref_path = str(getattr(desc, "FullDocumentName", "") or "")
        occ_name = str(getattr(occ, "Name", "") or Path(ref_path).stem or "virtual")
        key = (ref_path or occ_name).casefold()
        if key in grouped:
            grouped[key]["quantity"] += 1
            if grouped[key]["mass_kg"] is None:
                grouped[key]["mass_kg"] = _read_component_mass_kg(occ_def, ref_doc, occ)
            continue

        part_number = _read_doc_prop(ref_doc, "Part Number") or Path(ref_path).stem or occ_name
        stock_number = _read_doc_prop(ref_doc, "Stock Number")
        description = (
            _read_doc_prop(ref_doc, "Description")
            or _read_doc_prop(ref_doc, "Subject", PROPERTY_SET_SUMMARY_NAME)
        )
        material = _read_doc_prop(ref_doc, "Material")
        grouped[key] = {
            "item": "",
            "part_number": part_number,
            "stock_number": stock_number,
            "description": description,
            "material": material,
            "quantity": 1,
            "mass_kg": _read_component_mass_kg(occ_def, ref_doc, occ),
            "file": ref_path,
            "component": occ_name,
            "bom_structure": bom_structure_name(struct_code),
            "excluded_from_bom": excluded,
        }

    ordered = sorted(grouped.values(), key=lambda r: r["part_number"].casefold())
    for index, row in enumerate(ordered, start=1):
        row["item"] = str(index)
    return ordered


def export_assembly_bom_csv(
    doc: Any,
    output_path: str | Path,
    *,
    include_excluded: bool = False,
    view_type: str = "structured",
    overwrite: bool = False,
    workspace_root: str | Path | None = None,
) -> dict[str, Any]:
    """Export a UTF-8-SIG assembly BOM CSV strictly inside ``CAD-Workspace\\Inventor``."""
    target = _resolve_workspace_path(output_path, workspace_root=workspace_root)
    if target.exists() and not overwrite:
        raise FileExistsError(
            f"BOM CSV already exists and overwrite is not allowed: {target}"
        )
    target.parent.mkdir(parents=True, exist_ok=True)
    before = _file_signature(target)
    rows = collect_assembly_bom(
        doc,
        include_excluded=include_excluded,
        view_type=view_type,
    )
    headers = [
        "item",
        "part_number",
        "stock_number",
        "description",
        "material",
        "quantity",
        "mass_kg",
        "file",
        "component",
        "bom_structure",
        "excluded_from_bom",
    ]
    with target.open("w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.DictWriter(stream, fieldnames=headers)
        writer.writeheader()
        for row in rows:
            writer.writerow({k: row.get(k, "") for k in headers})

    after = _file_signature(target)
    produced = after is not None and (before is None or after != before)
    return {
        "ok": produced,
        "success": produced,
        "path": str(target),
        "view_type": view_type,
        "rows": rows,
        "row_count": len(rows),
        "quantity_total": sum(int(r.get("quantity") or 0) for r in rows),
        "size_bytes": after[0] if after else 0,
        "sha256": _sha256_file(target) if produced else "",
        "produced_this_run": produced,
        "review_required": True,
        "limitations": [
            "CSV reflects active assembly BOM state and must be cross-checked against TCVN Parts List drawings before manufacturing release."
        ],
    }


def build_bom_traceability(
    bom_rows: Sequence[Mapping[str, Any]] | None,
    *,
    model_path: str | Path = "",
    drawing_path: str | Path = "",
    review_path: str | Path = "",
    neutral_exports: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build BOM-to-model-drawing-review traceability matrix (1:1 parity with sw_delivery)."""
    rows = [dict(r) for r in (bom_rows or ())]
    exports = [dict(e) for e in (neutral_exports or ())]
    model_str = str(model_path or "")
    drawing_str = str(drawing_path or "")
    review_str = str(review_path or "")

    checks = [
        {
            "id": "bom-not-empty",
            "status": "pass" if rows else "warning",
            "message": (
                f"BOM contains {len(rows)} row(s)"
                if rows
                else "BOM is empty; verify whether this is a single part or an unread assembly."
            ),
        },
        {
            "id": "model-reference",
            "status": "pass" if model_str else "warning",
            "message": "Model path linked" if model_str else "Model path not provided",
        },
        {
            "id": "drawing-reference",
            "status": "pass" if drawing_str else "warning",
            "message": "Drawing path linked" if drawing_str else "Drawing path not provided",
        },
        {
            "id": "review-reference",
            "status": "pass" if review_str else "warning",
            "message": "Review report linked" if review_str else "Review report not provided",
        },
    ]

    return {
        "status": "pass" if rows and model_str and drawing_str else "warning",
        "stage": "review",
        "bom_row_count": len(rows),
        "quantity_total": sum(int(row.get("quantity") or 0) for row in rows),
        "model_path": model_str,
        "drawing_path": drawing_str,
        "review_path": review_str,
        "neutral_export_count": len(exports),
        "neutral_exports": [
            {
                "format": item.get("format"),
                "path": item.get("path") or item.get("output_path"),
                "sha256": item.get("sha256"),
                "source": item.get("source"),
            }
            for item in exports
        ],
        "rows": [
            {
                "item": row.get("item"),
                "part_number": row.get("part_number"),
                "stock_number": row.get("stock_number", ""),
                "file": row.get("file"),
                "quantity": row.get("quantity"),
                "bom_structure": row.get("bom_structure", "normal"),
            }
            for row in rows
        ],
        "checks": checks,
        "manual_review_required": True,
        "retryable": False,
        "error_code": None,
    }


# ---------------------------------------------------------------------------
# 2. Dependency Graph & Pack-and-Go Audit Matrix
# ---------------------------------------------------------------------------


def collect_dependency_graph(
    doc: Any,
    *,
    include_drawings: bool = True,
    search_dirs: Sequence[str | Path] | None = None,
) -> dict[str, Any]:
    """Collect the complete dependency graph for an Inventor ``.ipt`` / ``.iam`` / ``.idw`` document.

    Traverses ``AllReferencedDocuments``, ``ReferencedDocumentDescriptors``, and
    ``File.ReferencedFileDescriptors`` strictly 1-based, plus optional same-stem
    associated ``.idw`` / ``.dwg`` discovery.
    """
    source_path = _doc_path(doc)
    source_resolved = str(Path(source_path).expanduser().resolve()) if source_path else ""
    source_key = source_resolved.casefold()

    records_by_key: dict[str, dict[str, Any]] = {}
    dependencies: list[str] = []

    def _register_dep(
        raw_path: str,
        *,
        display_name: str = "",
        file_type: str = "",
        reference_status: str = "up_to_date",
        missing: bool = False,
        suppressed: bool = False,
        library_name: str = "",
        is_sheet_metal: bool = False,
        doc_obj: Any = None,
    ) -> None:
        cleaned = str(raw_path or "").strip()
        if not cleaned:
            return
        resolved = str(Path(cleaned).expanduser().resolve())
        key = resolved.casefold()
        if source_key and key == source_key:
            return

        lib_state, lib_evidence = _is_content_center_or_library(resolved, library_name=library_name)
        ext = Path(resolved).suffix.casefold()
        inferred_type = file_type or (
            "part"
            if ext == ".ipt"
            else "assembly"
            if ext == ".iam"
            else "drawing"
            if ext in NATIVE_DRAWING_EXTENSIONS
            else "other"
        )
        exists_on_disk = Path(resolved).is_file()
        is_missing = bool(missing or not exists_on_disk)

        if key not in records_by_key:
            dependencies.append(resolved)
            records_by_key[key] = {
                "path": resolved,
                "file_name": Path(resolved).name,
                "display_name": display_name or Path(resolved).name,
                "file_type": inferred_type,
                "reference_status": "missing" if is_missing else reference_status,
                "reference_missing": is_missing,
                "is_suppressed": bool(suppressed),
                "library_state": lib_state,
                "library_evidence": lib_evidence,
                "external_reference": _is_external_reference(resolved, source_resolved)
                if source_resolved
                else None,
                "source_exists": exists_on_disk,
                "is_sheet_metal": bool(is_sheet_metal),
                "_doc": doc_obj,
            }
        else:
            existing = records_by_key[key]
            if suppressed:
                existing["is_suppressed"] = True
            if is_missing:
                existing["reference_missing"] = True
                existing["reference_status"] = "missing"
            if is_sheet_metal:
                existing["is_sheet_metal"] = True
            if doc_obj is not None and existing.get("_doc") is None:
                existing["_doc"] = doc_obj
            if lib_state == "library":
                existing["library_state"] = lib_state
                existing["library_evidence"] = lib_evidence

    # 1. Document.AllReferencedDocuments (recursive transitive closure of loaded references)
    all_refs = getattr(doc, "AllReferencedDocuments", None)
    if all_refs is not None:
        try:
            for _idx, ref_doc in iter_com_collection(all_refs):
                rpath = _doc_path(ref_doc)
                if not rpath:
                    continue
                rdtype = int(getattr(ref_doc, "DocumentType", int(DocumentTypeEnum.kUnknownDocumentObject)))
                sm = False
                try:
                    sm = is_sheet_metal_document(ref_doc)
                except Exception:
                    subtype = str(getattr(ref_doc, "SubType", "") or "")
                    sm = subtype.upper() == SHEET_METAL_SUBTYPE_GUID.upper()
                _register_dep(
                    rpath,
                    display_name=str(getattr(ref_doc, "DisplayName", "") or Path(rpath).name),
                    file_type=document_type_name(rdtype).lower(),
                    is_sheet_metal=sm,
                    doc_obj=ref_doc,
                )
        except Exception:
            pass

    # 2. Document.ReferencedDocumentDescriptors (captures suppressed & missing references too)
    doc_descs = getattr(doc, "ReferencedDocumentDescriptors", None)
    if doc_descs is not None:
        try:
            for _idx, desc in iter_com_collection(doc_descs):
                rpath = str(getattr(desc, "FullDocumentName", "") or "").strip()
                fdesc = getattr(desc, "ReferencedFileDescriptor", None)
                if not rpath and fdesc is not None:
                    rpath = str(
                        getattr(fdesc, "ResolvedFullFileName", "")
                        or getattr(fdesc, "FullFileName", "")
                        or ""
                    ).strip()
                if not rpath:
                    continue
                missing = bool(getattr(desc, "ReferenceMissing", False))
                suppressed = bool(getattr(desc, "ReferenceSuppressed", False))
                lib_name = str(getattr(fdesc, "LibraryName", "") or "") if fdesc is not None else ""
                rdt = getattr(desc, "ReferencedDocumentType", None)
                ftype = document_type_name(int(rdt)).lower() if rdt is not None else ""
                _register_dep(
                    rpath,
                    display_name=str(getattr(desc, "DisplayName", "") or Path(rpath).name),
                    file_type=ftype,
                    missing=missing,
                    suppressed=suppressed,
                    library_name=lib_name,
                    doc_obj=getattr(desc, "ReferencedDocument", None),
                )
        except Exception:
            pass

    # 3. Document.File.ReferencedFileDescriptors (TypeLib-verified FileDescriptor collection)
    file_obj = getattr(doc, "File", None)
    file_descs = getattr(file_obj, "ReferencedFileDescriptors", None) if file_obj is not None else None
    if file_descs is not None:
        try:
            for _idx, fdesc in iter_com_collection(file_descs):
                rpath = str(
                    getattr(fdesc, "ResolvedFullFileName", "")
                    or getattr(fdesc, "FullFileName", "")
                    or ""
                ).strip()
                if not rpath:
                    continue
                missing = bool(getattr(fdesc, "ReferenceMissing", False))
                lib_name = str(getattr(fdesc, "LibraryName", "") or "")
                rft = getattr(fdesc, "ReferencedFileType", None)
                ftype = file_type_name(int(rft)) if rft is not None else ""
                _register_dep(
                    rpath,
                    file_type=ftype,
                    missing=missing,
                    library_name=lib_name,
                )
        except Exception:
            pass

    # 4. Legacy Document.ReferencedFileDescriptors fallback
    legacy_descs = getattr(doc, "ReferencedFileDescriptors", None)
    if legacy_descs is not None:
        try:
            for _idx, rdesc in iter_com_collection(legacy_descs):
                rpath = str(getattr(rdesc, "FullFileName", "") or "").strip()
                if not rpath:
                    continue
                rstatus_raw = getattr(rdesc, "ReferenceStatus", None)
                rstatus = reference_status_name(int(rstatus_raw)) if rstatus_raw is not None else "up_to_date"
                doc_found = getattr(rdesc, "DocumentFound", True)
                _register_dep(
                    rpath,
                    display_name=str(getattr(rdesc, "DisplayName", "") or Path(rpath).name),
                    reference_status=rstatus,
                    missing=(doc_found is False or rstatus == "missing"),
                )
        except Exception:
            pass

    associated_drawings = (
        _associated_drawing_paths(source_resolved, dependencies, search_dirs=search_dirs)
        if include_drawings and source_resolved
        else []
    )

    public_records = [
        {k: v for k, v in rec.items() if k != "_doc"}
        for rec in records_by_key.values()
    ]
    sheet_metal_docs = [
        {"path": rec["path"], "doc": rec["_doc"]}
        for rec in records_by_key.values()
        if rec.get("is_sheet_metal")
    ]

    return {
        "source_path": source_resolved,
        "dependencies": dependencies,
        "dependency_records": public_records,
        "associated_drawings": associated_drawings,
        "sheet_metal_children": sheet_metal_docs,
        "missing_references": [r["path"] for r in public_records if r["reference_missing"]],
    }


def _required_pack_dependency_paths(
    dependencies: Sequence[str],
    dependency_records: Sequence[Mapping[str, Any]],
    associated_drawings: Sequence[str],
    *,
    include_drawings: bool,
    include_libraries: bool,
    include_suppressed: bool,
) -> list[str]:
    """Compute required dependency files for Pack & Go according to packaging options."""
    by_key: dict[str, Mapping[str, Any]] = {
        str(Path(str(rec["path"])).expanduser().resolve()).casefold(): rec
        for rec in dependency_records
        if rec.get("path")
    }
    required: list[str] = []
    seen: set[str] = set()
    for raw in dependencies:
        resolved = str(Path(raw).expanduser().resolve())
        key = resolved.casefold()
        rec = by_key.get(key)
        if rec is not None:
            if not include_suppressed and rec.get("is_suppressed"):
                continue
            if not include_libraries and rec.get("library_state") in {"library", "candidate"}:
                continue
        if key not in seen:
            seen.add(key)
            required.append(resolved)

    if include_drawings:
        for raw in associated_drawings:
            resolved = str(Path(raw).expanduser().resolve())
            key = resolved.casefold()
            if key not in seen:
                seen.add(key)
                required.append(resolved)
    return required


def build_pack_and_go_audit_matrix(
    source_path: str,
    dependencies: Sequence[str],
    dependency_records: Sequence[Mapping[str, Any]],
    associated_drawings: Sequence[str],
    outputs: Sequence[Mapping[str, Any]],
    *,
    include_drawings: bool,
    include_libraries: bool,
    include_suppressed: bool,
) -> dict[str, Any]:
    """Build Pack & Go completeness and risk audit matrix (1:1 parity with sw_delivery)."""
    required_deps = _required_pack_dependency_paths(
        dependencies,
        dependency_records,
        associated_drawings,
        include_drawings=include_drawings,
        include_libraries=include_libraries,
        include_suppressed=include_suppressed,
    )
    required_keys = {str(Path(p).resolve()).casefold() for p in required_deps}

    output_by_name: dict[str, list[Mapping[str, Any]]] = {}
    for output in outputs:
        out_path = str(output.get("path") or "")
        if out_path:
            output_by_name.setdefault(Path(out_path).name.casefold(), []).append(output)

    meta_by_key: dict[str, Mapping[str, Any]] = {
        str(Path(str(rec["path"])).expanduser().resolve()).casefold(): rec
        for rec in dependency_records
        if rec.get("path")
    }

    source = str(Path(source_path).expanduser().resolve())
    candidates = [
        source,
        *(str(Path(p).expanduser().resolve()) for p in dependencies),
        *(str(Path(p).expanduser().resolve()) for p in associated_drawings),
    ]
    seen: set[str] = set()
    rows: list[dict[str, Any]] = []
    blocking_codes: list[str] = []
    review_codes: list[str] = []

    for path in candidates:
        key = path.casefold()
        if key in seen:
            continue
        seen.add(key)
        rec = meta_by_key.get(key) or {}
        is_source = key == source.casefold()
        is_drawing = Path(path).suffix.casefold() in NATIVE_DRAWING_EXTENSIONS
        required = is_source or key in required_keys
        matches = output_by_name.get(Path(path).name.casefold(), [])
        if len(matches) > 1:
            blocking_codes.append("INV_PACK_AUDIT_OUTPUT_NAME_AMBIGUOUS")
        included = len(matches) == 1
        source_exists = Path(path).is_file()
        ext_ref = (
            rec.get("external_reference")
            if "external_reference" in rec
            else _is_external_reference(path, source)
        )
        lib_state = str(rec.get("library_state") or "not_library")
        suppressed = bool(rec.get("is_suppressed", False))

        if not source_exists and required:
            blocking_codes.append("INV_PACK_AUDIT_SOURCE_REFERENCE_MISSING")
        if required and not included:
            if is_source:
                blocking_codes.append("INV_PACK_AUDIT_SOURCE_OUTPUT_MISSING")
            elif is_drawing:
                blocking_codes.append("INV_PACK_AUDIT_ASSOCIATED_DRAWING_MISSING")
            elif ext_ref:
                blocking_codes.append("INV_PACK_AUDIT_EXTERNAL_REFERENCE_MISSING")
            elif lib_state in {"library", "candidate"}:
                blocking_codes.append("INV_PACK_AUDIT_LIBRARY_COMPONENT_MISSING")
            elif suppressed:
                blocking_codes.append("INV_PACK_AUDIT_SUPPRESSED_COMPONENT_MISSING")
            else:
                blocking_codes.append("INV_PACK_AUDIT_REQUIRED_FILE_MISSING")

        if ext_ref:
            review_codes.append("INV_PACK_AUDIT_EXTERNAL_REFERENCE_REVIEW_REQUIRED")
        if suppressed:
            review_codes.append("INV_PACK_AUDIT_SUPPRESSED_STATE_REVIEW_REQUIRED")
        if include_libraries and lib_state in {"library", "candidate"}:
            review_codes.append("INV_PACK_AUDIT_LIBRARY_REVIEW_REQUIRED")

        rows.append(
            {
                "source_path": path,
                "file_name": Path(path).name,
                "reference_kind": (
                    "source"
                    if is_source
                    else "associated_drawing"
                    if is_drawing
                    else "model_dependency"
                ),
                "required": required,
                "source_exists": source_exists,
                "included": included,
                "output_path": matches[0]["path"] if included else None,
                "produced_this_run": bool(matches[0].get("produced_this_run")) if included else False,
                "external_reference": ext_ref,
                "is_suppressed": suppressed,
                "library_state": lib_state,
            }
        )

    blocking_codes = list(dict.fromkeys(blocking_codes))
    review_codes = list(dict.fromkeys(review_codes))
    status = "blocked" if blocking_codes else "review_required" if review_codes else "pass"
    required_rows = [row for row in rows if row["required"]]

    checks = [
        {
            "id": "pack-required-files",
            "status": "pass" if all(row["included"] for row in required_rows) else "fail",
            "message": f"Required files packaged: {sum(row['included'] for row in required_rows)}/{len(required_rows)}",
        },
        {
            "id": "pack-external-references",
            "status": "warning" if any(row["external_reference"] for row in rows) else "pass",
            "message": (
                "External references outside source directory require reopen verification"
                if any(row["external_reference"] for row in rows)
                else "No external references outside source directory detected"
            ),
        },
        {
            "id": "pack-content-center-libraries",
            "status": "warning"
            if any(row["library_state"] in {"library", "candidate"} for row in rows)
            else "pass",
            "message": "Content Center / library references audited",
        },
        {
            "id": "pack-associated-drawings",
            "status": "pass"
            if all(row["included"] for row in rows if row["reference_kind"] == "associated_drawing" and row["required"])
            else "fail",
            "message": "Checked same-stem associated .idw/.dwg drawings",
        },
    ]

    return {
        "schema_version": "1.0",
        "status": status,
        "stage": "review",
        "rows": rows,
        "checks": checks,
        "summary": {
            "row_count": len(rows),
            "required_count": len(required_rows),
            "included_required_count": sum(row["included"] for row in required_rows),
            "external_reference_count": sum(row["external_reference"] is True for row in rows),
            "library_component_count": sum(
                row["library_state"] in {"library", "candidate"} for row in rows
            ),
            "suppressed_count": sum(row["is_suppressed"] for row in rows),
            "associated_drawing_count": sum(
                row["reference_kind"] == "associated_drawing" for row in rows
            ),
        },
        "blocking_error_codes": blocking_codes,
        "review_codes": review_codes,
        "manual_review_required": True,
        "retryable": bool(blocking_codes),
        "error_code": blocking_codes[0] if blocking_codes else None,
    }


def _missing_dependency_paths(
    required_dependencies: Sequence[str],
    outputs: Sequence[Mapping[str, Any]],
) -> list[str]:
    produced_names = {Path(str(item["path"])).name.casefold() for item in outputs if item.get("path")}
    missing: list[str] = []
    seen: set[str] = set()
    for path in required_dependencies:
        name = Path(path).name.casefold()
        if name in seen:
            continue
        seen.add(name)
        if name not in produced_names:
            missing.append(path)
    return missing


# ---------------------------------------------------------------------------
# 3. Native PackAndGoComponent & Deterministic Reference-Preserving Staging
# ---------------------------------------------------------------------------


def _create_pack_and_go_component(pack_and_go_factory: Any = None) -> Any:
    """Instantiate Autodesk Inventor ``PackAndGoComponent`` via verified CLSID."""
    if callable(pack_and_go_factory):
        return pack_and_go_factory()
    import pythoncom  # type: ignore[import-untyped]
    import win32com.client  # type: ignore[import-untyped]

    try:
        pythoncom.CoInitialize()
    except Exception:
        pass
    return win32com.client.Dispatch(PACK_AND_GO_COMPONENT_CLSID)


def _native_inventor_pack_and_go(
    app: Any,
    source_path: str,
    target: Path,
    existing_files: Mapping[str, tuple[int, int] | None],
    *,
    associated_drawings: Sequence[str],
    include_drawings: bool,
    include_libraries: bool,
    skip_styles: bool,
    skip_templates: bool,
    flatten: bool,
    overwrite: bool,
    pack_and_go_factory: Any = None,
) -> dict[str, Any]:
    """Execute native Inventor ``PackAndGoComponent`` (``DTPackAndGo.tlb``)."""
    pg_comp = _create_pack_and_go_component(pack_and_go_factory)
    pg = pg_comp.CreatePackAndGo(str(source_path), str(target))
    if pg is None:
        raise RuntimeError("PackAndGoComponent.CreatePackAndGo returned None.")

    # Bind active .ipj project file when available
    try:
        proj_info = get_active_project_info(app) if app is not None else {}
        ipj_path = proj_info.get("full_file_name")
        if ipj_path and Path(str(ipj_path)).is_file():
            pg.ProjectFile = str(ipj_path)
    except Exception:
        pass

    pg.KeepFolderHierarchy = not bool(flatten)
    pg.SkipLibraries = not bool(include_libraries)
    pg.SkipStyles = bool(skip_styles)
    pg.SkipTemplates = bool(skip_templates)
    pg.IncludeLinkedFiles = True

    ref_files: list[str] = []
    missing_files: list[str] = []
    search_res = pg.SearchForReferencedFiles([], [])
    if isinstance(search_res, tuple) and len(search_res) >= 2:
        ref_files = [str(p) for p in (search_res[0] or ()) if p]
        missing_files = [str(p) for p in (search_res[1] or ()) if p]

    if include_drawings and associated_drawings:
        add_fn = getattr(pg, "AddFilesToPackage", None)
        if callable(add_fn):
            add_fn(list(associated_drawings))

    pg.CreatePackage(bool(overwrite))
    outputs = _collect_new_outputs(target, existing_files)
    total_files = int(getattr(pg, "TotalNumberOfFiles", len(outputs)) or len(outputs))
    return {
        "backend": "inventor_pack_and_go",
        "document_count": total_files,
        "referenced_files": ref_files,
        "missing_files_reported": missing_files,
        "outputs": outputs,
        "produced_count": len(outputs),
    }


def _safe_staged_destination(
    source: Path,
    sources: Sequence[Path],
    target: Path,
    *,
    flatten: bool,
) -> Path:
    """Compute a deterministic destination inside ``target``, preventing path traversal."""
    target_root = target.resolve()
    if flatten:
        relative = Path(source.name)
    else:
        try:
            common_root = Path(os.path.commonpath([str(item.resolve()) for item in sources]))
            if common_root.is_file():
                common_root = common_root.parent
            relative = source.resolve().relative_to(common_root)
        except (OSError, ValueError):
            # Cross-drive or external library references map into a deterministic subfolder
            short_hash = hashlib.sha256(str(source.resolve()).encode("utf-8")).hexdigest()[:12]
            relative = Path("external") / short_hash / source.name
    destination = (target_root / relative).resolve()
    try:
        destination.relative_to(target_root)
    except ValueError as exc:
        raise RuntimeError(
            f"Pack and Go staged path escapes target directory: {destination}"
        ) from exc
    return destination


def _stage_pack_and_go_dependencies(
    source_path: str,
    required_dependencies: Sequence[str],
    target: Path,
    existing_files: Mapping[str, tuple[int, int] | None],
    *,
    flatten: bool,
    overwrite: bool,
    project_file: str | None = None,
) -> dict[str, Any]:
    """Deterministic reference-preserving package copy fallback when PackAndGoComponent is unavailable."""
    raw_sources = [str(Path(source_path).expanduser().resolve()), *required_dependencies]
    source_paths: list[Path] = []
    seen_sources: set[str] = set()
    for raw in raw_sources:
        path = Path(raw).expanduser().resolve()
        key = str(path).casefold()
        if key in seen_sources:
            continue
        seen_sources.add(key)
        if not path.is_file():
            raise FileNotFoundError(f"Pack and Go staged source file not found: {path}")
        source_paths.append(path)

    # Optionally include active .ipj project file for reference resolution context
    if project_file:
        ipj = Path(project_file).expanduser().resolve()
        if ipj.is_file() and str(ipj).casefold() not in seen_sources:
            seen_sources.add(str(ipj).casefold())
            source_paths.append(ipj)

    plan: list[tuple[Path, Path]] = []
    dest_map: dict[str, Path] = {}
    for src in source_paths:
        dest = _safe_staged_destination(src, source_paths, target, flatten=flatten)
        dkey = str(dest).casefold()
        prev = dest_map.get(dkey)
        if prev is not None and prev.resolve() != src.resolve():
            raise RuntimeError(
                f"Pack and Go staged filename collision: '{dest.name}' <- '{prev}' vs '{src}'."
            )
        if src.resolve() == dest.resolve():
            raise RuntimeError(
                f"Pack and Go target must not overwrite source file in place: {src}"
            )
        if dest.exists() and not overwrite and str(dest) in existing_files:
            raise FileExistsError(
                f"Staged destination already exists and overwrite=False: {dest}"
            )
        dest_map[dkey] = src
        plan.append((src, dest))

    staged_files: list[dict[str, Any]] = []
    for src, dest in plan:
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)
        sig = _file_signature(dest)
        if sig is None or sig[0] <= 0:
            raise RuntimeError(f"Pack and Go staged file is empty: {dest}")
        staged_files.append(
            {
                "source": str(src),
                "path": str(dest),
                "relative_path": str(dest.relative_to(target.resolve())),
                "size_bytes": sig[0],
                "sha256": _sha256_file(dest),
                "produced_this_run": str(dest) not in existing_files
                or existing_files.get(str(dest)) != sig,
            }
        )

    manifest_path = target / "pack_and_go_manifest.json"
    if manifest_path.exists() and not overwrite and str(manifest_path) in existing_files:
        raise FileExistsError(
            f"Staged manifest already exists and overwrite=False: {manifest_path}"
        )
    manifest_payload = {
        "schema_version": "1.0",
        "backend": "staged_dependencies",
        "native_format": "Autodesk Inventor",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source": str(Path(source_path).expanduser().resolve()),
        "project_file": str(project_file) if project_file else None,
        "flatten": bool(flatten),
        "dependencies": [str(Path(p).expanduser().resolve()) for p in required_dependencies],
        "files": staged_files,
        "limitations": [
            "Package staged via deterministic reference-preserving copy from Inventor AllReferencedDocuments.",
            "External library/Content Center references and drawings require reopen verification inside Inventor.",
        ],
    }
    manifest_path.write_text(json.dumps(manifest_payload, indent=2), encoding="utf-8")
    msig = _file_signature(manifest_path)
    if msig is None or msig[0] <= 0:
        raise RuntimeError(f"Pack and Go staged manifest is empty: {manifest_path}")
    staged_files.append(
        {
            "path": str(manifest_path),
            "relative_path": manifest_path.name,
            "size_bytes": msig[0],
            "sha256": _sha256_file(manifest_path),
            "produced_this_run": True,
            "kind": "manifest",
        }
    )

    return {
        "backend": "staged_dependencies",
        "document_count": len(source_paths),
        "outputs": staged_files,
        "produced_count": len(staged_files),
        "manifest": str(manifest_path),
    }


def _create_zip_archive(source_dir: Path, zip_path: Path, *, overwrite: bool) -> dict[str, Any]:
    """Create a deterministic ZIP archive of ``source_dir`` and return SHA-256 evidence."""
    if zip_path.exists() and not overwrite:
        raise FileExistsError(f"ZIP archive already exists and overwrite=False: {zip_path}")
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    file_count = 0
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for file_path in sorted(p for p in source_dir.rglob("*") if p.is_file()):
            if file_path.resolve() == zip_path.resolve():
                continue
            zf.write(file_path, arcname=str(file_path.relative_to(source_dir)))
            file_count += 1
    sig = _file_signature(zip_path)
    if sig is None or sig[0] <= 0:
        raise RuntimeError(f"Generated ZIP archive is empty: {zip_path}")
    return {
        "path": str(zip_path),
        "file_count": file_count,
        "size_bytes": sig[0],
        "sha256": _sha256_file(zip_path),
    }


def pack_and_go(
    app: Any,
    doc: Any,
    output_dir: str | Path,
    *,
    include_drawings: bool = True,
    include_libraries: bool = True,
    include_suppressed: bool = False,
    skip_styles: bool = True,
    skip_templates: bool = True,
    flatten: bool = False,
    create_zip: bool = False,
    overwrite: bool = False,
    fallback_policy: str = "stage_dependencies",
    workspace_root: str | Path | None = None,
    pack_and_go_factory: Any = None,
) -> dict[str, Any]:
    """Execute Inventor Pack & Go with deterministic reference-preserving staging fallback.

    1-to-1 functional parity with ``sw_delivery.pack_and_go``. Enforces strict workspace
    confinement via ``ensure_inside_cad_workspace()``.
    """
    if fallback_policy not in {"stage_dependencies", "blocked"}:
        raise ValueError("fallback_policy must be 'stage_dependencies' or 'blocked'.")

    target_doc = _require_document(app, doc)
    source_path = _doc_path(target_doc)
    if not source_path or not Path(source_path).is_file():
        raise ValueError("Active Inventor document must be saved to disk before running Pack & Go.")

    target = _resolve_workspace_path(output_dir, workspace_root=workspace_root)
    target.mkdir(parents=True, exist_ok=True)
    existing_files = {str(p): _file_signature(p) for p in target.rglob("*") if p.is_file()}
    if existing_files and not overwrite:
        raise FileExistsError(
            f"Pack & Go target directory is not empty and overwrite is not allowed: {target}"
        )

    dep_graph = collect_dependency_graph(target_doc, include_drawings=include_drawings)
    dependencies = dep_graph["dependencies"]
    dependency_records = dep_graph["dependency_records"]
    associated_drawings = dep_graph["associated_drawings"]
    required_dependencies = _required_pack_dependency_paths(
        dependencies,
        dependency_records,
        associated_drawings,
        include_drawings=include_drawings,
        include_libraries=include_libraries,
        include_suppressed=include_suppressed,
    )

    project_file: str | None = None
    try:
        proj_info = get_active_project_info(app) if app is not None else {}
        project_file = proj_info.get("full_file_name")
    except Exception:
        project_file = None

    fallback_errors: list[str] = []
    native_result: dict[str, Any]
    try:
        native_result = _native_inventor_pack_and_go(
            app,
            source_path,
            target,
            existing_files,
            associated_drawings=associated_drawings,
            include_drawings=include_drawings,
            include_libraries=include_libraries,
            skip_styles=skip_styles,
            skip_templates=skip_templates,
            flatten=flatten,
            overwrite=overwrite,
            pack_and_go_factory=pack_and_go_factory,
        )
    except Exception as exc:
        fallback_errors.append(f"PackAndGoComponent: {type(exc).__name__}: {exc}")
        native_result = {
            "backend": "native_unavailable",
            "document_count": 0,
            "outputs": [],
            "produced_count": 0,
        }

    native_outputs = list(native_result.get("outputs") or [])
    native_missing = _missing_dependency_paths([source_path, *required_dependencies], native_outputs)
    native_audit = build_pack_and_go_audit_matrix(
        source_path,
        dependencies,
        dependency_records,
        associated_drawings,
        native_outputs,
        include_drawings=include_drawings,
        include_libraries=include_libraries,
        include_suppressed=include_suppressed,
    )

    native_ok = (
        bool(native_outputs)
        and not native_missing
        and not native_audit["blocking_error_codes"]
    )

    staged: dict[str, Any] | None = None
    result = dict(native_result)
    missing_dependencies = list(native_missing)

    if native_ok:
        success = True
        status = "pass"
        stage = "save"
        error_code = None
        retryable = False
        manual_review_required = True
        limitations = [
            "Native Inventor Pack & Go outputs still require manual spot-checking of external library references and drawings."
        ]
    elif fallback_policy == "stage_dependencies":
        try:
            staged = _stage_pack_and_go_dependencies(
                source_path,
                required_dependencies,
                target,
                existing_files,
                flatten=flatten,
                overwrite=overwrite,
                project_file=project_file,
            )
        except Exception as exc:
            fallback_errors.append(f"staged_dependencies: {type(exc).__name__}: {exc}")
            staged = None

        if staged is not None:
            success = True
            status = "pilot"
            stage = "review"
            error_code = (
                "INV_PACK_AND_GO_NATIVE_UNAVAILABLE_STAGED"
                if native_result.get("backend") == "native_unavailable"
                else "INV_PACK_AND_GO_NATIVE_INCOMPLETE_STAGED"
            )
            retryable = True
            manual_review_required = True
            limitations = [
                "Native PackAndGoComponent was unavailable or incomplete; generated deterministic reference-preserving staged package.",
                "Verify reopened assembly references inside Autodesk Inventor before external release.",
            ]
            result = {
                **native_result,
                "backend": "inventor_staged_dependencies",
                "document_count": staged["document_count"],
                "outputs": staged["outputs"],
                "produced_count": staged["produced_count"],
                "manifest": staged["manifest"],
            }
            missing_dependencies = _missing_dependency_paths(
                [source_path, *required_dependencies],
                staged["outputs"],
            )
        else:
            success = False
            status = "blocked"
            stage = "review"
            error_code = "INV_PACK_AND_GO_STAGING_FAILED"
            retryable = True
            manual_review_required = True
            limitations = [
                "Both native PackAndGoComponent and deterministic staged fallback failed."
            ]
    else:
        success = False
        status = "blocked"
        stage = "review"
        error_code = "INV_PACK_AND_GO_NATIVE_BLOCKED"
        retryable = True
        manual_review_required = True
        limitations = [
            "Native PackAndGoComponent did not produce a complete package; fallback_policy='blocked' prevented fallback copying."
        ]

    final_audit = build_pack_and_go_audit_matrix(
        source_path,
        dependencies,
        dependency_records,
        associated_drawings,
        result.get("outputs") or [],
        include_drawings=include_drawings,
        include_libraries=include_libraries,
        include_suppressed=include_suppressed,
    )

    zip_info: dict[str, Any] | None = None
    if create_zip and success:
        zip_target = _resolve_workspace_path(
            target.parent / f"{target.name}.zip",
            workspace_root=workspace_root,
        )
        zip_info = _create_zip_archive(target, zip_target, overwrite=overwrite)

    return {
        "ok": success,
        "success": success,
        "status": status,
        "stage": stage,
        "error_code": error_code,
        "retryable": retryable,
        "manual_review_required": manual_review_required,
        "limitations": limitations,
        "source": source_path,
        "output_dir": str(target),
        "backend": result.get("backend"),
        "native_status": "pass" if native_ok else "unavailable_or_incomplete",
        "document_count": result.get("document_count", 0),
        "outputs": result.get("outputs") or [],
        "produced_count": result.get("produced_count", 0),
        "dependencies": dependencies,
        "required_dependencies": required_dependencies,
        "dependency_audit": dependency_records,
        "associated_drawings": associated_drawings,
        "audit_matrix": final_audit,
        "native_audit_matrix": native_audit,
        "missing_dependencies": missing_dependencies,
        "native_missing_dependencies": native_missing,
        "fallback_policy": fallback_policy,
        "fallback_used": staged is not None,
        "manifest": result.get("manifest"),
        "zip_archive": zip_info,
        "fallback_errors": fallback_errors,
        "options": {
            "include_drawings": include_drawings,
            "include_libraries": include_libraries,
            "include_suppressed": include_suppressed,
            "skip_styles": skip_styles,
            "skip_templates": skip_templates,
            "flatten": flatten,
            "create_zip": create_zip,
        },
    }


# ---------------------------------------------------------------------------
# 4. Full Release Package Orchestrator (Pack & Go + Neutrals + BOM + Manifest)
# ---------------------------------------------------------------------------


def build_release_package(
    app: Any,
    doc: Any,
    output_dir: str | Path,
    *,
    export_step_file: bool = True,
    step_protocol: str = "AP214",
    export_pdf_file: bool = True,
    export_dxf_file: bool = False,
    export_dwg_file: bool = False,
    export_sheet_metal_flat_dxf: bool = True,
    include_pack_and_go: bool = True,
    include_drawings: bool = True,
    include_libraries: bool = True,
    include_suppressed: bool = False,
    flatten: bool = False,
    create_zip: bool = False,
    export_bom_csv: bool = True,
    overwrite: bool = False,
    fallback_policy: str = "stage_dependencies",
    workspace_root: str | Path | None = None,
    pack_and_go_factory: Any = None,
) -> dict[str, Any]:
    """Build a complete manufacturing release package strictly inside ``CAD-Workspace\\Inventor``.

    Produces:
    - Native Pack & Go package (or deterministic staged fallback) in ``<output_dir>/native/``
    - Neutral manufacturing deliverables in ``<output_dir>/deliverables/`` (STEP AP214/AP242,
      PDF, DXF/DWG, and Sheet Metal flat-pattern DXFs for sheet metal parts/children)
    - Assembly BOM CSV + BOM traceability matrix
    - Structured ``delivery_manifest.json`` with SHA-256 checksums for every produced artifact
    - Optional ZIP archive ``<output_dir>.zip``
    """
    target_doc = _require_document(app, doc)
    source_path = _doc_path(target_doc)
    if not source_path or not Path(source_path).is_file():
        raise ValueError(
            "Active Inventor document must be saved to disk before building a release package."
        )

    pkg_root = _resolve_workspace_path(output_dir, workspace_root=workspace_root)
    pkg_root.mkdir(parents=True, exist_ok=True)
    stem = Path(source_path).stem
    doc_type = int(getattr(target_doc, "DocumentType", int(DocumentTypeEnum.kUnknownDocumentObject)))

    dep_graph = collect_dependency_graph(target_doc, include_drawings=include_drawings)

    # 1. Pack & Go
    pack_result: dict[str, Any] | None = None
    if include_pack_and_go:
        pack_result = pack_and_go(
            app,
            target_doc,
            pkg_root / "native",
            include_drawings=include_drawings,
            include_libraries=include_libraries,
            include_suppressed=include_suppressed,
            flatten=flatten,
            create_zip=False,
            overwrite=overwrite,
            fallback_policy=fallback_policy,
            workspace_root=workspace_root,
            pack_and_go_factory=pack_and_go_factory,
        )

    # 2. Neutral Manufacturing Deliverables
    deliv_dir = pkg_root / "deliverables"
    deliv_dir.mkdir(parents=True, exist_ok=True)
    neutral_exports: list[dict[str, Any]] = []
    warnings: list[str] = []

    if export_step_file and doc_type in {
        int(DocumentTypeEnum.kPartDocumentObject),
        int(DocumentTypeEnum.kAssemblyDocumentObject),
    }:
        step_target = deliv_dir / f"{stem}.step"
        try:
            step_res = export_step(
                app,
                target_doc,
                step_target,
                protocol=step_protocol,
                overwrite=overwrite,
                workspace_root=workspace_root,
            )
            neutral_exports.append(
                {
                    "format": "STEP",
                    "protocol": step_protocol,
                    "source": source_path,
                    "path": step_res.get("output_path") or str(step_target),
                    "ok": bool(step_res.get("ok")),
                    "size_bytes": step_res.get("size_bytes", 0),
                    "sha256": step_res.get("sha256"),
                }
            )
        except Exception as exc:
            warnings.append(f"STEP export skipped/failed: {exc}")

    # Export PDF / DXF / DWG for drawing doc OR associated drawings
    drawing_targets: list[tuple[Any, str, bool]] = []
    if doc_type == int(DocumentTypeEnum.kDrawingDocumentObject):
        drawing_targets.append((target_doc, source_path, False))
    elif include_drawings:
        docs_col = getattr(app, "Documents", None)
        open_fn = getattr(docs_col, "Open", None) if docs_col is not None else None
        for drw_path in dep_graph["associated_drawings"]:
            if Path(drw_path).is_file() and callable(open_fn):
                try:
                    with silent_operation(app):
                        drw_doc = open_fn(str(drw_path), False)
                    if drw_doc is not None:
                        drawing_targets.append((drw_doc, drw_path, True))
                except Exception as exc:
                    warnings.append(f"Could not open associated drawing '{drw_path}': {exc}")

    for drw_doc, drw_path, opened_here in drawing_targets:
        drw_stem = Path(drw_path).stem
        try:
            if export_pdf_file:
                pdf_target = deliv_dir / f"{drw_stem}.pdf"
                try:
                    pdf_res = export_pdf(
                        app,
                        drw_doc,
                        pdf_target,
                        overwrite=overwrite,
                        workspace_root=workspace_root,
                    )
                    neutral_exports.append(
                        {
                            "format": "PDF",
                            "source": drw_path,
                            "path": pdf_res.get("output_path") or str(pdf_target),
                            "ok": bool(pdf_res.get("ok")),
                            "size_bytes": pdf_res.get("size_bytes", 0),
                            "sha256": pdf_res.get("sha256"),
                        }
                    )
                except Exception as exc:
                    warnings.append(f"PDF export failed for '{drw_path}': {exc}")

            if export_dxf_file:
                dxf_target = deliv_dir / f"{drw_stem}.dxf"
                try:
                    dxf_res = export_dxf(
                        app,
                        drw_doc,
                        dxf_target,
                        overwrite=overwrite,
                        workspace_root=workspace_root,
                    )
                    neutral_exports.append(
                        {
                            "format": "DXF",
                            "source": drw_path,
                            "path": dxf_res.get("output_path") or str(dxf_target),
                            "ok": bool(dxf_res.get("ok")),
                            "size_bytes": dxf_res.get("size_bytes", 0),
                            "sha256": dxf_res.get("sha256"),
                        }
                    )
                except Exception as exc:
                    warnings.append(f"DXF export failed for '{drw_path}': {exc}")

            if export_dwg_file:
                dwg_target = deliv_dir / f"{drw_stem}.dwg"
                try:
                    dwg_res = export_dwg(
                        app,
                        drw_doc,
                        dwg_target,
                        overwrite=overwrite,
                        workspace_root=workspace_root,
                    )
                    neutral_exports.append(
                        {
                            "format": "DWG",
                            "source": drw_path,
                            "path": dwg_res.get("output_path") or str(dwg_target),
                            "ok": bool(dwg_res.get("ok")),
                            "size_bytes": dwg_res.get("size_bytes", 0),
                            "sha256": dwg_res.get("sha256"),
                        }
                    )
                except Exception as exc:
                    warnings.append(f"DWG export failed for '{drw_path}': {exc}")
        finally:
            if opened_here:
                close_fn = getattr(drw_doc, "Close", None)
                if callable(close_fn):
                    try:
                        close_fn(True)
                    except Exception:
                        pass

    # Export Flat-Pattern DXF for Sheet Metal part or Sheet Metal children
    if export_sheet_metal_flat_dxf:
        sm_candidates: list[tuple[Any, str]] = []
        if doc_type == int(DocumentTypeEnum.kPartDocumentObject):
            try:
                if is_sheet_metal_document(target_doc):
                    sm_candidates.append((target_doc, source_path))
            except Exception:
                pass
        for child in dep_graph.get("sheet_metal_children") or ():
            if child.get("doc") is not None:
                sm_candidates.append((child["doc"], child["path"]))

        if sm_candidates:
            fp_dir = deliv_dir / "flat_patterns"
            fp_dir.mkdir(parents=True, exist_ok=True)
            for sm_doc, sm_path in sm_candidates:
                fp_target = fp_dir / f"{Path(sm_path).stem}_flat.dxf"
                try:
                    fp_res = export_flat_pattern_dxf(
                        app,
                        sm_doc,
                        fp_target,
                        overwrite=overwrite,
                        workspace_root=workspace_root,
                    )
                    neutral_exports.append(
                        {
                            "format": "FLAT_PATTERN_DXF",
                            "source": sm_path,
                            "path": fp_res.get("output_path") or str(fp_target),
                            "ok": bool(fp_res.get("ok")),
                            "size_bytes": fp_res.get("size_bytes", 0),
                            "sha256": fp_res.get("sha256"),
                        }
                    )
                except Exception as exc:
                    warnings.append(f"Flat-pattern DXF export failed for '{sm_path}': {exc}")

    # 3. BOM CSV & Traceability Matrix
    bom_result: dict[str, Any] | None = None
    bom_rows: list[dict[str, Any]] = []
    if doc_type == int(DocumentTypeEnum.kAssemblyDocumentObject):
        if export_bom_csv:
            bom_target = pkg_root / f"{stem}_bom.csv"
            bom_result = export_assembly_bom_csv(
                target_doc,
                bom_target,
                overwrite=overwrite,
                workspace_root=workspace_root,
            )
            bom_rows = list(bom_result.get("rows") or [])
        else:
            bom_rows = collect_assembly_bom(target_doc)

    primary_drawing = (
        source_path
        if doc_type == int(DocumentTypeEnum.kDrawingDocumentObject)
        else (dep_graph["associated_drawings"][0] if dep_graph["associated_drawings"] else "")
    )
    traceability = build_bom_traceability(
        bom_rows,
        model_path=source_path,
        drawing_path=primary_drawing,
        neutral_exports=neutral_exports,
    )

    # 4. Write delivery_manifest.json with full SHA-256 inventory
    manifest_path = pkg_root / "delivery_manifest.json"
    if manifest_path.exists() and not overwrite:
        raise FileExistsError(
            f"delivery_manifest.json already exists and overwrite=False: {manifest_path}"
        )

    pack_ok = True if pack_result is None else bool(pack_result.get("ok"))
    exports_ok = all(item.get("ok", False) for item in neutral_exports)
    overall_ok = pack_ok and exports_ok

    manifest_data: dict[str, Any] = {
        "schema_version": "1.0",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "status": "pass" if overall_ok and not warnings else "review_required" if overall_ok else "blocked",
        "source": {
            "path": source_path,
            "document_type": document_type_name(doc_type),
            "sha256": _sha256_file(Path(source_path)),
        },
        "output_dir": str(pkg_root),
        "pack_and_go": pack_result,
        "neutral_exports": neutral_exports,
        "bom_csv": bom_result,
        "bom_traceability": traceability,
        "warnings": warnings,
        "manual_review_required": True,
    }
    manifest_path.write_text(json.dumps(manifest_data, indent=2), encoding="utf-8")
    manifest_sha = _sha256_file(manifest_path)

    zip_info: dict[str, Any] | None = None
    if create_zip and overall_ok:
        zip_target = _resolve_workspace_path(
            pkg_root.parent / f"{pkg_root.name}.zip",
            workspace_root=workspace_root,
        )
        zip_info = _create_zip_archive(pkg_root, zip_target, overwrite=overwrite)

    return {
        "ok": overall_ok,
        "status": manifest_data["status"],
        "output_dir": str(pkg_root),
        "manifest_path": str(manifest_path),
        "manifest_sha256": manifest_sha,
        "pack_and_go": pack_result,
        "neutral_exports": neutral_exports,
        "neutral_export_count": len(neutral_exports),
        "bom_csv": bom_result,
        "bom_traceability": traceability,
        "zip_archive": zip_info,
        "warnings": warnings,
        "manual_review_required": True,
    }


# ---------------------------------------------------------------------------
# 5. Version-Gated replace_bom_view (Major >= 31 / Inventor 2027)
# ---------------------------------------------------------------------------


def replace_bom_view(
    app: Any,
    doc: Any = None,
    *,
    source_view_name: str = "Structured",
    target_view_name: str | None = None,
    target_view_type: str = "parts_only",
    options: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Replace an assembly BOM view (strictly gated to Inventor ``Major >= 31`` / 2027).

    Inventor 2021 (Major 25) TypeLib verification confirms ``BOMView`` exposes only
    13 members (``Export``, ``Renumber``, ``Sort``, ``Sort2``, ``BOMRows``, etc.) and
    does not provide BOM view replacement. On ``Major < 31``, returns a clean,
    non-crashing structured ``capability_gap`` skip notice aligned with
    ``scripts/core/capability.py`` and ``references/clone_port_map.md``.
    """
    sw_ver = getattr(app, "SoftwareVersion", None) if app is not None else None
    raw_major = getattr(sw_ver, "Major", None) if sw_ver is not None else None
    major = int(raw_major) if raw_major is not None else 25

    cap_status = get_capability_status("replace_bom_view", major=major)
    if not cap_status.get("available", False):
        gap = capability_gap(
            "replace_bom_view",
            reason=(
                f"BOMView replacement requires Autodesk Inventor Major >= 31 (Inventor 2027); "
                f"detected Major {major}. Use BOM.StructuredViewEnabled / BOM.PartsOnlyViewEnabled "
                f"and extract_assembly_bom() on Inventor 2021-2026."
            ),
            searched_existing_tools=True,
            searched_backends=True,
        )
        return {
            "ok": False,
            "skipped": True,
            "status": "capability_gap",
            "detected_major": major,
            "required_major": int(cap_status.get("min_major", 31)),
            "capability_status": cap_status,
            "capability_gap": gap,
            "source_view_name": source_view_name,
            "target_view_name": target_view_name,
            "target_view_type": target_view_type,
        }

    target_doc = _require_document(app, doc)
    doc_type = int(getattr(target_doc, "DocumentType", int(DocumentTypeEnum.kUnknownDocumentObject)))
    if doc_type != int(DocumentTypeEnum.kAssemblyDocumentObject):
        raise ValueError(
            f"replace_bom_view requires an AssemblyDocument (.iam); got {document_type_name(doc_type)}."
        )

    comp_def = getattr(target_doc, "ComponentDefinition", None)
    bom = getattr(comp_def, "BOM", None) if comp_def is not None else None
    bom_views = getattr(bom, "BOMViews", None) if bom is not None else None
    if bom_views is None:
        raise RuntimeError("AssemblyDocument.ComponentDefinition.BOM.BOMViews is unavailable.")

    replace_fn = getattr(bom_views, "ReplaceBOMView", None) or getattr(bom, "ReplaceBOMView", None)
    if not callable(replace_fn):
        gap = capability_gap(
            "replace_bom_view",
            reason=(
                f"Inventor Major {major} detected, but BOMViews.ReplaceBOMView COM method is not exposed "
                f"on this BOM object."
            ),
        )
        return {
            "ok": False,
            "skipped": True,
            "status": "capability_gap",
            "detected_major": major,
            "required_major": 31,
            "capability_status": cap_status,
            "capability_gap": gap,
        }

    with silent_operation(app):
        replaced = (
            replace_fn(source_view_name, target_view_name or target_view_type, dict(options))
            if options
            else replace_fn(source_view_name, target_view_name or target_view_type)
        )

    return {
        "ok": True,
        "skipped": False,
        "status": "pass",
        "detected_major": major,
        "source_view_name": source_view_name,
        "target_view_name": target_view_name or target_view_type,
        "target_view_type": target_view_type,
        "replaced_view_name": str(getattr(replaced, "Name", target_view_name or target_view_type)),
    }


__all__ = [
    "NATIVE_ALL_EXTENSIONS",
    "NATIVE_DRAWING_EXTENSIONS",
    "NATIVE_MODEL_EXTENSIONS",
    "build_bom_traceability",
    "build_pack_and_go_audit_matrix",
    "build_release_package",
    "collect_assembly_bom",
    "collect_dependency_graph",
    "export_assembly_bom_csv",
    "pack_and_go",
    "replace_bom_view",
]
