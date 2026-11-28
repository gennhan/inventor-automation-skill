"""Internal execution-core package for reliable Autodesk Inventor automation.

Provides lightweight, JSON-serializable execution primitives without importing
COM/pywin32 at import time:
- ``state``        Unified Run/Step/Execution/Verification/Recovery state models
- ``capability``   Inventor SoftwareVersion.Major capability facade
- ``trace``        Append-only JSONL execution trace adapter with secret redaction
- ``verification`` Unified VerificationResult adapter (BLOCKED > FAIL > WARN > PASS)
- ``recovery``     Deterministic error classification & recovery decision layer
- ``execution``    Internal orchestration glue (State + Handler + Verification + Recovery + Trace)
"""

from .capability import (
    capability_gap,
    evaluate_inventor_capabilities,
    get_capability,
    get_capability_status,
    recommended_slot_strategy,
    requires_review,
)
from .execution import (
    ExecutionAssessment,
    execute_with_core,
    normalize_tool_payload,
)
from .recovery import (
    DEFAULT_MAX_RETRIES,
    ErrorKind,
    classify_error,
    decide,
    recovery_hint,
)
from .state import (
    RECOVERY_ACTIONS,
    SCHEMA_VERSION,
    ExecutionResult,
    InvalidStateTransition,
    RecoveryDecision,
    RunContext,
    RunStatus,
    StepRecord,
    StepStatus,
    VerificationResult,
    VerificationStatus,
    can_transition_run,
    can_transition_step,
    ensure_run_transition,
    ensure_step_transition,
    now_iso,
)
from .trace import (
    TRACE_EVENT_TYPES,
    append_event,
    emit,
    events_dir,
    read_events,
    redact,
    sanitize_id,
    trace_path_for,
)
from .verification import (
    aggregate_checks,
    aggregate_statuses,
    check_status,
    normalize_status,
    verify,
)

__all__ = [
    # state
    "InvalidStateTransition",
    "RECOVERY_ACTIONS",
    "SCHEMA_VERSION",
    "ExecutionResult",
    "RecoveryDecision",
    "RunContext",
    "RunStatus",
    "StepRecord",
    "StepStatus",
    "VerificationResult",
    "VerificationStatus",
    "can_transition_run",
    "can_transition_step",
    "ensure_run_transition",
    "ensure_step_transition",
    "now_iso",
    # capability
    "capability_gap",
    "evaluate_inventor_capabilities",
    "get_capability",
    "get_capability_status",
    "recommended_slot_strategy",
    "requires_review",
    # trace
    "TRACE_EVENT_TYPES",
    "append_event",
    "emit",
    "events_dir",
    "read_events",
    "redact",
    "sanitize_id",
    "trace_path_for",
    # verification
    "aggregate_checks",
    "aggregate_statuses",
    "check_status",
    "normalize_status",
    "verify",
    # recovery
    "DEFAULT_MAX_RETRIES",
    "ErrorKind",
    "classify_error",
    "decide",
    "recovery_hint",
    # execution
    "ExecutionAssessment",
    "execute_with_core",
    "normalize_tool_payload",
]
