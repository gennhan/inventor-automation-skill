"""Verification adapter normalizing heterogeneous reviewer outputs into VerificationResult.

Security principle: unable to verify != PASS. Missing reviewers, raised
exceptions, or unrecognized status strings fail closed to ``BLOCKED``.
Priority aggregation order: ``BLOCKED > FAIL > WARN > PASS``.
"""

from __future__ import annotations

from typing import Any, Callable, Iterable, Mapping, Sequence

from .state import VerificationResult, VerificationStatus
from .trace import emit

_STATUS_MAP: dict[str, VerificationStatus] = {
    "pass": VerificationStatus.PASS,
    "passed": VerificationStatus.PASS,
    "ok": VerificationStatus.PASS,
    "success": VerificationStatus.PASS,
    "warn": VerificationStatus.WARN,
    "warning": VerificationStatus.WARN,
    "review_required": VerificationStatus.WARN,
    "fail": VerificationStatus.FAIL,
    "failed": VerificationStatus.FAIL,
    "error": VerificationStatus.FAIL,
    "invalid": VerificationStatus.FAIL,
    "blocked": VerificationStatus.BLOCKED,
    "unsupported": VerificationStatus.BLOCKED,
    "unavailable": VerificationStatus.BLOCKED,
    "manual_required": VerificationStatus.BLOCKED,
}

_STATUS_PRIORITY: dict[VerificationStatus, int] = {
    VerificationStatus.BLOCKED: 3,
    VerificationStatus.FAIL: 2,
    VerificationStatus.WARN: 1,
    VerificationStatus.PASS: 0,
}

_NON_BLOCKING_SEVERITY = frozenset(
    {"p2", "low", "info", "informational", "optional", "note", "debug"}
)

_STATUS_EVENT: dict[VerificationStatus, str] = {
    VerificationStatus.PASS: "verification.passed",
    VerificationStatus.FAIL: "verification.failed",
    VerificationStatus.WARN: "verification.warned",
    VerificationStatus.BLOCKED: "verification.blocked",
}


def normalize_status(value: Any) -> VerificationStatus:
    """Normalize a raw status string into VerificationStatus (unknown -> BLOCKED)."""
    if isinstance(value, VerificationStatus):
        return value
    if value is None or str(value).strip() == "":
        return VerificationStatus.BLOCKED
    return _STATUS_MAP.get(str(value).strip().lower(), VerificationStatus.BLOCKED)


def aggregate_statuses(statuses: Iterable[VerificationStatus | str]) -> VerificationStatus:
    """Deterministically aggregate statuses by BLOCKED > FAIL > WARN > PASS."""
    normalized = [normalize_status(item) for item in statuses]
    if not normalized:
        return VerificationStatus.BLOCKED
    return max(normalized, key=lambda item: _STATUS_PRIORITY[item])


def check_status(check: Mapping[str, Any]) -> VerificationStatus:
    """Normalize a single check item, downgrading optional/info FAIL to WARN."""
    status = normalize_status(check.get("status"))
    if status == VerificationStatus.FAIL:
        severity = str(check.get("severity") or "").strip().lower()
        if severity in _NON_BLOCKING_SEVERITY:
            return VerificationStatus.WARN
        if check.get("optional") is True or check.get("required") is False:
            return VerificationStatus.WARN
    return status


def aggregate_checks(checks: Iterable[Mapping[str, Any]]) -> VerificationStatus:
    """Aggregate an iterable of raw check dictionaries."""
    normalized = [check_status(item) for item in checks if isinstance(item, Mapping)]
    return aggregate_statuses(normalized)


def _coerce_results(value: Any) -> list[Mapping[str, Any]]:
    if value is None:
        return []
    if isinstance(value, Mapping):
        return [value]
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        return [item for item in value if isinstance(item, Mapping)]
    return []


def _status_from_result(result: Mapping[str, Any]) -> VerificationStatus:
    raw = result.get("status")
    if raw is None and isinstance(result.get("evaluation"), Mapping):
        raw = result["evaluation"].get("status")
    return normalize_status(raw)


def _result_reason(status: VerificationStatus, results: list[Mapping[str, Any]]) -> str | None:
    if status == VerificationStatus.PASS:
        return None
    for result in results:
        if _status_from_result(result) != status:
            continue
        for key in ("reason", "message", "error_code", "manual_review_reason"):
            value = result.get(key)
            if value:
                return str(value)
    return None


def _result_error_code(status: VerificationStatus, results: list[Mapping[str, Any]]) -> str | None:
    if status == VerificationStatus.PASS:
        return None
    for result in results:
        if _status_from_result(result) != status:
            continue
        value = result.get("error_code")
        if value:
            return str(value)
    return None


def _dedup_artifacts(items: Iterable[Any]) -> list[dict[str, Any]]:
    seen: set[str] = set()
    result: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, Mapping):
            continue
        record = dict(item)
        path = record.get("path")
        if path is not None:
            key = str(path)
            if key in seen:
                continue
            seen.add(key)
        result.append(record)
    return result


def _trace_event(
    event_type: str,
    trace_dir: Any,
    *,
    run_id: str | None,
    step_id: str | None,
    capability_id: str | None,
    status: VerificationStatus | None,
    message: str = "",
    data: Mapping[str, Any] | None = None,
) -> None:
    if trace_dir is None:
        return
    try:
        emit(
            trace_dir,
            event_type,
            run_id=run_id or None,
            step_id=step_id,
            capability_id=capability_id,
            verification_status=status.value if status is not None else None,
            message=message,
            data=data,
        )
    except Exception:
        pass


def _execution_summary(execution: Any) -> dict[str, Any] | None:
    if execution is None:
        return None
    if isinstance(execution, Mapping):
        return {"success": execution.get("success"), "error_code": execution.get("error_code")}
    if hasattr(execution, "success"):
        return {"success": execution.success, "error_code": getattr(execution, "error_code", None)}
    return None


def verify(
    *,
    capability_id: str | None = None,
    execution: Any = None,
    reviewer: Callable[[], Any] | None = None,
    reviewer_result: Any = None,
    artifacts: Sequence[Mapping[str, Any]] | None = None,
    evidence: Sequence[Mapping[str, Any]] | None = None,
    trace_dir: Any = None,
    run_id: str | None = None,
    step_id: str | None = None,
) -> VerificationResult:
    """Invoke a reviewer callable or consume an existing review result into VerificationResult."""
    _trace_event(
        "verification.started",
        trace_dir,
        run_id=run_id,
        step_id=step_id,
        capability_id=capability_id,
        status=None,
        message="Starting verification",
        data=_execution_summary(execution),
    )

    results: list[Mapping[str, Any]] = []
    reviewer_error: Exception | None = None
    if reviewer_result is not None:
        results = _coerce_results(reviewer_result)
    elif reviewer is not None:
        try:
            results = _coerce_results(reviewer())
        except Exception as exc:
            reviewer_error = exc

    if reviewer_error is not None:
        verdict = VerificationResult(
            status=VerificationStatus.BLOCKED,
            reason=f"Reviewer execution failed: {type(reviewer_error).__name__}",
            checks=[
                {
                    "id": "verification_reviewer_error",
                    "status": "blocked",
                    "message": str(reviewer_error),
                }
            ],
            error_code="reviewer_error",
            manual_review_required=False,
        )
        _trace_event(
            _STATUS_EVENT[verdict.status],
            trace_dir,
            run_id=run_id,
            step_id=step_id,
            capability_id=capability_id,
            status=verdict.status,
            message=verdict.reason or "",
        )
        return verdict

    if not results:
        verdict = VerificationResult(
            status=VerificationStatus.BLOCKED,
            reason="No reviewer configured and no existing review result; verification cannot complete.",
            error_code="verification_unavailable",
        )
        _trace_event(
            _STATUS_EVENT[verdict.status],
            trace_dir,
            run_id=run_id,
            step_id=step_id,
            capability_id=capability_id,
            status=verdict.status,
            message=verdict.reason or "",
        )
        return verdict

    status = aggregate_statuses(_status_from_result(result) for result in results)
    checks: list[dict[str, Any]] = []
    for result in results:
        for key in ("checks", "issues"):
            for item in result.get(key) or []:
                if isinstance(item, Mapping):
                    checks.append(dict(item))
    if checks:
        status = aggregate_statuses((status, aggregate_checks(checks)))

    merged_artifacts = _dedup_artifacts(
        [*(artifacts or [])]
        + [item for result in results for item in (result.get("artifacts") or [])]
    )
    merged_evidence = [*(evidence or [])] + [
        item
        for result in results
        for item in (result.get("evidence") or [])
        if isinstance(item, Mapping)
    ]
    manual_review_required = status == VerificationStatus.WARN or any(
        bool(result.get("manual_review_required") or result.get("manualReviewRequired"))
        for result in results
    )

    verdict = VerificationResult(
        status=status,
        reason=_result_reason(status, results),
        checks=checks,
        artifacts=merged_artifacts,
        evidence=merged_evidence,
        manual_review_required=manual_review_required,
        error_code=_result_error_code(status, results),
    )
    _trace_event(
        _STATUS_EVENT[verdict.status],
        trace_dir,
        run_id=run_id,
        step_id=step_id,
        capability_id=capability_id,
        status=verdict.status,
        message=verdict.reason
        or ("Verification passed" if verdict.status == VerificationStatus.PASS else ""),
    )
    return verdict


__all__ = [
    "aggregate_checks",
    "aggregate_statuses",
    "check_status",
    "normalize_status",
    "verify",
]
