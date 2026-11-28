"""Capability facade for Autodesk Inventor (Major 25-31, 2021-2027).

Wraps ``inv_capability_probe`` version gating rules into a lightweight,
COM-free query interface for the execution core and recovery engine.
"""

from __future__ import annotations

from typing import Any

# Minimum SoftwareVersion.Major required for each Inventor capability
CAPABILITY_MIN_MAJOR: dict[str, dict[str, Any]] = {
    "core_sketch_part_assembly_drawing": {
        "min_major": 25,
        "level": "verified",
        "review_required": False,
        "fallback": None,
    },
    "representations_manager": {
        "min_major": 25,
        "level": "verified",
        "review_required": False,
        "fallback": None,
    },
    "step_pdf_png_export": {
        "min_major": 25,
        "level": "verified",
        "review_required": False,
        "fallback": None,
    },
    "model_states": {
        "min_major": 26,
        "level": "pilot",
        "review_required": True,
        "fallback": "representations_manager",
    },
    "mark_feature": {
        "min_major": 27,
        "level": "pilot",
        "review_required": True,
        "fallback": None,
    },
    "sketch_based_breaks": {
        "min_major": 30,
        "level": "pilot",
        "review_required": True,
        "fallback": None,
    },
    "detail_view_id_tag": {
        "min_major": 30,
        "level": "pilot",
        "review_required": True,
        "fallback": None,
    },
    "slot_feature": {
        "min_major": 31,
        "level": "pilot",
        "review_required": True,
        "fallback": "PlanarSketch + ExtrudeCut",
    },
    "replace_bom_view": {
        "min_major": 31,
        "level": "pilot",
        "review_required": True,
        "fallback": None,
    },
    "browser_folder": {
        "min_major": 31,
        "level": "pilot",
        "review_required": True,
        "fallback": None,
    },
}


def evaluate_inventor_capabilities(major: int) -> dict[str, bool]:
    """Return capability availability flags for the given SoftwareVersion.Major."""
    major_int = int(major)
    return {
        cap_id: major_int >= int(meta["min_major"])
        for cap_id, meta in CAPABILITY_MIN_MAJOR.items()
    }


def recommended_slot_strategy(major: int) -> str:
    """Return the safe slot strategy for the detected Inventor Major version."""
    return "slot_feature" if int(major) >= 31 else "PlanarSketch + ExtrudeCut"


def get_capability(capability_id: str) -> dict[str, Any] | None:
    """Return capability metadata by ID, or None if unknown."""
    entry = CAPABILITY_MIN_MAJOR.get(str(capability_id))
    if entry is None:
        return None
    return {"id": str(capability_id), **entry}


def get_capability_status(capability_id: str, *, major: int | None = None) -> dict[str, Any]:
    """Return structured status for a capability, optionally gated against a Major version."""
    item = get_capability(capability_id)
    if item is None:
        return {
            "status": "unknown",
            "capability_id": str(capability_id),
            "available": False,
            "review_required": True,
            "reason": "Capability is not registered in Inventor capability matrix.",
        }
    available = True if major is None else int(major) >= int(item["min_major"])
    status = item["level"] if available else "capability_gap"
    return {
        "status": status,
        "capability_id": str(capability_id),
        "min_major": item["min_major"],
        "available": available,
        "review_required": bool(item["review_required"]) or not available,
        "fallback": item.get("fallback"),
        "reason": (
            ""
            if available
            else f"Capability '{capability_id}' requires Inventor Major >= {item['min_major']} (detected Major {major})."
        ),
    }


def requires_review(
    *,
    capability_id: str | None = None,
    operation_id: str | None = None,
) -> bool | None:
    """Return whether a capability requires verification/review; None if unknown."""
    key = capability_id or operation_id
    if key is None:
        return None
    item = get_capability(key)
    if item is None:
        return None
    return bool(item.get("review_required", True))


def capability_gap(
    requested_capability: str,
    reason: str = "",
    *,
    searched_existing_tools: bool = True,
    searched_backends: bool = True,
) -> dict[str, Any]:
    """Return a structured capability_gap record handing resolution back to the agent."""
    return {
        "status": "capability_gap",
        "requested_capability": str(requested_capability),
        "reason": str(reason),
        "searched_existing_tools": bool(searched_existing_tools),
        "searched_backends": bool(searched_backends),
        "recommended_action": "agent_resolution_required",
    }


__all__ = [
    "CAPABILITY_MIN_MAJOR",
    "capability_gap",
    "evaluate_inventor_capabilities",
    "get_capability",
    "get_capability_status",
    "recommended_slot_strategy",
    "requires_review",
]
