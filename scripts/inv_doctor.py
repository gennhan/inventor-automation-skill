"""Autodesk Inventor Phase 0 environment and COM diagnostic tool (CLI + importable).

Checks:
1. Python 3.11+ runtime
2. Required Python packages (pywin32, comtypes, mcp, pydantic)
3. CAD-Workspace\\Inventor directory existence and writability
4. Running Inventor COM attachment (GetActiveObject)
5. Inventor SoftwareVersion.Major >= 25
6. Active Design Project (.ipj)
7. Metric template resolution (Standard (mm).ipt, Standard (mm).iam, ISO.idw, etc.)
8. STEP and PDF Translator Add-ins readiness
"""

from __future__ import annotations

import argparse
import importlib
import importlib.metadata
import json
import os
import sys
import uuid
from pathlib import Path
from typing import Any

_SCRIPTS_DIR = Path(__file__).resolve().parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

from inv_capability_probe import (  # noqa: E402
    check_translator_addins,
    evaluate_capabilities,
    recommended_slot_strategy,
)
from inv_connect import (  # noqa: E402
    connect_inventor,
    detect_running_inventor_processes,
    get_active_project_info,
    get_cad_workspace_root,
    resolve_metric_templates,
)
from inv_enums import MIN_SUPPORTED_MAJOR, major_to_year  # noqa: E402


def _check_python_runtime() -> dict[str, Any]:
    major, minor, micro = sys.version_info[:3]
    ok = (major, minor) >= (3, 11)
    return {
        "ok": ok,
        "status": "pass" if ok else "fail",
        "version": f"{major}.{minor}.{micro}",
        "executable": sys.executable,
        "required": ">=3.11",
    }


def _package_version(dist_name: str) -> str | None:
    try:
        return importlib.metadata.version(dist_name)
    except importlib.metadata.PackageNotFoundError:
        return None


def _check_dependencies() -> dict[str, Any]:
    specs = [
        ("pywin32", "win32com.client", "pywin32"),
        ("comtypes", "comtypes", "comtypes"),
        ("mcp", "mcp", "mcp"),
        ("pydantic", "pydantic", "pydantic"),
    ]
    packages: dict[str, Any] = {}
    all_ok = True
    for label, module_name, dist_name in specs:
        try:
            importlib.import_module(module_name)
            packages[label] = {
                "ok": True,
                "version": _package_version(dist_name) or "installed",
            }
        except Exception as exc:
            all_ok = False
            packages[label] = {
                "ok": False,
                "version": None,
                "error": str(exc),
            }

    return {
        "ok": all_ok,
        "status": "pass" if all_ok else "fail",
        "packages": packages,
    }


def _check_cad_workspace(workspace_root: Path | None = None) -> dict[str, Any]:
    root = (workspace_root or get_cad_workspace_root()).resolve()
    try:
        root.mkdir(parents=True, exist_ok=True)
        probe_file = root / f".inv_doctor_write_probe_{uuid.uuid4().hex}.tmp"
        probe_file.write_text("ok", encoding="utf-8")
        probe_file.unlink()
        return {
            "ok": True,
            "status": "pass",
            "path": str(root),
            "writable": True,
        }
    except Exception as exc:
        return {
            "ok": False,
            "status": "fail",
            "path": str(root),
            "writable": False,
            "error": str(exc),
        }


def run_doctor(
    app: Any = None,
    cad_workspace_root: Path | None = None,
    allow_launch: bool = False,
) -> dict[str, Any]:
    """Run all Phase 0 Inventor automation health checks and return clean English JSON."""
    checks: dict[str, Any] = {}
    recommendations: list[str] = []

    checks["python_runtime"] = _check_python_runtime()
    if not checks["python_runtime"]["ok"]:
        recommendations.append(
            "Use a Python 3.11+ environment (e.g., conda env 'cad_py' or .\\.venv\\Scripts\\python.exe)."
        )

    checks["dependencies"] = _check_dependencies()
    if not checks["dependencies"]["ok"]:
        recommendations.append("Install missing packages (pywin32, comtypes, mcp, pydantic) into .venv.")

    checks["cad_workspace"] = _check_cad_workspace(cad_workspace_root)
    if not checks["cad_workspace"]["ok"]:
        recommendations.append(
            f"Ensure CAD workspace directory '{checks['cad_workspace']['path']}' exists and is writable."
        )

    attached_app = app
    if attached_app is None:
        try:
            attached_app = connect_inventor(allow_launch=allow_launch)
            checks["inventor_com"] = {
                "ok": True,
                "status": "pass",
                "connected": True,
                "mode": "attached_active_object",
            }
        except Exception as exc:
            running = detect_running_inventor_processes()
            checks["inventor_com"] = {
                "ok": False,
                "status": "fail",
                "connected": False,
                "running_processes": running,
                "error": str(exc),
            }
            if running:
                recommendations.append(
                    "Inventor.exe is running but unreachable over COM ROT. Verify that Autodesk Inventor and "
                    "Python/VS Code run at the exact same UAC privilege level (avoid running Inventor as "
                    "Administrator while VS Code is non-elevated) and close any modal startup dialogs."
                )
            else:
                recommendations.append(
                    "Launch Autodesk Inventor (2021-2027) and re-run inv_doctor, or pass --allow-launch."
                )
    else:
        checks["inventor_com"] = {
            "ok": True,
            "status": "pass",
            "connected": True,
            "mode": "injected_instance",
        }

    if attached_app is None:
        skipped = {
            "ok": False,
            "status": "skipped",
            "reason": "Inventor COM connection unavailable.",
        }
        checks["inventor_version"] = dict(skipped)
        checks["active_project"] = dict(skipped)
        checks["metric_templates"] = dict(skipped)
        checks["translator_addins"] = dict(skipped)
    else:
        sw_ver = attached_app.SoftwareVersion
        major = int(sw_ver.Major)
        minor = int(getattr(sw_ver, "Minor", 0))
        display_name = str(getattr(sw_ver, "DisplayName", f"Autodesk Inventor (Major {major})"))
        mapped_year = major_to_year(major)
        version_ok = major >= MIN_SUPPORTED_MAJOR
        checks["inventor_version"] = {
            "ok": version_ok,
            "status": "pass" if version_ok else "fail",
            "display_name": display_name,
            "major": major,
            "minor": minor,
            "mapped_year": mapped_year,
            "min_supported_major": MIN_SUPPORTED_MAJOR,
            "slot_strategy": recommended_slot_strategy(major),
            "capabilities": evaluate_capabilities(major),
        }
        if not version_ok:
            recommendations.append(
                f"Detected Inventor Major {major}; minimum supported baseline is Major {MIN_SUPPORTED_MAJOR} (2021)."
            )

        project_info = get_active_project_info(attached_app)
        project_ok = bool(project_info.get("available"))
        checks["active_project"] = {
            "ok": project_ok,
            "status": "pass" if project_ok else "fail",
            **project_info,
        }
        if not project_ok:
            recommendations.append("Activate a valid Autodesk Inventor Design Project (.ipj).")

        templates_info = resolve_metric_templates(attached_app)
        resolved_templates = templates_info.get("templates") or {}
        has_part = resolved_templates.get("part") is not None
        has_assembly = resolved_templates.get("assembly") is not None
        has_idw = resolved_templates.get("drawing_idw") is not None
        has_dwg = resolved_templates.get("drawing_dwg") is not None
        templates_ok = has_part and has_assembly and (has_idw or has_dwg)

        notes = list(templates_info.get("notes") or [])
        if templates_ok:
            if has_idw and not has_dwg and not any("drawing_dwg" in note for note in notes):
                notes.append(
                    "Informational: 'drawing_dwg' template was not found; 'drawing_idw' is available."
                )
            elif has_dwg and not has_idw and not any("drawing_idw" in note for note in notes):
                notes.append(
                    "Informational: 'drawing_idw' template was not found; 'drawing_dwg' is available."
                )

        checks["metric_templates"] = {
            "ok": templates_ok,
            "status": "pass" if templates_ok else "fail",
            **templates_info,
            "ready": templates_ok,
            "notes": notes,
        }
        if not templates_ok:
            recommendations.append(
                "Verify Inventor Metric templates (Standard (mm).ipt / Standard.ipt, "
                "Standard (mm).iam / Standard.iam, and at least one .idw or .dwg drawing template) "
                "under FileOptions.TemplatesPath, or set INV_DRAWING_TEMPLATE."
            )

        translators_info = check_translator_addins(attached_app)
        translators_ok = bool(translators_info.get("all_ready"))
        checks["translator_addins"] = {
            "ok": translators_ok,
            "status": "pass" if translators_ok else "fail",
            **translators_info,
        }
        if not translators_ok:
            recommendations.append("Verify STEP and PDF Translator Add-ins are installed in Autodesk Inventor.")

    overall_ok = all(bool(item.get("ok")) for item in checks.values())
    passed_count = sum(1 for item in checks.values() if item.get("ok"))
    total_count = len(checks)

    return {
        "ok": overall_ok,
        "summary": (
            f"All {total_count} Phase 0 diagnostic checks passed."
            if overall_ok
            else f"{passed_count}/{total_count} Phase 0 diagnostic checks passed; review failed checks."
        ),
        "checks": checks,
        "recommendations": recommendations,
        "environment": {
            "cwd": os.getcwd(),
            "cad_workspace_root": str((cad_workspace_root or get_cad_workspace_root()).resolve()),
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run Autodesk Inventor Phase 0 environment and COM diagnostics."
    )
    parser.add_argument(
        "--allow-launch",
        action="store_true",
        help="Allow launching Autodesk Inventor via Dispatch if no running instance is attached.",
    )
    args = parser.parse_args(argv)

    report = run_doctor(allow_launch=args.allow_launch)
    print(json.dumps(report, indent=2))
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
