"""Declarative Design Rule Check (DRC) profile validation, merging, and rule-pack loader.

Profiles describe threshold overrides, disabled rules, and data-driven custom
rules using strict allowlists. No code, paths, or URLs are ever executed.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Iterable, Mapping

PROFILE_SCHEMA = "cadstudio.drc-profile"
PROFILE_VERSION = "1.0"
MAX_PROFILE_BYTES = 512 * 1024
MAX_CUSTOM_RULES = 64

TOP_LEVEL_FIELDS = {"schema", "version", "id", "description", "thresholds", "disabledRules", "customRules"}

# Threshold allowlist and merge direction: minimum=larger is stricter, maximum=smaller is stricter.
THRESHOLD_FIELDS: dict[str, str] = {
    "minWallThicknessMm": "minimum",
    "minFeatureSizeMm": "minimum",
    "holeEdgeDistanceRatio": "minimum",
    "holeEdgeDistanceMinMm": "minimum",
    "holeSpacingRatio": "minimum",
    "ligamentMinMm": "minimum",
    "threadEngagementRatio": "minimum",
    "gearMinTeeth": "minimum",
    "sprocketMinTeeth": "minimum",
    "driveTorqueSafetyFactor": "minimum",
    "driveRmsUtilizationMax": "maximum",
    "driveInertiaRatioWarn": "maximum",
    "driveInertiaRatioMax": "maximum",
    "springIndexMin": "plain",
    "springIndexMax": "plain",
    "springIndexHardMin": "plain",
    "springIndexHardMax": "plain",
}

CUSTOM_RULE_FIELDS = {"id", "category", "severity", "appliesTo", "field", "operator", "value", "message"}
RULE_CATEGORIES = {
    "geometry",
    "holes",
    "standard_parts",
    "assembly",
    "drawing",
    "relations",
    "fastener",
    "drive",
    "custom",
}
RULE_SEVERITIES = {"info", "minor", "warning", "major", "critical"}
RULE_OPERATORS = {"lt", "lte", "gt", "gte", "eq", "ne"}
APPLIES_TO = {"hole", "feature", "standard_part", "document"}

_IDENTIFIER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")


class DrcProfileError(ValueError):
    """Raised when a DRC profile fails schema or value validation."""


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise DrcProfileError(message)


def _number(value: Any, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise DrcProfileError(f"{field} must be a number")
    number = float(value)
    if number != number or number in (float("inf"), float("-inf")):
        raise DrcProfileError(f"{field} must be a finite number")
    return number


def _validate_custom_rule(rule: Mapping[str, Any]) -> dict[str, Any]:
    _require(isinstance(rule, Mapping), "Each item in customRules must be an object")
    unknown = set(rule) - CUSTOM_RULE_FIELDS
    _require(not unknown, f"Custom rule contains unknown fields: {', '.join(sorted(unknown))}")
    rule_id = str(rule.get("id") or "").strip()
    _require(bool(_IDENTIFIER.match(rule_id)), f"Invalid custom rule id: {rule_id!r}")
    category = str(rule.get("category") or "custom")
    _require(category in RULE_CATEGORIES, f"Unknown rule category: {category}")
    severity = str(rule.get("severity") or "warning")
    _require(severity in RULE_SEVERITIES, f"Unknown severity: {severity}")
    applies_to = str(rule.get("appliesTo") or "document")
    _require(applies_to in APPLIES_TO, f"Unknown appliesTo: {applies_to}")
    field = str(rule.get("field") or "").strip()
    _require(bool(field) and len(field) <= 64, "Custom rule field must be a non-empty short string")
    operator = str(rule.get("operator") or "").strip()
    _require(operator in RULE_OPERATORS, f"Unknown operator: {operator}")
    value = rule.get("value")
    _require(
        isinstance(value, (int, float, str)) and not isinstance(value, bool),
        "Custom rule value must be a number or string",
    )
    message = str(rule.get("message") or "").strip()
    _require(bool(message) and len(message) <= 300, "Custom rule message must be non-empty short text")
    return {
        "id": rule_id,
        "category": category,
        "severity": severity,
        "appliesTo": applies_to,
        "field": field,
        "operator": operator,
        "value": value,
        "message": message,
    }


def validate_profile(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Validate a DRC profile object and return a normalized copy."""
    _require(isinstance(payload, Mapping), "Profile must be a JSON object")
    unknown = set(payload) - TOP_LEVEL_FIELDS
    _require(not unknown, f"Profile contains unknown top-level fields: {', '.join(sorted(unknown))}")
    schema = str(payload.get("schema") or PROFILE_SCHEMA)
    _require(schema == PROFILE_SCHEMA, f"schema must be {PROFILE_SCHEMA}")

    thresholds_in = payload.get("thresholds") or {}
    _require(isinstance(thresholds_in, Mapping), "thresholds must be an object")
    unknown_t = set(thresholds_in) - set(THRESHOLD_FIELDS)
    _require(not unknown_t, f"thresholds contains unknown keys: {', '.join(sorted(unknown_t))}")
    thresholds = {key: _number(value, key) for key, value in thresholds_in.items()}
    _require(
        all(value > 0 for value in thresholds.values()),
        "Thresholds must be greater than zero; use disabledRules to disable a rule",
    )
    _require(thresholds.get("driveRmsUtilizationMax", 1.0) <= 1.0, "driveRmsUtilizationMax cannot exceed 1")
    _require(thresholds.get("driveTorqueSafetyFactor", 1.0) >= 1.0, "driveTorqueSafetyFactor cannot be less than 1")

    disabled_in = payload.get("disabledRules") or []
    _require(isinstance(disabled_in, (list, tuple)), "disabledRules must be an array")
    disabled: list[str] = []
    for item in disabled_in:
        text = str(item).strip()
        _require(bool(_IDENTIFIER.match(text)), f"disabledRules contains invalid rule id: {text!r}")
        disabled.append(text)

    custom_in = payload.get("customRules") or []
    _require(isinstance(custom_in, (list, tuple)), "customRules must be an array")
    _require(len(custom_in) <= MAX_CUSTOM_RULES, f"Custom rule count exceeds limit {MAX_CUSTOM_RULES}")
    custom = [_validate_custom_rule(rule) for rule in custom_in]
    ids = [rule["id"] for rule in custom]
    _require(len(ids) == len(set(ids)), "Custom rule ids must be unique")
    _require(
        not any(value.upper().startswith("DRC-") for value in ids),
        "Custom rules cannot use the reserved DRC- prefix",
    )

    return {
        "schema": PROFILE_SCHEMA,
        "version": str(payload.get("version") or PROFILE_VERSION),
        "id": str(payload.get("id") or "inline"),
        "description": str(payload.get("description") or ""),
        "thresholds": thresholds,
        "disabledRules": disabled,
        "customRules": custom,
    }


def load_profile(source: str | Path | Mapping[str, Any]) -> dict[str, Any]:
    """Load and validate a DRC profile from a dict or JSON file path."""
    if isinstance(source, Mapping):
        return validate_profile(source)
    path = Path(source)
    _require(path.is_file(), f"Profile file not found: {path}")
    _require(path.stat().st_size <= MAX_PROFILE_BYTES, "Profile file is too large")
    payload = json.loads(path.read_text(encoding="utf-8"))
    return validate_profile(payload)


RULE_PACKS_DIR = Path(__file__).resolve().parents[1] / "profiles" / "drc"
_PACK_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")


def list_rule_packs() -> list[dict[str, Any]]:
    """List built-in industry DRC rule packs under ``profiles/drc/*.json``."""
    packs: list[dict[str, Any]] = []
    if not RULE_PACKS_DIR.is_dir():
        return packs
    for path in sorted(RULE_PACKS_DIR.glob("*.json")):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        packs.append(
            {
                "name": path.stem,
                "id": str(payload.get("id") or path.stem),
                "description": str(payload.get("description") or ""),
                "thresholdKeys": sorted((payload.get("thresholds") or {}).keys()),
                "customRuleCount": len(payload.get("customRules") or []),
            }
        )
    return packs


def load_rule_pack(name: str) -> dict[str, Any]:
    """Load and validate a named built-in industry rule pack safely."""
    safe = str(name).strip()
    _require(bool(_PACK_NAME.match(safe)), f"Invalid rule pack name: {name!r}")
    path = RULE_PACKS_DIR / f"{safe}.json"
    _require(path.is_file(), f"Rule pack not found: {safe}")
    return load_profile(path)


def merge_profiles(profiles: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """Merge validated DRC profiles using monotonic strictness rules."""
    thresholds: dict[str, float] = {}
    disabled: list[str] = []
    custom: dict[str, dict[str, Any]] = {}
    for profile in profiles:
        validated = validate_profile(profile)
        for key, value in validated["thresholds"].items():
            direction = THRESHOLD_FIELDS.get(key, "plain")
            if key not in thresholds:
                thresholds[key] = value
            elif direction == "minimum":
                thresholds[key] = max(thresholds[key], value)
            elif direction == "maximum":
                thresholds[key] = min(thresholds[key], value)
            else:
                thresholds[key] = value
        for item in validated["disabledRules"]:
            if item not in disabled:
                disabled.append(item)
        for rule in validated["customRules"]:
            custom[rule["id"]] = rule
    return {
        "schema": PROFILE_SCHEMA,
        "version": PROFILE_VERSION,
        "id": "merged",
        "description": "",
        "thresholds": thresholds,
        "disabledRules": disabled,
        "customRules": list(custom.values()),
    }
