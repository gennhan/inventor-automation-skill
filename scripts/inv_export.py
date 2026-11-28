"""Autodesk Inventor safe native save and Translator Add-in export engine.

1-to-1 enterprise port of ``sw_export.py`` adapted to Autodesk Inventor
(2021-2027, Major 25-31):
- Enforces strict workspace boundary isolation via ``ensure_inside_cad_workspace()``
  on EVERY output path (``.ipt``, ``.iam``, ``.idw``, ``.dwg``, ``.step``,
  ``.stp``, ``.stl``, ``.igs``, ``.iges``, ``.sat``, ``.obj``, ``.x_t``,
  ``.x_b``, ``.pdf``, ``.dxf``).
- Wraps every save/export operation in ``silent_operation(app)`` to prevent
  blocking modal Inventor prompts.
- Uses TypeLib & manifest-verified Translator Add-in CLSIDs from ``inv_enums.py``
  and verified ``TranslatorAddIn.HasSaveCopyAsOptions`` / ``SaveCopyAs``
  signatures (``TranslationContext``, ``NameValueMap``, ``DataMedium``).
- Verifies every produced file for non-zero size, ``produced_this_run``
  timestamp/size change, and SHA-256 checksum.
- Emits structured ``capability_gap`` diagnostics when a requested Translator
  Add-in is unavailable in the attached Inventor installation.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Any, Mapping, Sequence

try:
    from inv_connect import (
        ensure_inside_cad_workspace,
        get_cad_workspace_root,
        iter_com_collection,
        silent_operation,
    )
    from inv_enums import (
        DWG_TRANSLATOR_CLSID,
        DXF_TRANSLATOR_CLSID,
        IGES_TRANSLATOR_CLSID,
        JT_TRANSLATOR_CLSID,
        OBJ_TRANSLATOR_CLSID,
        PARASOLID_BINARY_TRANSLATOR_CLSID,
        PARASOLID_TEXT_TRANSLATOR_CLSID,
        PDF_TRANSLATOR_CLSID,
        SAT_TRANSLATOR_CLSID,
        STEP_TRANSLATOR_CLSID,
        STL_TRANSLATOR_CLSID,
        DocumentTypeEnum,
        IOMechanismEnum,
        PrintRangeEnum,
        STEPApplicationProtocolEnum,
        STLExportUnitsEnum,
        STLOutputFileTypeEnum,
        STLResolutionEnum,
        TRANSLATOR_CLSIDS,
        document_type_name,
    )
except ImportError:
    from .inv_connect import (  # type: ignore[no-redef]
        ensure_inside_cad_workspace,
        get_cad_workspace_root,
        iter_com_collection,
        silent_operation,
    )
    from .inv_enums import (  # type: ignore[no-redef]
        DWG_TRANSLATOR_CLSID,
        DXF_TRANSLATOR_CLSID,
        IGES_TRANSLATOR_CLSID,
        JT_TRANSLATOR_CLSID,
        OBJ_TRANSLATOR_CLSID,
        PARASOLID_BINARY_TRANSLATOR_CLSID,
        PARASOLID_TEXT_TRANSLATOR_CLSID,
        PDF_TRANSLATOR_CLSID,
        SAT_TRANSLATOR_CLSID,
        STEP_TRANSLATOR_CLSID,
        STL_TRANSLATOR_CLSID,
        DocumentTypeEnum,
        IOMechanismEnum,
        PrintRangeEnum,
        STEPApplicationProtocolEnum,
        STLExportUnitsEnum,
        STLOutputFileTypeEnum,
        STLResolutionEnum,
        TRANSLATOR_CLSIDS,
        document_type_name,
    )


NATIVE_EXTENSIONS: frozenset[str] = frozenset({".ipt", ".iam", ".idw", ".dwg"})

SUPPORTED_EXPORT_FORMATS: frozenset[str] = frozenset(
    {
        ".ipt",
        ".iam",
        ".idw",
        ".step",
        ".stp",
        ".stl",
        ".igs",
        ".iges",
        ".sat",
        ".obj",
        ".x_t",
        ".x_b",
        ".pdf",
        ".dxf",
        ".dwg",
        ".jt",
    }
)

SUPPORTED_BATCH_FORMATS: frozenset[str] = frozenset(
    {
        ".step",
        ".stp",
        ".stl",
        ".igs",
        ".iges",
        ".sat",
        ".obj",
        ".x_t",
        ".x_b",
        ".pdf",
        ".dxf",
        ".dwg",
        ".jt",
    }
)

_STEP_PROTOCOL_MAP: dict[str, int] = {
    "ap203": int(STEPApplicationProtocolEnum.AP203),
    "203": int(STEPApplicationProtocolEnum.AP203),
    "2": int(STEPApplicationProtocolEnum.AP203),
    "ap214": int(STEPApplicationProtocolEnum.AP214),
    "214": int(STEPApplicationProtocolEnum.AP214),
    "3": int(STEPApplicationProtocolEnum.AP214),
    "ap242": int(STEPApplicationProtocolEnum.AP242),
    "242": int(STEPApplicationProtocolEnum.AP242),
    "5": int(STEPApplicationProtocolEnum.AP242),
}

_STL_UNITS_MAP: dict[str, int] = {
    "in": int(STLExportUnitsEnum.kSTLUnitsInch),
    "inch": int(STLExportUnitsEnum.kSTLUnitsInch),
    "ft": int(STLExportUnitsEnum.kSTLUnitsFoot),
    "foot": int(STLExportUnitsEnum.kSTLUnitsFoot),
    "cm": int(STLExportUnitsEnum.kSTLUnitsCentimeter),
    "centimeter": int(STLExportUnitsEnum.kSTLUnitsCentimeter),
    "mm": int(STLExportUnitsEnum.kSTLUnitsMillimeter),
    "millimeter": int(STLExportUnitsEnum.kSTLUnitsMillimeter),
    "m": int(STLExportUnitsEnum.kSTLUnitsMeter),
    "meter": int(STLExportUnitsEnum.kSTLUnitsMeter),
    "um": int(STLExportUnitsEnum.kSTLUnitsMicron),
    "micron": int(STLExportUnitsEnum.kSTLUnitsMicron),
}

_STL_RESOLUTION_MAP: dict[str, int] = {
    "fine": int(STLResolutionEnum.kSTLResolutionHigh),
    "high": int(STLResolutionEnum.kSTLResolutionHigh),
    "medium": int(STLResolutionEnum.kSTLResolutionMedium),
    "coarse": int(STLResolutionEnum.kSTLResolutionLow),
    "low": int(STLResolutionEnum.kSTLResolutionLow),
    "custom": int(STLResolutionEnum.kSTLResolutionCustom),
    "brep": int(STLResolutionEnum.kSTLResolutionBRep),
}

_PRINT_RANGE_MAP: dict[str, int] = {
    "current": int(PrintRangeEnum.kPrintCurrentSheet),
    "all": int(PrintRangeEnum.kPrintAllSheets),
    "range": int(PrintRangeEnum.kPrintSheetRange),
}

_EXTENSION_TO_TRANSLATOR_KEY: dict[str, str] = {
    ".step": "STEP",
    ".stp": "STEP",
    ".stl": "STL",
    ".igs": "IGES",
    ".iges": "IGES",
    ".sat": "SAT",
    ".obj": "OBJ",
    ".x_t": "PARASOLID_TEXT",
    ".x_b": "PARASOLID_BINARY",
    ".pdf": "PDF",
    ".dxf": "DXF",
    ".dwg": "DWG",
    ".jt": "JT",
}


# ---------------------------------------------------------------------------
# Internal Helpers: File Signatures, Hashing, Workspace Guard, NameValueMap
# ---------------------------------------------------------------------------


def _sha256_file(path: Path) -> str:
    """Compute SHA-256 hex digest of an existing file."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _file_signature(path: Path) -> tuple[int, int] | None:
    """Return ``(size_bytes, mtime_ns)`` if path is an existing regular file, else None."""
    if not path.is_file():
        return None
    stat = path.stat()
    return stat.st_size, stat.st_mtime_ns


def _resolve_output_path(
    target_path: str | Path,
    *,
    workspace_root: str | Path | None = None,
) -> Path:
    """Expand and validate that ``target_path`` resolves strictly inside CAD-Workspace\\Inventor."""
    ws_root = (
        Path(workspace_root).expanduser().resolve()
        if workspace_root is not None
        else get_cad_workspace_root()
    )
    expanded = os.path.expandvars(str(target_path))
    raw = Path(expanded).expanduser()
    return ensure_inside_cad_workspace(raw, workspace_root=ws_root)


def _normalize_format(format_ext: str) -> str:
    """Normalize and validate an export extension (e.g. 'step' -> '.step')."""
    ext = str(format_ext or "").strip().lower()
    if not ext:
        raise ValueError("Export format extension must not be empty.")
    if not ext.startswith("."):
        ext = f".{ext}"
    if ext not in SUPPORTED_EXPORT_FORMATS:
        raise ValueError(
            f"Unsupported export format '{ext}'. Supported: {sorted(SUPPORTED_EXPORT_FORMATS)}"
        )
    return ext


def _require_document(app: Any, doc: Any = None) -> Any:
    """Return ``doc`` or ``app.ActiveDocument``, raising RuntimeError when unavailable."""
    target = doc if doc is not None else getattr(app, "ActiveDocument", None)
    if target is None:
        raise RuntimeError("No active Autodesk Inventor document is open for save/export.")
    return target


def _set_nvm_option(options: Any, key: str, value: Any) -> None:
    """Safely set or overwrite a key on an Inventor NameValueMap (COM and mock-safe)."""
    key_str = str(key)
    # 1. Inspect existing keys (Inventor NameValueMap is 1-based and throws on Add() for existing keys)
    existing_keys: set[str] = set()
    try:
        count = int(getattr(options, "Count", 0) or 0)
        name_fn = getattr(options, "Name", None)
        if callable(name_fn) and count > 0:
            for idx in range(1, count + 1):
                existing_keys.add(str(name_fn(idx)))
    except Exception:
        existing_keys = set()

    # 2. If key already exists on a real COM NameValueMap, update via DISPATCH_PROPERTYPUT on Value
    if key_str in existing_keys:
        oleobj = getattr(options, "_oleobj_", None)
        if oleobj is not None:
            try:
                import pythoncom  # type: ignore[import-not-found]
                dispid = oleobj.GetIDsOfNames("Value")
                oleobj.Invoke(dispid, 0, pythoncom.DISPATCH_PROPERTYPUT, 0, key_str, value)
                return
            except Exception:
                pass
        remove_fn = getattr(options, "Remove", None)
        add_fn = getattr(options, "Add", None)
        if callable(remove_fn) and callable(add_fn):
            try:
                remove_fn(key_str)
                add_fn(key_str, value)
                return
            except Exception:
                pass

    # 3. Try direct set_Value / item assignment / Add (covers mocks and newly added COM keys)
    set_val_fn = getattr(options, "set_Value", None)
    if callable(set_val_fn):
        try:
            set_val_fn(key_str, value)
            return
        except Exception:
            pass

    add_fn = getattr(options, "Add", None)
    if callable(add_fn):
        try:
            add_fn(key_str, value)
            return
        except Exception:
            # Final fallback if key existed but Count/Name probe did not catch it
            oleobj = getattr(options, "_oleobj_", None)
            if oleobj is not None:
                import pythoncom  # type: ignore[import-not-found]
                dispid = oleobj.GetIDsOfNames("Value")
                oleobj.Invoke(dispid, 0, pythoncom.DISPATCH_PROPERTYPUT, 0, key_str, value)
                return
            raise

    if isinstance(options, dict) or hasattr(options, "__setitem__"):
        options[key_str] = value
        return

    raise TypeError(f"Unsupported NameValueMap object: {type(options).__name__}")


def _snapshot_nvm_options(options: Any) -> dict[str, Any]:
    """Read back NameValueMap entries when inspectable (best effort, never fails export)."""
    if options is None:
        return {}
    raw_value = getattr(options, "Value", None)
    if isinstance(raw_value, dict):
        return dict(raw_value)
    as_dict = getattr(options, "as_dict", None)
    if callable(as_dict):
        try:
            return dict(as_dict())
        except Exception:
            return {}
    return {}


def _verify_written_file(
    resolved: Path,
    before_sig: tuple[int, int] | None,
    *,
    allow_unchanged_mtime: bool = False,
) -> dict[str, Any]:
    """Verify non-empty file existence, produced_this_run evidence, and SHA-256 checksum."""
    after_sig = _file_signature(resolved)
    exists = after_sig is not None
    size_bytes = after_sig[0] if after_sig is not None else 0
    non_empty = exists and size_bytes > 0
    if not non_empty:
        return {
            "exists": exists,
            "size_bytes": size_bytes,
            "sha256": None,
            "produced_this_run": False,
        }

    sha256 = _sha256_file(resolved)
    if before_sig is None or allow_unchanged_mtime:
        produced = True
    else:
        produced = after_sig != before_sig

    return {
        "exists": True,
        "size_bytes": size_bytes,
        "sha256": sha256,
        "produced_this_run": bool(produced),
    }


def _build_translator_gap(
    format_name: str,
    clsid: str,
    reason: str,
) -> dict[str, Any]:
    """Build a structured capability_gap payload when a Translator Add-in is unavailable."""
    return {
        "capability_id": f"translator_{format_name.lower()}",
        "format": format_name.upper(),
        "clsid": clsid,
        "status": "unsupported",
        "reason": reason,
        "remediation": (
            f"Verify that the Autodesk Inventor '{format_name.upper()}' Translator Add-in "
            f"(CLSID {clsid}) is installed, enabled, and not blocked in Add-In Manager."
        ),
    }


# ---------------------------------------------------------------------------
# Translator Add-In Lookup & Activation
# ---------------------------------------------------------------------------


def find_translator_addin(
    app: Any,
    format_key_or_clsid: str,
    *,
    activate: bool = True,
) -> tuple[Any | None, dict[str, Any]]:
    """Locate and optionally activate an Autodesk Inventor TranslatorAddIn by format key or CLSID.

    Returns ``(addin_or_None, metadata_dict)``. Never raises for missing add-ins so
    callers can emit structured ``capability_gap`` diagnostics.
    """
    token = str(format_key_or_clsid or "").strip()
    upper = token.upper()
    if upper in TRANSLATOR_CLSIDS:
        format_label = upper
        clsid = TRANSLATOR_CLSIDS[upper]
    else:
        clsid = token
        format_label = next(
            (key for key, cid in TRANSLATOR_CLSIDS.items() if cid.lower() == clsid.lower()),
            clsid,
        )

    addins = getattr(app, "ApplicationAddIns", None)
    if addins is None:
        return None, {
            "found": False,
            "activated": False,
            "format": format_label,
            "clsid": clsid,
            "display_name": None,
            "error": "ApplicationAddIns collection is unavailable on Inventor Application object.",
            "capability_gap": _build_translator_gap(
                format_label,
                clsid,
                "ApplicationAddIns collection is unavailable.",
            ),
        }

    addin = None
    try:
        addin = addins.ItemById(clsid)
    except Exception:
        addin = None

    if addin is None:
        target_lower = clsid.lower()
        try:
            for _idx, candidate in iter_com_collection(addins):
                cid = str(getattr(candidate, "ClassIdString", "") or "").strip().lower()
                if cid == target_lower:
                    addin = candidate
                    break
        except Exception:
            addin = None

    if addin is None:
        msg = f"Autodesk Inventor Translator Add-in '{format_label}' (CLSID {clsid}) is not installed."
        return None, {
            "found": False,
            "activated": False,
            "format": format_label,
            "clsid": clsid,
            "display_name": None,
            "error": msg,
            "capability_gap": _build_translator_gap(format_label, clsid, msg),
        }

    display_name = str(getattr(addin, "DisplayName", "") or format_label)
    activated = bool(getattr(addin, "Activated", False))
    if activate and not activated:
        try:
            activate_fn = getattr(addin, "Activate", None)
            if callable(activate_fn):
                activate_fn()
            activated = bool(getattr(addin, "Activated", True))
        except Exception as exc:
            msg = f"Failed to activate Translator Add-in '{display_name}' ({clsid}): {exc}"
            return None, {
                "found": True,
                "activated": False,
                "format": format_label,
                "clsid": clsid,
                "display_name": display_name,
                "error": msg,
                "capability_gap": _build_translator_gap(format_label, clsid, msg),
            }

    return addin, {
        "found": True,
        "activated": activated,
        "format": format_label,
        "clsid": clsid,
        "display_name": display_name,
    }


# ---------------------------------------------------------------------------
# 1. Safe Native Document Save & Save As (.ipt / .iam / .idw / .dwg)
# ---------------------------------------------------------------------------


def save_document(
    app: Any,
    doc: Any = None,
    *,
    save_dependents: bool = False,
    workspace_root: str | Path | None = None,
) -> dict[str, Any]:
    """Save an already-named Inventor document strictly inside ``CAD-Workspace\\Inventor``.

    Refuses unnamed documents (use ``save_document_as``) and refuses any path outside
    the allowed CAD workspace. Wraps COM calls in ``silent_operation(app)`` and verifies
    non-empty file size + SHA-256 digest.
    """
    target = _require_document(app, doc)
    existing_path = str(getattr(target, "FullFileName", "") or "").strip()
    if not existing_path:
        raise ValueError(
            "Document has never been saved; call save_document_as() with a path inside CAD-Workspace\\Inventor."
        )

    resolved = _resolve_output_path(existing_path, workspace_root=workspace_root)
    before_sig = _file_signature(resolved)

    with silent_operation(app):
        if save_dependents and callable(getattr(target, "Save2", None)):
            target.Save2(True)
        else:
            target.Save()

    evidence = _verify_written_file(resolved, before_sig, allow_unchanged_mtime=True)
    doc_type = int(getattr(target, "DocumentType", int(DocumentTypeEnum.kUnknownDocumentObject)))
    ok = evidence["exists"] and evidence["size_bytes"] > 0

    return {
        "ok": ok,
        "success": ok,
        "status": "ok" if ok else "failed",
        "action": "save",
        "output_path": str(resolved),
        "format": resolved.suffix.lower(),
        "display_name": str(getattr(target, "DisplayName", "") or resolved.name),
        "document_type": document_type_name(doc_type),
        "save_dependents": bool(save_dependents),
        **evidence,
        **(
            {}
            if ok
            else {
                "error": f"Document.Save() completed, but verified non-empty file not found at '{resolved}'."
            }
        ),
    }


def save_document_as(
    app: Any,
    output_path: str | Path,
    doc: Any = None,
    *,
    save_copy_as: bool = False,
    overwrite: bool = True,
    workspace_root: str | Path | None = None,
) -> dict[str, Any]:
    """Save an Inventor document to a native path (``.ipt``/``.iam``/``.idw``/``.dwg``) inside workspace.

    Enforces ``ensure_inside_cad_workspace()`` before creating parent directories or calling
    ``Document.SaveAs(FileName, SaveCopyAs)`` inside ``silent_operation(app)``.
    """
    target = _require_document(app, doc)
    resolved = _resolve_output_path(output_path, workspace_root=workspace_root)

    ext = resolved.suffix.lower()
    if ext not in NATIVE_EXTENSIONS:
        raise ValueError(
            f"Native SaveAs requires extension in {sorted(NATIVE_EXTENSIONS)}; got '{ext}'. "
            "Use export_model() or export_step()/export_stl() for neutral CAD exports."
        )

    before_sig = _file_signature(resolved)
    if before_sig is not None and not overwrite:
        return {
            "ok": False,
            "success": False,
            "status": "blocked",
            "action": "save_as",
            "output_path": str(resolved),
            "format": ext,
            "exists": True,
            "size_bytes": before_sig[0],
            "produced_this_run": False,
            "error": "Target file already exists and overwrite=False.",
        }

    resolved.parent.mkdir(parents=True, exist_ok=True)
    with silent_operation(app):
        target.SaveAs(str(resolved), bool(save_copy_as))

    evidence = _verify_written_file(resolved, before_sig, allow_unchanged_mtime=True)
    doc_type = int(getattr(target, "DocumentType", int(DocumentTypeEnum.kUnknownDocumentObject)))
    ok = evidence["exists"] and evidence["size_bytes"] > 0

    return {
        "ok": ok,
        "success": ok,
        "status": "ok" if ok else "failed",
        "action": "save_copy_as" if save_copy_as else "save_as",
        "output_path": str(resolved),
        "format": ext,
        "display_name": str(getattr(target, "DisplayName", "") or resolved.name),
        "document_type": document_type_name(doc_type),
        "save_copy_as": bool(save_copy_as),
        **evidence,
        **(
            {}
            if ok
            else {
                "error": f"Document.SaveAs() completed, but no non-empty file was found at '{resolved}'."
            }
        ),
    }


# ---------------------------------------------------------------------------
# 2. Generic Translator Add-In Export Engine
# ---------------------------------------------------------------------------


def export_via_translator(
    app: Any,
    doc: Any,
    output_path: str | Path,
    clsid_or_key: str,
    options_dict: Mapping[str, Any] | None = None,
    *,
    format_name: str = "",
    io_mechanism: int = int(IOMechanismEnum.kFileBrowseIOMechanism),
    overwrite: bool = True,
    workspace_root: str | Path | None = None,
) -> dict[str, Any]:
    """Export an Inventor document through a verified ``TranslatorAddIn.SaveCopyAs`` pipeline.

    Verified TypeLib COM call sequence:
    1. Resolve & enforce ``ensure_inside_cad_workspace(output_path)``.
    2. Locate & activate ``TranslatorAddIn`` via ``ApplicationAddIns.ItemById(clsid)``.
    3. Create ``TranslationContext`` (``Type = kFileBrowseIOMechanism = 13059``),
       ``NameValueMap``, and ``DataMedium`` (``FileName = str(resolved)``).
    4. Query ``addin.HasSaveCopyAsOptions(doc, context, options)`` and populate ``options``.
    5. Execute ``addin.SaveCopyAs(doc, context, options, data_medium)`` inside
       ``silent_operation(app)``.
    6. Verify non-empty output artifact, ``produced_this_run``, and SHA-256 checksum.
    """
    target = _require_document(app, doc)
    resolved = _resolve_output_path(output_path, workspace_root=workspace_root)
    fmt_label = (format_name or resolved.suffix.lstrip(".") or clsid_or_key).upper()

    before_sig = _file_signature(resolved)
    if before_sig is not None and not overwrite:
        return {
            "ok": False,
            "success": False,
            "status": "blocked",
            "format": fmt_label,
            "output_path": str(resolved),
            "exists": True,
            "size_bytes": before_sig[0],
            "produced_this_run": False,
            "error": "Target file already exists and overwrite=False.",
        }

    addin, addin_meta = find_translator_addin(app, clsid_or_key, activate=True)
    if addin is None:
        return {
            "ok": False,
            "success": False,
            "status": "unsupported",
            "format": fmt_label,
            "output_path": str(resolved),
            "translator": addin_meta,
            "capability_gap": addin_meta.get("capability_gap"),
            "error_code": "TRANSLATOR_ADDIN_UNAVAILABLE",
            "error": addin_meta.get("error", f"Translator '{fmt_label}' is unavailable."),
            "exists": before_sig is not None,
            "size_bytes": before_sig[0] if before_sig else 0,
            "sha256": None,
            "produced_this_run": False,
        }

    transient_objects = getattr(app, "TransientObjects", None)
    if transient_objects is None:
        raise RuntimeError("Inventor Application.TransientObjects is unavailable for Translator export.")

    resolved.parent.mkdir(parents=True, exist_ok=True)
    applied_options: dict[str, Any] = {}
    has_options = False

    with silent_operation(app):
        context = transient_objects.CreateTranslationContext()
        context.Type = int(io_mechanism)
        options = transient_objects.CreateNameValueMap()
        data_medium = transient_objects.CreateDataMedium()
        data_medium.FileName = str(resolved)

        has_options_fn = getattr(addin, "HasSaveCopyAsOptions", None)
        if callable(has_options_fn):
            has_options = bool(has_options_fn(target, context, options))
        else:
            has_options = True

        if has_options and options_dict:
            for key, value in options_dict.items():
                if value is None:
                    continue
                _set_nvm_option(options, str(key), value)
                applied_options[str(key)] = value

        addin.SaveCopyAs(target, context, options, data_medium)

    evidence = _verify_written_file(
        resolved,
        before_sig,
        allow_unchanged_mtime=(before_sig is None),
    )
    ok = evidence["exists"] and evidence["size_bytes"] > 0 and evidence["produced_this_run"]

    result: dict[str, Any] = {
        "ok": ok,
        "success": ok,
        "status": "ok" if ok else "failed",
        "format": fmt_label,
        "extension": resolved.suffix.lower(),
        "output_path": str(resolved),
        "translator": {
            "clsid": addin_meta["clsid"],
            "display_name": addin_meta["display_name"],
            "activated": addin_meta["activated"],
            "has_save_copy_as_options": has_options,
        },
        "options_applied": applied_options or _snapshot_nvm_options(options),
        **evidence,
    }
    if not ok:
        result["error"] = (
            f"Translator '{fmt_label}' SaveCopyAs completed, but no new non-empty file was detected at '{resolved}'."
        )
    return result


# ---------------------------------------------------------------------------
# 3. Format-Specific Export Helpers (1-to-1 Parity with sw_export.py + SAT/OBJ)
# ---------------------------------------------------------------------------


def export_step(
    app: Any,
    doc: Any,
    output_path: str | Path,
    *,
    protocol: str | int = "AP214",
    author: str = "",
    organization: str = "",
    description: str = "",
    include_sketches: bool = False,
    overwrite: bool = True,
    workspace_root: str | Path | None = None,
) -> dict[str, Any]:
    """Export an Inventor document to STEP (``.step``/``.stp``) via verified STEP Translator Add-in.

    ``protocol`` defaults to ``AP214`` (``ApplicationProtocolType = 3``); also accepts
    ``AP203`` (``2``) and ``AP242`` (``5``).
    """
    proto_token = str(protocol if protocol is not None else "AP214").strip().lower()
    if proto_token not in _STEP_PROTOCOL_MAP:
        raise ValueError(
            f"Unsupported STEP protocol '{protocol}'. Expected 'AP203' (2), 'AP214' (3), or 'AP242' (5)."
        )
    proto_code = _STEP_PROTOCOL_MAP[proto_token]
    proto_label = {2: "AP203", 3: "AP214", 5: "AP242"}[proto_code]

    out = Path(output_path)
    if out.suffix.lower() not in {".step", ".stp"}:
        out = out.with_suffix(".step")

    options: dict[str, Any] = {
        "ApplicationProtocolType": proto_code,
        "IncludeSketches": bool(include_sketches),
    }
    if author:
        options["Author"] = str(author)
    if organization:
        options["Organization"] = str(organization)
    if description:
        options["Description"] = str(description)

    result = export_via_translator(
        app,
        doc,
        out,
        STEP_TRANSLATOR_CLSID,
        options,
        format_name="STEP",
        overwrite=overwrite,
        workspace_root=workspace_root,
    )
    result["protocol"] = proto_label
    result["application_protocol_type"] = proto_code
    if result.get("ok"):
        result["step_path"] = result["output_path"]
    return result


def export_stl(
    app: Any,
    doc: Any,
    output_path: str | Path,
    *,
    units: str = "mm",
    resolution: str = "fine",
    binary: bool = True,
    export_file_structure: str = "one_file",
    overwrite: bool = True,
    workspace_root: str | Path | None = None,
) -> dict[str, Any]:
    """Export an Inventor document to STL (``.stl``) with explicit mm units, binary/ASCII, and resolution."""
    units_key = str(units or "mm").strip().lower()
    if units_key not in _STL_UNITS_MAP:
        raise ValueError(
            f"Unsupported STL export units '{units}'. Expected one of: {sorted(_STL_UNITS_MAP)}"
        )
    res_key = str(resolution or "fine").strip().lower()
    if res_key not in _STL_RESOLUTION_MAP:
        raise ValueError(
            f"Unsupported STL resolution '{resolution}'. Expected: fine/high, medium, coarse/low, custom, or brep."
        )
    struct_key = str(export_file_structure or "one_file").strip().lower()
    if struct_key not in {"one_file", "one_file_per_instance"}:
        raise ValueError(
            f"Unsupported export_file_structure '{export_file_structure}'. Expected 'one_file' or 'one_file_per_instance'."
        )

    out = Path(output_path)
    if out.suffix.lower() != ".stl":
        out = out.with_suffix(".stl")

    options: dict[str, Any] = {
        "ExportUnits": _STL_UNITS_MAP[units_key],
        "Resolution": _STL_RESOLUTION_MAP[res_key],
        "OutputFileType": (
            int(STLOutputFileTypeEnum.kSTLOutputBinary)
            if binary
            else int(STLOutputFileTypeEnum.kSTLOutputASCII)
        ),
        "ExportFileStructure": 0 if struct_key == "one_file" else 1,
        "AllowMoveMeshNode": False,
    }

    result = export_via_translator(
        app,
        doc,
        out,
        STL_TRANSLATOR_CLSID,
        options,
        format_name="STL",
        overwrite=overwrite,
        workspace_root=workspace_root,
    )
    result["stl_units"] = units_key
    result["stl_resolution"] = res_key
    result["stl_binary"] = bool(binary)
    if result.get("ok"):
        result["stl_path"] = result["output_path"]
    return result


def export_iges(
    app: Any,
    doc: Any,
    output_path: str | Path,
    *,
    solid_face_type: int = 1,
    surface_type: int = 143,
    overwrite: bool = True,
    workspace_root: str | Path | None = None,
) -> dict[str, Any]:
    """Export an Inventor document to IGES (``.igs``/``.iges``) via IGES Translator Add-in."""
    out = Path(output_path)
    if out.suffix.lower() not in {".igs", ".iges"}:
        out = out.with_suffix(".igs")

    options: dict[str, Any] = {
        "SolidFaceType": int(solid_face_type),
        "SurfaceType": int(surface_type),
    }
    result = export_via_translator(
        app,
        doc,
        out,
        IGES_TRANSLATOR_CLSID,
        options,
        format_name="IGES",
        overwrite=overwrite,
        workspace_root=workspace_root,
    )
    if result.get("ok"):
        result["iges_path"] = result["output_path"]
    return result


def export_sat(
    app: Any,
    doc: Any,
    output_path: str | Path,
    *,
    version: int = 7,
    overwrite: bool = True,
    workspace_root: str | Path | None = None,
) -> dict[str, Any]:
    """Export an Inventor document to ACIS SAT (``.sat``) via SAT Translator Add-in."""
    out = Path(output_path)
    if out.suffix.lower() != ".sat":
        out = out.with_suffix(".sat")

    options: dict[str, Any] = {"Version": int(version)}
    result = export_via_translator(
        app,
        doc,
        out,
        SAT_TRANSLATOR_CLSID,
        options,
        format_name="SAT",
        overwrite=overwrite,
        workspace_root=workspace_root,
    )
    if result.get("ok"):
        result["sat_path"] = result["output_path"]
    return result


def export_obj(
    app: Any,
    doc: Any,
    output_path: str | Path,
    *,
    units: str = "mm",
    resolution: str = "fine",
    overwrite: bool = True,
    workspace_root: str | Path | None = None,
) -> dict[str, Any]:
    """Export an Inventor document to Wavefront OBJ (``.obj``) via OBJ Export Translator Add-in."""
    units_key = str(units or "mm").strip().lower()
    if units_key not in _STL_UNITS_MAP:
        raise ValueError(
            f"Unsupported OBJ export units '{units}'. Expected one of: {sorted(_STL_UNITS_MAP)}"
        )
    res_key = str(resolution or "fine").strip().lower()
    if res_key not in _STL_RESOLUTION_MAP:
        raise ValueError(
            f"Unsupported OBJ resolution '{resolution}'. Expected: fine/high, medium, coarse/low, custom, or brep."
        )

    out = Path(output_path)
    if out.suffix.lower() != ".obj":
        out = out.with_suffix(".obj")

    options: dict[str, Any] = {
        "ExportUnits": _STL_UNITS_MAP[units_key],
        "Resolution": _STL_RESOLUTION_MAP[res_key],
    }
    result = export_via_translator(
        app,
        doc,
        out,
        OBJ_TRANSLATOR_CLSID,
        options,
        format_name="OBJ",
        overwrite=overwrite,
        workspace_root=workspace_root,
    )
    if result.get("ok"):
        result["obj_path"] = result["output_path"]
    return result


def export_parasolid(
    app: Any,
    doc: Any,
    output_path: str | Path,
    *,
    binary: bool = False,
    overwrite: bool = True,
    workspace_root: str | Path | None = None,
) -> dict[str, Any]:
    """Export an Inventor document to Parasolid Text (``.x_t``) or Binary (``.x_b``)."""
    out = Path(output_path)
    if out.suffix.lower() == ".x_b":
        binary = True
    elif out.suffix.lower() != ".x_t":
        out = out.with_suffix(".x_b" if binary else ".x_t")

    clsid = PARASOLID_BINARY_TRANSLATOR_CLSID if binary else PARASOLID_TEXT_TRANSLATOR_CLSID
    fmt = "PARASOLID_BINARY" if binary else "PARASOLID_TEXT"
    return export_via_translator(
        app,
        doc,
        out,
        clsid,
        options_dict={},
        format_name=fmt,
        overwrite=overwrite,
        workspace_root=workspace_root,
    )


def export_pdf(
    app: Any,
    doc: Any,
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
    """Export an Inventor DrawingDocument (or supported document) to PDF via PDF Translator Add-in.

    Defaults preserve ISO/TCVN 2:1 line weights (``Remove_Line_Weights = 0``), 400 DPI vector
    resolution, and ``kPrintAllSheets`` (14082).
    """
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


def export_flat_pattern_dxf(
    app: Any,
    doc: Any,
    output_path: str | Path,
    *,
    acad_version: str = "2018",
    include_bend_lines: bool = True,
    include_sketches: bool = False,
    merge_profiles_into_polyline: bool = True,
    overwrite: bool = True,
    workspace_root: str | Path | None = None,
) -> dict[str, Any]:
    """Export a Sheet Metal PartDocument flat pattern to DXF via ``FlatPattern.DataIO``."""
    target = _require_document(app, doc)
    out = Path(output_path)
    if out.suffix.lower() != ".dxf":
        out = out.with_suffix(".dxf")
    resolved = _resolve_output_path(out, workspace_root=workspace_root)

    before_sig = _file_signature(resolved)
    if before_sig is not None and not overwrite:
        return {
            "ok": False,
            "success": False,
            "status": "blocked",
            "format": "FLAT_PATTERN_DXF",
            "output_path": str(resolved),
            "exists": True,
            "size_bytes": before_sig[0],
            "produced_this_run": False,
            "error": "Target file already exists and overwrite=False.",
        }

    comp_def = getattr(target, "ComponentDefinition", None)
    flat_pattern = getattr(comp_def, "FlatPattern", None) if comp_def is not None else None
    if flat_pattern is None and comp_def is not None and callable(getattr(comp_def, "Unfold", None)):
        with silent_operation(app):
            comp_def.Unfold()
        flat_pattern = getattr(comp_def, "FlatPattern", None)

    data_io = getattr(flat_pattern, "DataIO", None) if flat_pattern is not None else None
    if data_io is None:
        return {
            "ok": False,
            "success": False,
            "status": "failed",
            "format": "FLAT_PATTERN_DXF",
            "output_path": str(resolved),
            "exists": before_sig is not None,
            "size_bytes": before_sig[0] if before_sig else 0,
            "sha256": None,
            "produced_this_run": False,
            "error": (
                "Active document does not expose SheetMetalComponentDefinition.FlatPattern.DataIO. "
                "Ensure the part is a Sheet Metal document with a valid Flat Pattern."
            ),
        }

    invisible_layers = []
    if not include_bend_lines:
        invisible_layers.extend(["IV_BEND", "IV_BEND_DOWN"])
    if not include_sketches:
        invisible_layers.append("IV_UNCONSUMED_SKETCHES")

    format_parts = [
        f"FLAT PATTERN DXF?AcadVersion={acad_version}",
        f"MergeProfilesIntoPolyline={'True' if merge_profiles_into_polyline else 'False'}",
    ]
    if invisible_layers:
        format_parts.append("InvisibleLayers=" + ";".join(invisible_layers))
    spec_str = "&".join(format_parts)

    resolved.parent.mkdir(parents=True, exist_ok=True)
    with silent_operation(app):
        data_io.WriteDataToFile(spec_str, str(resolved))

    evidence = _verify_written_file(
        resolved,
        before_sig,
        allow_unchanged_mtime=(before_sig is None),
    )
    ok = evidence["exists"] and evidence["size_bytes"] > 0 and evidence["produced_this_run"]
    return {
        "ok": ok,
        "success": ok,
        "status": "ok" if ok else "failed",
        "format": "FLAT_PATTERN_DXF",
        "extension": ".dxf",
        "output_path": str(resolved),
        "data_io_format": spec_str,
        **evidence,
        **(
            {}
            if ok
            else {"error": f"FlatPattern.DataIO did not produce a non-empty DXF at '{resolved}'."}
        ),
    }


def export_dxf(
    app: Any,
    doc: Any,
    output_path: str | Path,
    *,
    flat_pattern: bool | None = None,
    include_bend_lines: bool = True,
    overwrite: bool = True,
    workspace_root: str | Path | None = None,
) -> dict[str, Any]:
    """Export a DrawingDocument via DXF Translator Add-in or a Sheet Metal Part via FlatPattern DXF."""
    target = _require_document(app, doc)
    doc_type = int(getattr(target, "DocumentType", int(DocumentTypeEnum.kUnknownDocumentObject)))
    use_flat = bool(flat_pattern) if flat_pattern is not None else (
        doc_type == int(DocumentTypeEnum.kPartDocumentObject)
    )
    if use_flat:
        return export_flat_pattern_dxf(
            app,
            target,
            output_path,
            include_bend_lines=include_bend_lines,
            overwrite=overwrite,
            workspace_root=workspace_root,
        )
    out = Path(output_path)
    if out.suffix.lower() != ".dxf":
        out = out.with_suffix(".dxf")
    return export_via_translator(
        app,
        target,
        out,
        DXF_TRANSLATOR_CLSID,
        options_dict={},
        format_name="DXF",
        overwrite=overwrite,
        workspace_root=workspace_root,
    )


def export_dwg(
    app: Any,
    doc: Any,
    output_path: str | Path,
    *,
    overwrite: bool = True,
    workspace_root: str | Path | None = None,
) -> dict[str, Any]:
    """Export an Inventor DrawingDocument to AutoCAD DWG via DWG Translator Add-in."""
    out = Path(output_path)
    if out.suffix.lower() != ".dwg":
        out = out.with_suffix(".dwg")
    return export_via_translator(
        app,
        doc,
        out,
        DWG_TRANSLATOR_CLSID,
        options_dict={},
        format_name="DWG",
        overwrite=overwrite,
        workspace_root=workspace_root,
    )


def export_jt(
    app: Any,
    doc: Any,
    output_path: str | Path,
    *,
    overwrite: bool = True,
    workspace_root: str | Path | None = None,
) -> dict[str, Any]:
    """Export an Inventor document to JT (``.jt``) via JT Translator Add-in."""
    out = Path(output_path)
    if out.suffix.lower() != ".jt":
        out = out.with_suffix(".jt")
    return export_via_translator(
        app,
        doc,
        out,
        JT_TRANSLATOR_CLSID,
        options_dict={},
        format_name="JT",
        overwrite=overwrite,
        workspace_root=workspace_root,
    )


# ---------------------------------------------------------------------------
# 4. Unified Single/Multi-Format Export Dispatcher & Batch Export
# ---------------------------------------------------------------------------


def _export_single_extension(
    app: Any,
    doc: Any,
    output_path: Path,
    extension: str,
    *,
    step_protocol: str | int = "AP214",
    step_author: str = "",
    step_organization: str = "",
    step_description: str = "",
    stl_units: str = "mm",
    stl_resolution: str = "fine",
    stl_binary: bool = True,
    pdf_all_black: bool = False,
    pdf_vector_resolution: int = 400,
    overwrite: bool = True,
    workspace_root: str | Path | None = None,
) -> dict[str, Any]:
    """Route a single normalized extension to its verified Inventor exporter."""
    if extension in {".ipt", ".iam", ".idw"}:
        return save_document_as(
            app,
            output_path,
            doc=doc,
            save_copy_as=False,
            overwrite=overwrite,
            workspace_root=workspace_root,
        )
    if extension in {".step", ".stp"}:
        return export_step(
            app,
            doc,
            output_path,
            protocol=step_protocol,
            author=step_author,
            organization=step_organization,
            description=step_description,
            overwrite=overwrite,
            workspace_root=workspace_root,
        )
    if extension == ".stl":
        return export_stl(
            app,
            doc,
            output_path,
            units=stl_units,
            resolution=stl_resolution,
            binary=stl_binary,
            overwrite=overwrite,
            workspace_root=workspace_root,
        )
    if extension in {".igs", ".iges"}:
        return export_iges(
            app,
            doc,
            output_path,
            overwrite=overwrite,
            workspace_root=workspace_root,
        )
    if extension == ".sat":
        return export_sat(
            app,
            doc,
            output_path,
            overwrite=overwrite,
            workspace_root=workspace_root,
        )
    if extension == ".obj":
        return export_obj(
            app,
            doc,
            output_path,
            units=stl_units,
            resolution=stl_resolution,
            overwrite=overwrite,
            workspace_root=workspace_root,
        )
    if extension in {".x_t", ".x_b"}:
        return export_parasolid(
            app,
            doc,
            output_path,
            binary=(extension == ".x_b"),
            overwrite=overwrite,
            workspace_root=workspace_root,
        )
    if extension == ".pdf":
        return export_pdf(
            app,
            doc,
            output_path,
            all_color_as_black=pdf_all_black,
            vector_resolution=pdf_vector_resolution,
            overwrite=overwrite,
            workspace_root=workspace_root,
        )
    if extension == ".dxf":
        return export_dxf(
            app,
            doc,
            output_path,
            overwrite=overwrite,
            workspace_root=workspace_root,
        )
    if extension == ".dwg":
        return export_dwg(
            app,
            doc,
            output_path,
            overwrite=overwrite,
            workspace_root=workspace_root,
        )
    if extension == ".jt":
        return export_jt(
            app,
            doc,
            output_path,
            overwrite=overwrite,
            workspace_root=workspace_root,
        )
    raise ValueError(f"No Inventor exporter configured for format '{extension}'.")


def export_model(
    app: Any,
    doc: Any = None,
    output_path: str | Path | None = None,
    *,
    formats: Sequence[str] | None = None,
    output_dir: str | Path | None = None,
    basename: str | None = None,
    step_protocol: str | int = "AP214",
    step_author: str = "",
    step_organization: str = "",
    step_description: str = "",
    stl_units: str = "mm",
    stl_resolution: str = "fine",
    stl_binary: bool = True,
    pdf_all_black: bool = False,
    pdf_vector_resolution: int = 400,
    overwrite: bool = True,
    workspace_root: str | Path | None = None,
) -> dict[str, Any]:
    """Unified single-file or multi-format export dispatcher strictly inside ``CAD-Workspace\\Inventor``.

    Usage modes:
    - Single file: ``export_model(app, doc, "exports/bracket.step")``
    - Multi-format manifest: ``export_model(app, doc, output_dir="exports", basename="bracket", formats=[".ipt", ".step", ".stl"])``
    """
    target = _require_document(app, doc)

    # Single-file mode
    if output_path is not None and not formats:
        resolved = _resolve_output_path(output_path, workspace_root=workspace_root)
        ext = _normalize_format(resolved.suffix)
        single = _export_single_extension(
            app,
            target,
            resolved,
            ext,
            step_protocol=step_protocol,
            step_author=step_author,
            step_organization=step_organization,
            step_description=step_description,
            stl_units=stl_units,
            stl_resolution=stl_resolution,
            stl_binary=stl_binary,
            pdf_all_black=pdf_all_black,
            pdf_vector_resolution=pdf_vector_resolution,
            overwrite=overwrite,
            workspace_root=workspace_root,
        )
        manifest_entry = {
            "format": ext,
            "path": single["output_path"],
            "ok": bool(single.get("ok")),
            "size_bytes": single.get("size_bytes", 0),
            "sha256": single.get("sha256"),
            "produced_this_run": bool(single.get("produced_this_run")),
        }
        single["outputs"] = [manifest_entry]
        return single

    # Multi-format mode
    if not formats:
        raise ValueError("Provide either output_path (single export) or formats (multi-format export).")
    extensions = list(dict.fromkeys(_normalize_format(item) for item in formats))

    if output_dir is not None:
        resolved_dir = _resolve_output_path(output_dir, workspace_root=workspace_root)
    elif output_path is not None:
        resolved_base = _resolve_output_path(output_path, workspace_root=workspace_root)
        resolved_dir = resolved_base.parent
        basename = basename or resolved_base.stem
    else:
        raise ValueError("Multi-format export requires output_dir (or output_path).")

    if not basename:
        display = str(getattr(target, "DisplayName", "") or "model").strip()
        basename = Path(display).stem or "model"

    resolved_dir.mkdir(parents=True, exist_ok=True)
    outputs: list[dict[str, Any]] = []
    for ext in extensions:
        item_path = resolved_dir / f"{basename}{ext}"
        try:
            res = _export_single_extension(
                app,
                target,
                item_path,
                ext,
                step_protocol=step_protocol,
                step_author=step_author,
                step_organization=step_organization,
                step_description=step_description,
                stl_units=stl_units,
                stl_resolution=stl_resolution,
                stl_binary=stl_binary,
                pdf_all_black=pdf_all_black,
                pdf_vector_resolution=pdf_vector_resolution,
                overwrite=overwrite,
                workspace_root=workspace_root,
            )
            outputs.append(
                {
                    "format": ext,
                    "path": res["output_path"],
                    "ok": bool(res.get("ok")),
                    "success": bool(res.get("success")),
                    "status": res.get("status"),
                    "size_bytes": res.get("size_bytes", 0),
                    "sha256": res.get("sha256"),
                    "produced_this_run": bool(res.get("produced_this_run")),
                    **({"error": res["error"]} if res.get("error") else {}),
                    **({"capability_gap": res["capability_gap"]} if res.get("capability_gap") else {}),
                }
            )
        except Exception as exc:
            outputs.append(
                {
                    "format": ext,
                    "path": str(item_path),
                    "ok": False,
                    "success": False,
                    "status": "failed",
                    "size_bytes": 0,
                    "sha256": None,
                    "produced_this_run": False,
                    "error": str(exc),
                }
            )

    succeeded = sum(1 for item in outputs if item["ok"])
    all_ok = bool(outputs) and succeeded == len(outputs)
    return {
        "ok": all_ok,
        "success": all_ok,
        "status": "ok" if all_ok else ("partial" if succeeded > 0 else "failed"),
        "output_dir": str(resolved_dir),
        "basename": basename,
        "formats": extensions,
        "outputs": outputs,
        "summary": {
            "requested": len(outputs),
            "succeeded": succeeded,
            "failed": len(outputs) - succeeded,
        },
    }


def _find_open_document_by_path(app: Any, source_path: Path) -> Any | None:
    """Return an already-open Inventor document matching ``source_path`` (case-insensitive)."""
    docs = getattr(app, "Documents", None)
    if docs is None:
        return None
    target_norm = os.path.normcase(str(source_path.resolve()))
    try:
        for _idx, candidate in iter_com_collection(docs):
            full = str(getattr(candidate, "FullFileName", "") or "").strip()
            if full and os.path.normcase(str(Path(full).resolve())) == target_norm:
                return candidate
    except Exception:
        return None
    return None


def _activate_source_document(app: Any, doc: Any, source_path: Path) -> None:
    """Activate ``doc`` and confirm active document identity before exporting."""
    activate_fn = getattr(doc, "Activate", None)
    if callable(activate_fn):
        activate_fn()
    active = getattr(app, "ActiveDocument", None)
    if active is not None and active is not doc:
        active_path = str(getattr(active, "FullFileName", "") or "").strip()
        if active_path and os.path.normcase(str(Path(active_path).resolve())) != os.path.normcase(str(source_path.resolve())):
            raise RuntimeError(
                f"Active document mismatch before export: active='{active_path}', expected='{source_path}'."
            )


def batch_export_formats(
    app: Any,
    file_paths: Sequence[str | Path],
    output_dir: str | Path,
    formats: Sequence[str] = (".step",),
    *,
    overwrite: bool = False,
    close_documents: bool = True,
    step_protocol: str | int = "AP214",
    stl_units: str = "mm",
    stl_resolution: str = "fine",
    stl_binary: bool = True,
    workspace_root: str | Path | None = None,
) -> dict[str, Any]:
    """Batch-export multiple Inventor files into multiple formats strictly inside CAD workspace.

    1-to-1 port of ``sw_export.batch_export_formats``:
    - Enforces ``ensure_inside_cad_workspace()`` on ``output_dir`` and every target file.
    - Tracks ``was_open`` so documents already open in the user's Inventor session are never closed.
    - Blocks stem collisions across distinct source files and respects ``overwrite=False`` default.
    - Records ``size_bytes``, ``sha256``, and ``produced_this_run`` evidence per output.
    """
    source_paths = [
        Path(os.path.expandvars(str(path))).expanduser().resolve()
        for path in file_paths
    ]
    if not source_paths:
        raise ValueError("file_paths must not be empty.")

    extensions = list(dict.fromkeys(_normalize_format(item) for item in formats))
    if not extensions:
        raise ValueError("formats must not be empty.")
    invalid_batch = [ext for ext in extensions if ext not in SUPPORTED_BATCH_FORMATS]
    if invalid_batch:
        raise ValueError(
            f"Unsupported batch export format(s): {invalid_batch}. Allowed: {sorted(SUPPORTED_BATCH_FORMATS)}"
        )

    output_root = _resolve_output_path(output_dir, workspace_root=workspace_root)
    output_root.mkdir(parents=True, exist_ok=True)

    claimed_outputs: set[str] = set()
    documents_report: list[dict[str, Any]] = []

    for source in source_paths:
        doc_result: dict[str, Any] = {
            "source": str(source),
            "success": False,
            "was_open": False,
            "outputs": [],
        }
        if not source.is_file():
            doc_result["error"] = f"Source file not found: {source}"
            documents_report.append(doc_result)
            continue

        existing = _find_open_document_by_path(app, source)
        was_open = existing is not None
        doc_result["was_open"] = was_open

        if existing is not None:
            doc = existing
        else:
            try:
                with silent_operation(app):
                    doc = app.Documents.Open(str(source), True)
            except Exception as exc:
                doc_result["error"] = f"Autodesk Inventor could not open source file: {exc}"
                documents_report.append(doc_result)
                continue

        if doc is None:
            doc_result["error"] = "Autodesk Inventor returned None when opening source file."
            documents_report.append(doc_result)
            continue

        try:
            for ext in extensions:
                target_path = _resolve_output_path(
                    output_root / f"{source.stem}{ext}",
                    workspace_root=workspace_root,
                )
                output_key = str(target_path).casefold()
                out_entry: dict[str, Any] = {
                    "format": ext,
                    "path": str(target_path),
                    "success": False,
                    "ok": False,
                }
                if output_key in claimed_outputs:
                    out_entry["error"] = (
                        "Output name collision from different source files; overwrite blocked."
                    )
                    doc_result["outputs"].append(out_entry)
                    continue
                claimed_outputs.add(output_key)

                before = _file_signature(target_path)
                if before is not None and not overwrite:
                    out_entry["error"] = (
                        "Target file already exists; overwrite not explicitly allowed."
                    )
                    out_entry["exists"] = True
                    out_entry["size_bytes"] = before[0]
                    out_entry["produced_this_run"] = False
                    doc_result["outputs"].append(out_entry)
                    continue

                try:
                    _activate_source_document(app, doc, source)
                    res = _export_single_extension(
                        app,
                        doc,
                        target_path,
                        ext,
                        step_protocol=step_protocol,
                        stl_units=stl_units,
                        stl_resolution=stl_resolution,
                        stl_binary=stl_binary,
                        overwrite=overwrite,
                        workspace_root=workspace_root,
                    )
                    out_entry.update(
                        {
                            "success": bool(res.get("success")),
                            "ok": bool(res.get("ok")),
                            "exists": bool(res.get("exists")),
                            "size_bytes": int(res.get("size_bytes") or 0),
                            "sha256": res.get("sha256"),
                            "produced_this_run": bool(res.get("produced_this_run")),
                        }
                    )
                    if res.get("error"):
                        out_entry["error"] = res["error"]
                    if res.get("capability_gap"):
                        out_entry["capability_gap"] = res["capability_gap"]
                except Exception as exc:
                    out_entry["error"] = str(exc)
                doc_result["outputs"].append(out_entry)
        finally:
            if close_documents and not was_open:
                try:
                    with silent_operation(app):
                        doc.Close(True)
                except Exception:
                    pass

        doc_result["success"] = bool(doc_result["outputs"]) and all(
            item["success"] for item in doc_result["outputs"]
        )
        documents_report.append(doc_result)

    output_count = sum(len(item["outputs"]) for item in documents_report)
    success_count = sum(
        1 for item in documents_report for output in item["outputs"] if output["success"]
    )
    overall_ok = bool(documents_report) and all(item["success"] for item in documents_report)
    return {
        "ok": overall_ok,
        "success": overall_ok,
        "status": "ok" if overall_ok else ("partial" if success_count > 0 else "failed"),
        "output_dir": str(output_root),
        "formats": extensions,
        "documents": documents_report,
        "summary": {
            "documents": len(documents_report),
            "outputs": output_count,
            "succeeded": success_count,
            "failed": output_count - success_count,
        },
    }


def batch_export(
    app: Any,
    file_paths: Sequence[str | Path],
    output_dir: str | Path,
    format_ext: str = ".step",
    *,
    overwrite: bool = False,
    close_documents: bool = True,
    workspace_root: str | Path | None = None,
) -> list[dict[str, Any]]:
    """Single-format convenience wrapper over ``batch_export_formats`` (parity with ``sw_export.batch_export``)."""
    report = batch_export_formats(
        app,
        file_paths,
        output_dir,
        formats=(format_ext,),
        overwrite=overwrite,
        close_documents=close_documents,
        workspace_root=workspace_root,
    )
    results: list[dict[str, Any]] = []
    for doc_entry in report["documents"]:
        out = (doc_entry.get("outputs") or [{}])[0]
        results.append(
            {
                "file": doc_entry["source"],
                "success": doc_entry["success"],
                "output": out.get("path"),
                "sha256": out.get("sha256"),
                "size_bytes": out.get("size_bytes", 0),
                "error": doc_entry.get("error") or out.get("error"),
            }
        )
    return results


# Compatibility aliases matching sw_export.py naming
export_to_step = export_step
export_to_stl = export_stl
export_to_iges = export_iges
export_to_sat = export_sat
export_to_obj = export_obj
export_to_parasolid = export_parasolid
export_to_pdf = export_pdf
export_to_dxf = export_dxf
export_to_dwg = export_dwg

__all__ = [
    "NATIVE_EXTENSIONS",
    "SUPPORTED_BATCH_FORMATS",
    "SUPPORTED_EXPORT_FORMATS",
    "batch_export",
    "batch_export_formats",
    "export_dwg",
    "export_dxf",
    "export_flat_pattern_dxf",
    "export_iges",
    "export_jt",
    "export_model",
    "export_obj",
    "export_parasolid",
    "export_pdf",
    "export_sat",
    "export_step",
    "export_stl",
    "export_to_dwg",
    "export_to_dxf",
    "export_to_iges",
    "export_to_obj",
    "export_to_parasolid",
    "export_to_pdf",
    "export_to_sat",
    "export_to_step",
    "export_to_stl",
    "export_via_translator",
    "find_translator_addin",
    "save_document",
    "save_document_as",
]
