"""Append-only JSONL execution trace adapter with sensitive-key redaction.

Records process execution history into ``<queue_dir>/events/<safe_id>.jsonl``
using an additive schema. Strictly separated from artifact delivery ledgers.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Mapping

from .state import now_iso

TRACE_EVENT_TYPES = frozenset(
    {
        "run.created",
        "run.started",
        "step.started",
        "tool.called",
        "tool.succeeded",
        "tool.failed",
        "verification.started",
        "verification.passed",
        "verification.warned",
        "verification.failed",
        "verification.blocked",
        "recovery.retry",
        "recovery.backend_fallback",
        "recovery.decision",
        "capability.gap",
        "run.blocked",
        "run.failed",
        "run.completed",
    }
)

_SAFE_ID_CHARS = re.compile(r"[^A-Za-z0-9_-]")
_SENSITIVE_KEY = re.compile(
    r"prompt|api[_-]?key|token|secret|password|credential|authorization",
    re.IGNORECASE,
)


def sanitize_id(value: Any) -> str:
    """Return a filesystem-safe event filename stem."""
    safe = _SAFE_ID_CHARS.sub("", str(value or ""))
    return safe[:96] if safe else "unknown"


def events_dir(queue_dir: str | Path) -> Path:
    """Return ``<queue_dir>/events``, creating it if needed."""
    directory = Path(queue_dir) / "events"
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def trace_path_for(queue_dir: str | Path, key: Any) -> Path:
    """Return the JSONL trace file path for a given run or job ID."""
    return events_dir(queue_dir) / f"{sanitize_id(key)}.jsonl"


def redact(value: Any, key: str = "") -> Any:
    """Recursively replace sensitive key values with ``[redacted]``."""
    if _SENSITIVE_KEY.search(str(key)):
        return "[redacted]"
    if isinstance(value, Mapping):
        return {
            str(item_key): redact(item_value, str(item_key))
            for item_key, item_value in value.items()
        }
    if isinstance(value, list):
        return [redact(item, key) for item in value]
    return value


def _event_key(event: Mapping[str, Any], key: str | None = None) -> str:
    if key:
        return str(key)
    for field_name in ("run_id", "trace_id", "jobId", "job_id"):
        if event.get(field_name):
            return str(event[field_name])
    return "unknown"


def append_event(
    queue_dir: str | Path,
    event: Mapping[str, Any],
    *,
    key: str | None = None,
) -> Path:
    """Append one redacted JSONL event line and return the target path."""
    path = trace_path_for(queue_dir, _event_key(event, key))
    line = json.dumps(redact(event), ensure_ascii=False)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(line + "\n")
        handle.flush()
    return path


def emit(
    queue_dir: str | Path,
    event_type: str,
    *,
    key: str | None = None,
    run_id: str | None = None,
    trace_id: str | None = None,
    step_id: str | None = None,
    parent_step_id: str | None = None,
    capability_id: str | None = None,
    backend: str | None = None,
    duration_ms: int | None = None,
    error_code: str | None = None,
    retry_count: int | None = None,
    verification_status: str | None = None,
    message: str = "",
    data: Mapping[str, Any] | None = None,
    at: str | None = None,
) -> Path:
    """Construct and append a structured additive-schema trace event."""
    event: dict[str, Any] = {
        "type": str(event_type),
        "at": at or now_iso(),
        "message": str(message),
    }
    optional = {
        "run_id": run_id,
        "trace_id": trace_id,
        "step_id": step_id,
        "parent_step_id": parent_step_id,
        "capability_id": capability_id,
        "backend": backend,
        "duration_ms": duration_ms,
        "error_code": error_code,
        "retry_count": retry_count,
        "verification_status": verification_status,
    }
    for name, value in optional.items():
        if value is not None:
            event[name] = value
    if data is not None:
        event["data"] = data
    return append_event(queue_dir, event, key=key)


def read_events(queue_dir: str | Path, key: Any) -> list[dict[str, Any]]:
    """Read all valid JSON event objects for the given run/job key."""
    path = trace_path_for(queue_dir, key)
    if not path.is_file():
        return []
    events: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(item, dict):
                events.append(item)
    return events


__all__ = [
    "TRACE_EVENT_TYPES",
    "append_event",
    "emit",
    "events_dir",
    "read_events",
    "redact",
    "sanitize_id",
    "trace_path_for",
]
