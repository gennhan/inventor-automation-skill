"""FastMCP stdio server for Autodesk Inventor COM automation (Phase 0).

Discovery Modes (controlled via INV_MCP_DISCOVERY):
- "search" (default): Exposes ONLY `inv_search_tools`, `inv_describe_tool`, and `inv_call_tool`
  at the MCP top level while keeping all `inv_*` tools inside the ToolRegistry.
- "full": Exposes all registered Phase 0 `inv_*` tools directly at the MCP top level.
"""

from __future__ import annotations

import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

# Compatible with both mcp 2.x (MCPServer) and mcp 1.x (FastMCP)
try:
    from mcp.server.mcpserver import MCPServer as FastMCP
except ImportError:
    from mcp.server.fastmcp import FastMCP  # type: ignore[no-redef]

_MCP_DIR = Path(__file__).resolve().parent
_REPO_ROOT = _MCP_DIR.parent
_SCRIPTS_DIR = _REPO_ROOT / "scripts"

for _path in (str(_MCP_DIR), str(_SCRIPTS_DIR)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from discovery import ToolEntry, ToolRegistry  # noqa: E402
from inv_capability_probe import probe_inventor  # noqa: E402
from inv_connect import (  # noqa: E402
    connect_inventor,
    detect_running_inventor_processes,
    ensure_inside_cad_workspace,
    get_cad_workspace_root,
    iter_com_collection,
)
from inv_doctor import run_doctor  # noqa: E402
from inv_enums import (  # noqa: E402
    document_type_name,
    major_to_year,
    units_type_name,
)


# ---------------------------------------------------------------------------
# Phase 0 Tool Implementations
# ---------------------------------------------------------------------------


def inv_connect_status(allow_launch: bool = False) -> dict[str, Any]:
    """Check live Autodesk Inventor COM connection status and version metadata."""
    try:
        app = connect_inventor(allow_launch=allow_launch)
    except Exception as exc:
        return {
            "ok": False,
            "connected": False,
            "running_processes": detect_running_inventor_processes(),
            "error": str(exc),
        }

    sw_ver = app.SoftwareVersion
    major = int(sw_ver.Major)
    minor = int(getattr(sw_ver, "Minor", 0))
    display_name = str(getattr(sw_ver, "DisplayName", f"Autodesk Inventor (Major {major})"))

    docs = getattr(app, "Documents", None)
    doc_count = int(getattr(docs, "Count", 0)) if docs is not None else 0
    active_doc = getattr(app, "ActiveDocument", None)

    return {
        "ok": True,
        "connected": True,
        "version": {
            "display_name": display_name,
            "major": major,
            "minor": minor,
            "mapped_year": major_to_year(major),
        },
        "visible": bool(getattr(app, "Visible", True)),
        "open_document_count": doc_count,
        "active_document": getattr(active_doc, "DisplayName", None) if active_doc is not None else None,
    }


def inv_doctor(allow_launch: bool = False) -> dict[str, Any]:
    """Run full Phase 0 environment, COM, template, translator, and workspace diagnostics."""
    return run_doctor(allow_launch=allow_launch)


def inv_capability_probe(allow_launch: bool = False) -> dict[str, Any]:
    """Probe Inventor SoftwareVersion.Major, capability flags, active .ipj, templates, and translators."""
    return probe_inventor(allow_launch=allow_launch)


def inv_list_documents() -> dict[str, Any]:
    """List open Autodesk Inventor documents using strict 1-based COM indexing."""
    try:
        app = connect_inventor(allow_launch=False)
    except Exception as exc:
        return {"ok": False, "documents": [], "count": 0, "error": str(exc)}

    documents: list[dict[str, Any]] = []
    for idx, doc in iter_com_collection(app.Documents):
        doc_type = int(getattr(doc, "DocumentType", 12289))
        documents.append(
            {
                "index": idx,
                "display_name": str(getattr(doc, "DisplayName", "")),
                "full_file_name": str(getattr(doc, "FullFileName", "")),
                "document_type": doc_type,
                "document_type_name": document_type_name(doc_type),
                "dirty": bool(getattr(doc, "Dirty", False)),
            }
        )

    return {
        "ok": True,
        "count": len(documents),
        "documents": documents,
    }


def inv_get_active_document_info() -> dict[str, Any]:
    """Return structured metadata for the currently active Autodesk Inventor document."""
    try:
        app = connect_inventor(allow_launch=False)
    except Exception as exc:
        return {"ok": False, "has_active_document": False, "error": str(exc)}

    doc = getattr(app, "ActiveDocument", None)
    if doc is None:
        return {
            "ok": True,
            "has_active_document": False,
            "document": None,
        }

    doc_type = int(getattr(doc, "DocumentType", 12289))
    uom = getattr(doc, "UnitsOfMeasure", None)
    units_info: dict[str, Any] | None = None
    if uom is not None:
        length_units = getattr(uom, "LengthUnits", None)
        angle_units = getattr(uom, "AngleUnits", None)
        mass_units = getattr(uom, "MassUnits", None)
        units_info = {
            "length": units_type_name(int(length_units)) if length_units is not None else None,
            "angle": units_type_name(int(angle_units)) if angle_units is not None else None,
            "mass": units_type_name(int(mass_units)) if mass_units is not None else None,
        }

    active_view = getattr(app, "ActiveView", None)
    return {
        "ok": True,
        "has_active_document": True,
        "document": {
            "display_name": str(getattr(doc, "DisplayName", "")),
            "full_file_name": str(getattr(doc, "FullFileName", "")),
            "document_type": doc_type,
            "document_type_name": document_type_name(doc_type),
            "dirty": bool(getattr(doc, "Dirty", False)),
            "units": units_info,
            "has_active_view": active_view is not None,
        },
    }


def inv_capture_view_png(
    output_path: str = "",
    width: int = 1280,
    height: int = 720,
) -> dict[str, Any]:
    """Capture the active Inventor viewport to a PNG strictly inside CAD-Workspace\\Inventor."""
    width_int = int(width)
    height_int = int(height)
    if width_int <= 0 or height_int <= 0:
        return {
            "ok": False,
            "error": f"Capture dimensions must be positive integers; got width={width_int}, height={height_int}.",
        }

    if not output_path or not output_path.strip():
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        candidate: str | Path = Path("captures") / f"view_{stamp}.png"
    else:
        candidate = Path(output_path.strip())
        if candidate.suffix.lower() != ".png":
            return {
                "ok": False,
                "error": f"output_path must end with '.png'; got '{output_path}'.",
            }

    try:
        resolved = ensure_inside_cad_workspace(candidate)
    except ValueError as exc:
        return {
            "ok": False,
            "cad_workspace_root": str(get_cad_workspace_root()),
            "error": str(exc),
        }

    try:
        app = connect_inventor(allow_launch=False)
    except Exception as exc:
        return {"ok": False, "error": str(exc)}

    active_view = getattr(app, "ActiveView", None)
    if active_view is None:
        return {
            "ok": False,
            "error": "No ActiveView is open in Autodesk Inventor to capture.",
        }

    resolved.parent.mkdir(parents=True, exist_ok=True)
    active_view.SaveAsBitmap(str(resolved), width_int, height_int)

    return {
        "ok": True,
        "output_path": str(resolved),
        "width": width_int,
        "height": height_int,
    }


# ---------------------------------------------------------------------------
# Registry Construction
# ---------------------------------------------------------------------------


def build_registry() -> ToolRegistry:
    """Create and populate the Phase 0 `inv_*` ToolRegistry."""
    reg = ToolRegistry()

    reg.register(
        ToolEntry(
            name="inv_connect_status",
            category="diagnostics",
            summary="Check live Autodesk Inventor COM attachment, version, and open document count.",
            description=(
                "Attaches to the running Autodesk Inventor instance via GetActiveObject('Inventor.Application') "
                "and reports version metadata, visibility, active document name, and open document count."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "allow_launch": {
                        "type": "boolean",
                        "default": False,
                        "description": "Allow launching Inventor via Dispatch if no instance is running.",
                    }
                },
                "additionalProperties": False,
            },
            keywords=("connect", "status", "com", "version", "running", "attach"),
            min_major=25,
            handler=inv_connect_status,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_doctor",
            category="diagnostics",
            summary="Run full Phase 0 environment, COM, template, translator, and workspace diagnostics.",
            description=(
                "Verifies Python 3.13 runtime, required dependencies (pywin32, comtypes, mcp, pydantic), "
                "CAD-Workspace\\Inventor writability, running Inventor COM connectivity, Major >= 25, "
                "active .ipj project, Metric templates, and STEP/PDF Translator Add-ins."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "allow_launch": {
                        "type": "boolean",
                        "default": False,
                        "description": "Allow launching Inventor via Dispatch if no instance is running.",
                    }
                },
                "additionalProperties": False,
            },
            keywords=("doctor", "health", "diagnostics", "check", "templates", "translators", "workspace"),
            min_major=25,
            handler=inv_doctor,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_capability_probe",
            category="diagnostics",
            summary="Detect Inventor version (Major 25-31), capability flags, active .ipj, and templates.",
            description=(
                "Probes SoftwareVersion.Major (2021-2027), computes version-gated capability flags "
                "(model_states, mark_feature, sketch_based_breaks, slot_feature, etc.), recommends slot strategy, "
                "and inspects active Design Project, Metric templates, and STEP/PDF Translator Add-ins."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "allow_launch": {
                        "type": "boolean",
                        "default": False,
                        "description": "Allow launching Inventor via Dispatch if no instance is running.",
                    }
                },
                "additionalProperties": False,
            },
            keywords=("capability", "probe", "version", "major", "gating", "slot", "model_states", "ipj"),
            min_major=25,
            handler=inv_capability_probe,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_list_documents",
            category="documents",
            summary="List all open Autodesk Inventor documents using 1-based COM indexing.",
            description=(
                "Enumerates app.Documents using strict 1-based indexing (Item(1)..Item(Count)) and returns "
                "each document's index, display name, file path, DocumentTypeEnum integer, type label, and dirty flag."
            ),
            input_schema={
                "type": "object",
                "properties": {},
                "additionalProperties": False,
            },
            keywords=("documents", "list", "open", "part", "assembly", "drawing"),
            min_major=25,
            handler=inv_list_documents,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_get_active_document_info",
            category="documents",
            summary="Inspect the currently active Autodesk Inventor document metadata and units.",
            description=(
                "Reads app.ActiveDocument and reports display name, full file path, document type, dirty state, "
                "UnitsOfMeasure (length, angle, mass), and whether an ActiveView is available."
            ),
            input_schema={
                "type": "object",
                "properties": {},
                "additionalProperties": False,
            },
            keywords=("active", "document", "info", "metadata", "units", "mmgs"),
            min_major=25,
            handler=inv_get_active_document_info,
        )
    )

    reg.register(
        ToolEntry(
            name="inv_capture_view_png",
            category="viewport",
            summary="Capture the active Inventor viewport to PNG inside CAD-Workspace\\Inventor.",
            description=(
                "Calls ActiveView.SaveAsBitmap(output_path, width, height) to save a PNG screenshot. "
                "Strictly enforces that output_path resolves inside D:\\Antigravity\\CAD-CAM-CAE\\CAD-Workspace\\Inventor."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "output_path": {
                        "type": "string",
                        "default": "",
                        "description": (
                            "Target .png path (relative to CAD-Workspace\\Inventor or absolute path inside it). "
                            "Defaults to captures/view_<timestamp>.png."
                        ),
                    },
                    "width": {
                        "type": "integer",
                        "default": 1280,
                        "minimum": 1,
                        "description": "Output image width in pixels.",
                    },
                    "height": {
                        "type": "integer",
                        "default": 720,
                        "minimum": 1,
                        "description": "Output image height in pixels.",
                    },
                },
                "additionalProperties": False,
            },
            keywords=("capture", "screenshot", "png", "viewport", "bitmap", "view", "image"),
            min_major=25,
            handler=inv_capture_view_png,
        )
    )

    return reg


# ---------------------------------------------------------------------------
# FastMCP Server Factory
# ---------------------------------------------------------------------------

registry = build_registry()


def build_server(
    discovery_mode: str | None = None,
    tool_registry: ToolRegistry | None = None,
) -> tuple[FastMCP, list[str]]:
    """Construct the FastMCP server configured for 'search' (default) or 'full' mode."""
    mode = (discovery_mode or os.environ.get("INV_MCP_DISCOVERY", "search")).strip().lower()
    if mode not in {"search", "full"}:
        mode = "search"

    reg = tool_registry or registry
    server = FastMCP(
        name="inventor-mcp",
        instructions=(
            "Autodesk Inventor (2021-2027) COM automation MCP server. "
            "Use inv_search_tools, inv_describe_tool, and inv_call_tool in search discovery mode. "
            "External units are MMGS (mm, deg, g/kg); internal COM units are cm, rad, kg. "
            "Save all CAD artifacts strictly inside D:\\Antigravity\\CAD-CAM-CAE\\CAD-Workspace\\Inventor."
        ),
    )

    exposed: list[str] = []

    if mode == "search":

        @server.tool(name="inv_search_tools")
        def inv_search_tools(
            query: str = "",
            category: str = "",
            limit: int = 10,
        ) -> dict[str, Any]:
            """Search registered Autodesk Inventor `inv_*` tools by keyword or category."""
            return reg.search(query=query, category=category or None, limit=limit)

        @server.tool(name="inv_describe_tool")
        def inv_describe_tool(tool_name: str) -> dict[str, Any]:
            """Describe an Autodesk Inventor `inv_*` tool's full schema, requirements, and usage."""
            return reg.describe(tool_name)

        @server.tool(name="inv_call_tool")
        def inv_call_tool(
            tool_name: str,
            arguments: dict[str, Any] | None = None,
        ) -> dict[str, Any]:
            """Invoke any registered Autodesk Inventor `inv_*` tool by name with JSON arguments."""
            return reg.call(tool_name, arguments)

        exposed.extend(["inv_search_tools", "inv_describe_tool", "inv_call_tool"])
    else:
        for tool_name in reg.names():
            entry = reg.get(tool_name)
            if entry is not None:
                server.tool(name=entry.name, description=entry.description)(entry.handler)
                exposed.append(entry.name)

    return server, exposed


mcp, EXPOSED_TOOLS = build_server()


def main() -> None:
    """Run the Autodesk Inventor MCP server over stdio."""
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
