"""Context-managed Autodesk Inventor COM session facade and origin-plane helpers.

1-to-1 architectural port of ``sw_session.py`` adapted to Autodesk Inventor
(2021-2027, Major 25-31):
- Attach-first connection via ``connect_inventor()``; never kills a user's
  running Inventor instance on exit.
- Visible session by default (``keep_open=True``, ``zoom_to_fit=True``).
- Enforces 1-based COM collection indexing via ``iter_com_collection`` /
  ``get_com_item`` and strict workspace isolation inside
  ``CAD-Workspace\\Inventor``.
- Wraps dialog-prone operations in ``silent_operation(app)`` and mutating
  operations in ``inventor_transaction(app, doc, name)``.
- Provides deterministic resolvers for standard Origin ``WorkPlanes``
  (``Item(1)=YZ``, ``Item(2)=XZ``, ``Item(3)=XY``) and ``WorkAxes``
  (``Item(1)=X``, ``Item(2)=Y``, ``Item(3)=Z``).
"""

from __future__ import annotations

import os
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

try:
    from inv_connect import (
        connect_inventor,
        ensure_inside_cad_workspace,
        get_active_project_info,
        get_cad_workspace_root,
        get_com_item,
        inventor_transaction,
        iter_com_collection,
        resolve_metric_templates,
        silent_operation,
    )
    from inv_enums import (
        DocumentTypeEnum,
        ViewOrientationTypeEnum,
        document_type_name,
        major_to_year,
    )
    from core.recovery import classify_error, decide, recovery_hint
except ImportError:
    from .inv_connect import (  # type: ignore[no-redef]
        connect_inventor,
        ensure_inside_cad_workspace,
        get_active_project_info,
        get_cad_workspace_root,
        get_com_item,
        inventor_transaction,
        iter_com_collection,
        resolve_metric_templates,
        silent_operation,
    )
    from .inv_enums import (  # type: ignore[no-redef]
        DocumentTypeEnum,
        ViewOrientationTypeEnum,
        document_type_name,
        major_to_year,
    )
    from .core.recovery import classify_error, decide, recovery_hint  # type: ignore[no-redef]


# Canonical 1-based Inventor Origin WorkPlane mapping:
#   WorkPlanes.Item(1) -> YZ Plane (normal +X)
#   WorkPlanes.Item(2) -> XZ Plane (normal +Y)
#   WorkPlanes.Item(3) -> XY Plane (normal +Z)
ORIGIN_WORK_PLANE_INDEX: dict[str, int] = {
    "yz": 1,
    "yz plane": 1,
    "right": 1,
    "right plane": 1,
    "xz": 2,
    "xz plane": 2,
    "top": 2,
    "top plane": 2,
    "xy": 3,
    "xy plane": 3,
    "front": 3,
    "front plane": 3,
}

# Canonical 1-based Inventor Origin WorkAxis mapping:
#   WorkAxes.Item(1) -> X Axis
#   WorkAxes.Item(2) -> Y Axis
#   WorkAxes.Item(3) -> Z Axis
ORIGIN_WORK_AXIS_INDEX: dict[str, int] = {
    "x": 1,
    "x axis": 1,
    "y": 2,
    "y axis": 2,
    "z": 3,
    "z axis": 3,
}

_DOC_TYPE_ALIAS: dict[str, tuple[int, str]] = {
    "part": (int(DocumentTypeEnum.kPartDocumentObject), "part"),
    ".ipt": (int(DocumentTypeEnum.kPartDocumentObject), "part"),
    "ipt": (int(DocumentTypeEnum.kPartDocumentObject), "part"),
    "sheet_metal": (int(DocumentTypeEnum.kPartDocumentObject), "sheet_metal"),
    "sheetmetal": (int(DocumentTypeEnum.kPartDocumentObject), "sheet_metal"),
    "assembly": (int(DocumentTypeEnum.kAssemblyDocumentObject), "assembly"),
    ".iam": (int(DocumentTypeEnum.kAssemblyDocumentObject), "assembly"),
    "iam": (int(DocumentTypeEnum.kAssemblyDocumentObject), "assembly"),
    "drawing": (int(DocumentTypeEnum.kDrawingDocumentObject), "drawing_idw"),
    "drawing_idw": (int(DocumentTypeEnum.kDrawingDocumentObject), "drawing_idw"),
    ".idw": (int(DocumentTypeEnum.kDrawingDocumentObject), "drawing_idw"),
    "idw": (int(DocumentTypeEnum.kDrawingDocumentObject), "drawing_idw"),
    "drawing_dwg": (int(DocumentTypeEnum.kDrawingDocumentObject), "drawing_dwg"),
    ".dwg": (int(DocumentTypeEnum.kDrawingDocumentObject), "drawing_dwg"),
    "dwg": (int(DocumentTypeEnum.kDrawingDocumentObject), "drawing_dwg"),
}


def fit_active_view(
    app: Any,
    view_orientation: int | ViewOrientationTypeEnum | None = None,
) -> bool:
    """Safely fit (and optionally orient) the active Inventor viewport camera.

    Returns True if Camera.Fit() was invoked successfully, False if no ActiveView
    or Camera is available.
    """
    active_view = getattr(app, "ActiveView", None)
    if active_view is None:
        return False
    camera = getattr(active_view, "Camera", None)
    if camera is None:
        return False

    try:
        if view_orientation is not None:
            camera.ViewOrientationType = int(view_orientation)
        camera.Fit()
        apply_fast = getattr(camera, "ApplyWithoutTransition", None)
        if callable(apply_fast):
            apply_fast()
        else:
            apply_fn = getattr(camera, "Apply", None)
            if callable(apply_fn):
                apply_fn()
        return True
    except Exception:
        return False


def get_active_part_document(
    app: Any,
    doc: Any = None,
) -> tuple[Any, Any]:
    """Return ``(part_doc, part_component_definition)`` for the target or active PartDocument.

    Raises:
        RuntimeError: If no document is open, the document is not a PartDocument
            (``DocumentTypeEnum.kPartDocumentObject``), or ``ComponentDefinition``
            is unavailable.
    """
    target = doc if doc is not None else getattr(app, "ActiveDocument", None)
    if target is None:
        raise RuntimeError(
            "No active Autodesk Inventor document is open. Open or create a .ipt part first."
        )

    doc_type = int(getattr(target, "DocumentType", int(DocumentTypeEnum.kUnknownDocumentObject)))
    if doc_type != int(DocumentTypeEnum.kPartDocumentObject):
        raise RuntimeError(
            f"Expected an Autodesk Inventor PartDocument (.ipt, DocumentType="
            f"{int(DocumentTypeEnum.kPartDocumentObject)}), but active document "
            f"'{getattr(target, 'DisplayName', '')}' is {document_type_name(doc_type)} ({doc_type})."
        )

    comp_def = getattr(target, "ComponentDefinition", None)
    if comp_def is None:
        raise RuntimeError(
            f"PartDocument '{getattr(target, 'DisplayName', '')}' has no accessible ComponentDefinition."
        )

    return target, comp_def


def resolve_work_plane(comp_def: Any, plane: str | int = "XY") -> Any:
    """Resolve an Origin or custom named WorkPlane from a ComponentDefinition.

    Standard Inventor 1-based Origin WorkPlane indices:
    - ``"YZ"`` / ``"YZ Plane"`` / ``"Right"`` -> ``WorkPlanes.Item(1)`` (normal +X)
    - ``"XZ"`` / ``"XZ Plane"`` / ``"Top"``   -> ``WorkPlanes.Item(2)`` (normal +Y)
    - ``"XY"`` / ``"XY Plane"`` / ``"Front"`` -> ``WorkPlanes.Item(3)`` (normal +Z)

    Integer indices are strictly 1-based. String names fall back to scanning
    ``comp_def.WorkPlanes`` (exact match, then case-insensitive match).
    """
    work_planes = getattr(comp_def, "WorkPlanes", None)
    if work_planes is None:
        raise RuntimeError("ComponentDefinition does not expose WorkPlanes.")

    if isinstance(plane, int) and not isinstance(plane, bool):
        return get_com_item(work_planes, plane)

    raw_name = str(plane or "").strip()
    if not raw_name:
        raise ValueError("plane identifier must be a non-empty string or 1-based integer index.")

    lowered = raw_name.lower()
    if lowered in ORIGIN_WORK_PLANE_INDEX:
        return get_com_item(work_planes, ORIGIN_WORK_PLANE_INDEX[lowered])

    exact_match = None
    ci_match = None
    available: list[str] = []
    for _idx, wp in iter_com_collection(work_planes):
        wp_name = str(getattr(wp, "Name", "") or "")
        available.append(wp_name)
        if wp_name == raw_name:
            exact_match = wp
            break
        if ci_match is None and wp_name.lower() == lowered:
            ci_match = wp

    if exact_match is not None:
        return exact_match
    if ci_match is not None:
        return ci_match

    raise ValueError(
        f"WorkPlane '{raw_name}' not found. Standard planes are 'YZ' (Item 1), 'XZ' (Item 2), "
        f"'XY' (Item 3); available WorkPlanes: {available}"
    )


def resolve_work_axis(comp_def: Any, axis: str | int = "Z") -> Any:
    """Resolve an Origin or custom named WorkAxis from a ComponentDefinition.

    Standard Inventor 1-based Origin WorkAxis indices:
    - ``"X"`` / ``"X Axis"`` -> ``WorkAxes.Item(1)``
    - ``"Y"`` / ``"Y Axis"`` -> ``WorkAxes.Item(2)``
    - ``"Z"`` / ``"Z Axis"`` -> ``WorkAxes.Item(3)``
    """
    work_axes = getattr(comp_def, "WorkAxes", None)
    if work_axes is None:
        raise RuntimeError("ComponentDefinition does not expose WorkAxes.")

    if isinstance(axis, int) and not isinstance(axis, bool):
        return get_com_item(work_axes, axis)

    raw_name = str(axis or "").strip()
    if not raw_name:
        raise ValueError("axis identifier must be a non-empty string or 1-based integer index.")

    lowered = raw_name.lower()
    if lowered in ORIGIN_WORK_AXIS_INDEX:
        return get_com_item(work_axes, ORIGIN_WORK_AXIS_INDEX[lowered])

    exact_match = None
    ci_match = None
    available: list[str] = []
    for _idx, wa in iter_com_collection(work_axes):
        wa_name = str(getattr(wa, "Name", "") or "")
        available.append(wa_name)
        if wa_name == raw_name:
            exact_match = wa
            break
        if ci_match is None and wa_name.lower() == lowered:
            ci_match = wa

    if exact_match is not None:
        return exact_match
    if ci_match is not None:
        return ci_match

    raise ValueError(
        f"WorkAxis '{raw_name}' not found. Standard axes are 'X' (Item 1), 'Y' (Item 2), "
        f"'Z' (Item 3); available WorkAxes: {available}"
    )


def classify_session_error(
    exc: BaseException,
    *,
    error_code: str | None = None,
    capability_id: str | None = None,
) -> dict[str, Any]:
    """Classify a session or COM exception via ``scripts/core/recovery.py``."""
    kind = classify_error(error_code=error_code, exception=exc, message=str(exc))
    decision = decide(
        error_code=error_code,
        exception=exc,
        message=str(exc),
        capability_id=capability_id,
    )
    hint = recovery_hint(kind, error_code=error_code, message=str(exc)) if kind is not None else ""
    return {
        "error": str(exc),
        "exception_type": type(exc).__name__,
        "error_kind": kind.value if kind is not None else "fatal",
        "decision": decision.decision if decision is not None else "fail",
        "recovery_hint": hint,
    }


def _extract_version_info(app: Any) -> dict[str, Any]:
    sw_ver = getattr(app, "SoftwareVersion", None)
    if sw_ver is None:
        return {"display_name": None, "major": None, "minor": None, "mapped_year": None}
    major_raw = getattr(sw_ver, "Major", None)
    major = int(major_raw) if major_raw is not None else None
    minor_raw = getattr(sw_ver, "Minor", None)
    minor = int(minor_raw) if minor_raw is not None else None
    return {
        "display_name": str(getattr(sw_ver, "DisplayName", "") or ""),
        "major": major,
        "minor": minor,
        "mapped_year": major_to_year(major) if major is not None else None,
    }


def _norm_path(path_value: Any) -> str:
    raw = str(path_value or "").strip()
    if not raw:
        return ""
    return os.path.normcase(os.path.abspath(os.path.expandvars(raw)))


class InventorSession:
    """Context-managed Autodesk Inventor automation session.

    Example:
        with InventorSession(keep_open=True) as inv:
            doc = inv.new_part()
            with inv.transaction("Create Base Plate", doc):
                ...
            inv.save(doc, "parts/bracket.ipt")
    """

    def __init__(
        self,
        *,
        app: Any = None,
        allow_launch: bool = False,
        visible: bool = True,
        ensure_visible: bool | None = None,
        keep_open: bool = True,
        zoom_to_fit: bool = True,
        max_documents: int = 8,
        workspace_root: str | Path | None = None,
        enforce_workspace: bool = True,
        com_client: Any = None,
    ) -> None:
        self.max_documents = int(max_documents)
        if self.max_documents < 1:
            raise ValueError("Document budget (max_documents) must be greater than zero.")

        self.visible = bool(visible)
        self.ensure_visible = self.visible if ensure_visible is None else bool(ensure_visible)
        self.keep_open = bool(keep_open)
        self.zoom_to_fit = bool(zoom_to_fit)
        self.enforce_workspace = bool(enforce_workspace)
        self.workspace_root = (
            Path(workspace_root).resolve()
            if workspace_root is not None
            else get_cad_workspace_root()
        )

        started_by_session = False
        if app is not None:
            self.app = app
        else:
            # Attach-first discipline: detect whether an existing instance was attached
            # versus freshly launched when allow_launch=True.
            try:
                self.app = connect_inventor(
                    allow_launch=False,
                    visible=self.visible,
                    com_client=com_client,
                )
            except RuntimeError:
                if not allow_launch:
                    raise
                self.app = connect_inventor(
                    allow_launch=True,
                    visible=self.visible,
                    com_client=com_client,
                )
                started_by_session = True

        if self.ensure_visible:
            try:
                self.app.Visible = self.visible
            except Exception:
                pass

        self.doc: Any = getattr(self.app, "ActiveDocument", None)
        self.connection_info: dict[str, Any] = {
            "attached": not started_by_session,
            "started_by_session": started_by_session,
            "version": _extract_version_info(self.app),
            "active_project": get_active_project_info(self.app),
            "workspace_root": str(self.workspace_root),
        }
        self._owned_documents: list[Any] = []

    def __enter__(self) -> InventorSession:
        """Enter the managed Inventor session."""
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        """On exit: keep session/documents visible if keep_open=True, else clean up owned docs."""
        if self.keep_open:
            if self.ensure_visible:
                try:
                    self.app.Visible = self.visible
                except Exception:
                    pass
            if self.zoom_to_fit:
                fit_active_view(self.app)
            return

        self.close_owned_documents(skip_save=True)
        self.quit_owned_instance()

    # ------------------------------------------------------------------
    # Guards & Transactions
    # ------------------------------------------------------------------

    @contextmanager
    def silent(self) -> Iterator[Any]:
        """Run a block with ``app.SilentOperation = True`` and guaranteed restore."""
        with silent_operation(self.app) as app:
            yield app

    @contextmanager
    def transaction(self, name: str, doc: Any = None) -> Iterator[Any]:
        """Wrap geometry/document mutations in an atomic Inventor Transaction."""
        target = doc if doc is not None else self.active_doc
        if target is None:
            raise RuntimeError(f"Cannot start transaction '{name}': no active document.")
        with inventor_transaction(self.app, target, name) as txn:
            yield txn

    # ------------------------------------------------------------------
    # Document & Topology Accessors
    # ------------------------------------------------------------------

    @property
    def active_doc(self) -> Any:
        """Return and synchronize the active Autodesk Inventor document."""
        self.doc = getattr(self.app, "ActiveDocument", None)
        return self.doc

    @property
    def owned_documents(self) -> list[Any]:
        """Return a shallow copy of documents created or newly opened by this session."""
        return list(self._owned_documents)

    def documents(self) -> list[Any]:
        """Return all currently open Inventor documents via strict 1-based indexing."""
        docs = getattr(self.app, "Documents", None)
        if docs is None:
            return []
        return [doc for _idx, doc in iter_com_collection(docs)]

    def _remember(self, doc: Any) -> Any:
        if doc is not None and not any(item is doc for item in self._owned_documents):
            self._owned_documents.append(doc)
        return doc

    def get_active_part(self, doc: Any = None) -> tuple[Any, Any]:
        """Return ``(part_doc, part_component_definition)`` for the active or given PartDocument."""
        return get_active_part_document(self.app, doc=doc if doc is not None else self.doc)

    def work_plane(self, plane: str | int = "XY", doc: Any = None) -> Any:
        """Resolve an Origin (``YZ``/``XZ``/``XY``) or named WorkPlane on the active part."""
        _part_doc, comp_def = self.get_active_part(doc=doc)
        return resolve_work_plane(comp_def, plane)

    def work_axis(self, axis: str | int = "Z", doc: Any = None) -> Any:
        """Resolve an Origin (``X``/``Y``/``Z``) or named WorkAxis on the active part."""
        _part_doc, comp_def = self.get_active_part(doc=doc)
        return resolve_work_axis(comp_def, axis)

    def fit_view(self, view_orientation: int | ViewOrientationTypeEnum | None = None) -> bool:
        """Fit the active viewport camera to extents."""
        return fit_active_view(self.app, view_orientation=view_orientation)

    # ------------------------------------------------------------------
    # Document Lifecycle (New / Open / Save / Close / Quit)
    # ------------------------------------------------------------------

    def _resolve_template(self, template_key: str, template_path: str | Path | None) -> str:
        if template_path is not None:
            resolved = Path(os.path.expandvars(str(template_path))).expanduser().resolve()
            if not resolved.is_file():
                raise FileNotFoundError(f"Requested template file does not exist: {resolved}")
            return str(resolved)

        resolved_map = resolve_metric_templates(self.app)
        templates = resolved_map.get("templates") or {}
        candidate = templates.get(template_key)
        if candidate is None and template_key == "drawing_idw":
            candidate = templates.get("drawing_dwg")
        elif candidate is None and template_key == "drawing_dwg":
            candidate = templates.get("drawing_idw")
        if candidate is None:
            raise FileNotFoundError(
                f"Metric template for '{template_key}' could not be resolved. "
                f"Missing: {resolved_map.get('missing')}. Verify FileOptions.TemplatesPath or INV_DRAWING_TEMPLATE."
            )
        return str(candidate)

    def new(
        self,
        doc_type: str = "part",
        template_path: str | Path | None = None,
        *,
        create_visible: bool = True,
    ) -> Any:
        """Create a new Inventor document from a Metric or explicit template."""
        existing = self.documents()
        if len(existing) >= self.max_documents:
            raise RuntimeError(
                f"Open document count ({len(existing)}) reached session budget ({self.max_documents})."
            )

        key = str(doc_type or "").strip().lower()
        if key not in _DOC_TYPE_ALIAS:
            raise ValueError(
                f"Unsupported document type '{doc_type}'. Expected one of: {sorted(_DOC_TYPE_ALIAS)}."
            )

        doc_type_enum, template_key = _DOC_TYPE_ALIAS[key]
        resolved_template = self._resolve_template(template_key, template_path)

        if int(doc_type_enum) == int(DocumentTypeEnum.kDrawingDocumentObject):
            # Avoid SilentOperation=True when opening drawing templates in Inventor 2021
            new_doc = self.app.Documents.Add(int(doc_type_enum), resolved_template, bool(create_visible))
        else:
            with self.silent():
                new_doc = self.app.Documents.Add(int(doc_type_enum), resolved_template, bool(create_visible))
        self.doc = new_doc
        return self._remember(new_doc)

    def new_part(self, template_path: str | Path | None = None) -> Any:
        """Create a new Metric PartDocument (.ipt)."""
        return self.new("part", template_path=template_path)

    def new_sheet_metal(self, template_path: str | Path | None = None) -> Any:
        """Create a new Metric Sheet Metal PartDocument (.ipt)."""
        return self.new("sheet_metal", template_path=template_path)

    def new_assembly(self, template_path: str | Path | None = None) -> Any:
        """Create a new Metric AssemblyDocument (.iam)."""
        return self.new("assembly", template_path=template_path)

    def new_drawing(
        self,
        template_path: str | Path | None = None,
        *,
        drawing_format: str = "idw",
    ) -> Any:
        """Create a new Metric DrawingDocument (.idw or .dwg)."""
        fmt = str(drawing_format or "idw").strip().lower().lstrip(".")
        target = "drawing_dwg" if fmt == "dwg" else "drawing_idw"
        return self.new(target, template_path=template_path)

    def open(
        self,
        file_path: str | Path,
        *,
        open_visible: bool = True,
        silent: bool = True,
    ) -> Any:
        """Open an existing Autodesk Inventor document, respecting session budget."""
        existing = self.documents()
        before_paths = {_norm_path(getattr(doc, "FullFileName", "")) for doc in existing}
        requested_path = Path(os.path.expandvars(str(file_path))).expanduser().resolve()
        requested_norm = _norm_path(requested_path)

        if requested_norm not in before_paths and len(existing) >= self.max_documents:
            raise RuntimeError(
                f"Open document count ({len(existing)}) reached session budget ({self.max_documents})."
            )

        if silent:
            with self.silent():
                opened = self.app.Documents.Open(str(requested_path), bool(open_visible))
        else:
            opened = self.app.Documents.Open(str(requested_path), bool(open_visible))

        self.doc = opened
        if requested_norm not in before_paths:
            self._remember(opened)
        return opened

    def save(
        self,
        doc: Any = None,
        file_path: str | Path | None = None,
        *,
        zoom_to_fit: bool | None = None,
        save_copy_as: bool = False,
    ) -> dict[str, Any]:
        """Save a document strictly inside CAD-Workspace\\Inventor (when enforce_workspace=True)."""
        target = doc if doc is not None else self.active_doc
        if target is None:
            raise RuntimeError("No active document available to save.")

        do_zoom = self.zoom_to_fit if zoom_to_fit is None else bool(zoom_to_fit)
        saved_path: Path | None = None

        if file_path is not None:
            raw_target = Path(os.path.expandvars(str(file_path))).expanduser()
            if self.enforce_workspace:
                saved_path = ensure_inside_cad_workspace(raw_target, workspace_root=self.workspace_root)
            else:
                saved_path = raw_target.resolve()
            saved_path.parent.mkdir(parents=True, exist_ok=True)
            with self.silent():
                target.SaveAs(str(saved_path), bool(save_copy_as))
        else:
            existing_name = str(getattr(target, "FullFileName", "") or "").strip()
            if not existing_name:
                raise ValueError(
                    "Document has never been saved; provide file_path inside CAD-Workspace\\Inventor."
                )
            if self.enforce_workspace:
                saved_path = ensure_inside_cad_workspace(existing_name, workspace_root=self.workspace_root)
            else:
                saved_path = Path(existing_name).resolve()
            with self.silent():
                target.Save()

        if do_zoom:
            fit_active_view(self.app)

        if self.ensure_visible:
            try:
                self.app.Visible = self.visible
            except Exception:
                pass

        return {
            "saved": True,
            "path": str(saved_path) if saved_path is not None else None,
            "display_name": str(getattr(target, "DisplayName", "") or ""),
            "save_copy_as": bool(save_copy_as),
        }

    def close(self, doc: Any = None, *, skip_save: bool = True) -> bool:
        """Close a specific document (or current session document) safely."""
        target = doc if doc is not None else self.doc
        if target is None:
            return False

        is_current = target is self.doc
        with self.silent():
            target.Close(bool(skip_save))

        self._owned_documents = [item for item in self._owned_documents if item is not target]
        if is_current:
            self.doc = getattr(self.app, "ActiveDocument", None)
        return True

    def close_owned_documents(self, *, skip_save: bool = True) -> int:
        """Close only documents created or opened by this session (in reverse order)."""
        closed = 0
        for doc in list(reversed(self._owned_documents)):
            try:
                if self.close(doc=doc, skip_save=skip_save):
                    closed += 1
            except Exception:
                # Document may have already been closed or invalidated by Inventor.
                pass
        self._owned_documents.clear()
        return closed

    def quit_owned_instance(self) -> bool:
        """Quit Inventor ONLY if this session launched it AND no documents remain open."""
        if not self.connection_info.get("started_by_session"):
            return False
        if self.documents():
            return False
        quit_fn = getattr(self.app, "Quit", None)
        if not callable(quit_fn):
            return False
        try:
            quit_fn()
            return True
        except Exception:
            return False

    def snapshot(self) -> dict[str, Any]:
        """Return a structured JSON-serializable snapshot of the current session state."""
        open_docs = self.documents()
        active = self.active_doc
        active_info: dict[str, Any] | None = None
        origin_planes: list[str] = []

        if active is not None:
            doc_type = int(getattr(active, "DocumentType", int(DocumentTypeEnum.kUnknownDocumentObject)))
            active_info = {
                "display_name": str(getattr(active, "DisplayName", "") or ""),
                "full_file_name": str(getattr(active, "FullFileName", "") or ""),
                "document_type": doc_type,
                "document_type_name": document_type_name(doc_type),
                "dirty": bool(getattr(active, "Dirty", False)),
            }
            if doc_type == int(DocumentTypeEnum.kPartDocumentObject):
                comp_def = getattr(active, "ComponentDefinition", None)
                work_planes = getattr(comp_def, "WorkPlanes", None) if comp_def is not None else None
                if work_planes is not None:
                    for idx in (1, 2, 3):
                        try:
                            wp = get_com_item(work_planes, idx)
                            origin_planes.append(str(getattr(wp, "Name", f"WorkPlane{idx}")))
                        except Exception:
                            break

        return {
            "ok": True,
            "connected": True,
            "attached": bool(self.connection_info.get("attached", True)),
            "started_by_session": bool(self.connection_info.get("started_by_session", False)),
            "visible": bool(getattr(self.app, "Visible", self.visible)),
            "keep_open": self.keep_open,
            "zoom_to_fit": self.zoom_to_fit,
            "version": dict(self.connection_info.get("version") or {}),
            "active_project": get_active_project_info(self.app),
            "cad_workspace_root": str(self.workspace_root),
            "open_document_count": len(open_docs),
            "owned_document_count": len(self._owned_documents),
            "active_document": active_info,
            "origin_work_planes": origin_planes,
        }


def session(
    *,
    app: Any = None,
    allow_launch: bool = False,
    visible: bool = True,
    ensure_visible: bool | None = None,
    keep_open: bool = True,
    zoom_to_fit: bool = True,
    max_documents: int = 8,
    workspace_root: str | Path | None = None,
    enforce_workspace: bool = True,
    com_client: Any = None,
) -> InventorSession:
    """Convenience factory returning an ``InventorSession`` instance."""
    return InventorSession(
        app=app,
        allow_launch=allow_launch,
        visible=visible,
        ensure_visible=ensure_visible,
        keep_open=keep_open,
        zoom_to_fit=zoom_to_fit,
        max_documents=max_documents,
        workspace_root=workspace_root,
        enforce_workspace=enforce_workspace,
        com_client=com_client,
    )


__all__ = [
    "InventorSession",
    "ORIGIN_WORK_AXIS_INDEX",
    "ORIGIN_WORK_PLANE_INDEX",
    "classify_session_error",
    "fit_active_view",
    "get_active_part_document",
    "resolve_work_axis",
    "resolve_work_plane",
    "session",
]
