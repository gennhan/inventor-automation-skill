"""Autodesk Inventor version & capability probe (CLI + importable module).

Detects SoftwareVersion.Major (25..31), evaluates feature capability flags,
inspects active .ipj project, Metric templates, and STEP/PDF Translator Add-ins.
Outputs 100% structured technical English JSON.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

# Ensure sibling script imports work regardless of current working directory
_SCRIPTS_DIR = Path(__file__).resolve().parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

from inv_connect import (  # noqa: E402
    connect_inventor,
    detect_running_inventor_processes,
    get_active_project_info,
    iter_com_collection,
    resolve_metric_templates,
)
from inv_enums import (  # noqa: E402
    CORE_TRANSLATOR_CLSIDS,
    MIN_SUPPORTED_MAJOR,
    TRANSLATOR_CLSIDS,
    major_to_year,
)


def evaluate_capabilities(major: int) -> dict[str, bool]:
    """Return deterministic capability flags gated by SoftwareVersion.Major."""
    major_int = int(major)
    return {
        "supported_baseline": major_int >= MIN_SUPPORTED_MAJOR,
        "core_sketch_part_assembly_drawing": major_int >= 25,
        "representations_manager": major_int >= 25,
        "step_pdf_png_export": major_int >= 25,
        "model_states": major_int >= 26,
        "mark_feature": major_int >= 27,
        "sketch_based_breaks": major_int >= 30,
        "detail_view_id_tag": major_int >= 30,
        "slot_feature": major_int >= 31,
        "replace_bom_view": major_int >= 31,
        "browser_folder": major_int >= 31,
    }


def recommended_slot_strategy(major: int) -> str:
    """Return the safe slot modeling strategy for the detected Inventor version."""
    return "slot_feature" if int(major) >= 31 else "PlanarSketch + ExtrudeCut"


def _find_addin_by_clsid(addins: Any, clsid: str) -> Any:
    """Lookup an ApplicationAddIn by CLSID via ItemById or 1-based iteration fallback."""
    try:
        item = addins.ItemById(clsid)
        if item is not None:
            return item
    except Exception:
        pass

    target = clsid.strip().lower()
    try:
        for _, addin in iter_com_collection(addins):
            class_id = str(getattr(addin, "ClassIdString", "")).strip().lower()
            if class_id == target:
                return addin
    except Exception:
        return None
    return None


def check_translator_addins(app: Any) -> dict[str, Any]:
    """Verify STEP and PDF Translator Add-ins presence and activation state."""
    results: dict[str, Any] = {}
    addins = getattr(app, "ApplicationAddIns", None)

    for label, clsid in TRANSLATOR_CLSIDS.items():
        if addins is None:
            results[label] = {
                "clsid": clsid,
                "found": False,
                "display_name": None,
                "activated": False,
                "ready": False,
                "error": "ApplicationAddIns collection unavailable.",
            }
            continue

        addin = _find_addin_by_clsid(addins, clsid)
        if addin is None:
            results[label] = {
                "clsid": clsid,
                "found": False,
                "display_name": None,
                "activated": False,
                "ready": False,
                "error": f"{label} Translator Add-in not found by CLSID {clsid}.",
            }
            continue

        display_name = getattr(addin, "DisplayName", None)
        activated = bool(getattr(addin, "Activated", False))
        results[label] = {
            "clsid": clsid,
            "found": True,
            "display_name": display_name,
            "activated": activated,
            "ready": True,
        }

    all_ready = all(
        results.get(label, {}).get("ready", False)
        for label in CORE_TRANSLATOR_CLSIDS
    )
    return {
        "all_ready": all_ready,
        "core_ready": all_ready,
        "addins": results,
    }


def probe_inventor(
    app: Any = None,
    allow_launch: bool = False,
) -> dict[str, Any]:
    """Probe Inventor version, capability flags, active project, templates, and translators."""
    if app is None:
        try:
            app = connect_inventor(allow_launch=allow_launch)
        except Exception as exc:
            return {
                "ok": False,
                "connected": False,
                "running_processes": detect_running_inventor_processes(),
                "version": None,
                "capabilities": None,
                "slot_strategy": "PlanarSketch + ExtrudeCut",
                "active_project": None,
                "metric_templates": None,
                "translators": None,
                "error": str(exc),
            }

    sw_ver = app.SoftwareVersion
    major = int(sw_ver.Major)
    minor = int(getattr(sw_ver, "Minor", 0))
    display_name = str(getattr(sw_ver, "DisplayName", f"Autodesk Inventor (Major {major})"))
    build_id = getattr(sw_ver, "BuildIdentifier", None)
    mapped_year = major_to_year(major)

    capabilities = evaluate_capabilities(major)
    active_project = get_active_project_info(app)
    metric_templates = resolve_metric_templates(app)
    translators = check_translator_addins(app)

    return {
        "ok": capabilities["supported_baseline"],
        "connected": True,
        "version": {
            "display_name": display_name,
            "major": major,
            "minor": minor,
            "build_identifier": build_id,
            "mapped_year": mapped_year,
        },
        "capabilities": capabilities,
        "slot_strategy": recommended_slot_strategy(major),
        "active_project": active_project,
        "metric_templates": metric_templates,
        "translators": translators,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Probe Autodesk Inventor version, capabilities, active .ipj, Metric templates, and Translators."
    )
    parser.add_argument(
        "--allow-launch",
        action="store_true",
        help="Allow launching Autodesk Inventor via Dispatch if no running instance is attached.",
    )
    args = parser.parse_args(argv)

    payload = probe_inventor(allow_launch=args.allow_launch)
    print(json.dumps(payload, indent=2))
    return 0 if payload.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
