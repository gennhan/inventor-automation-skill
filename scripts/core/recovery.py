"""Deterministic error classification and recovery decision layer for Autodesk Inventor.

Answers one question: given a failure (error code, exception, COM HRESULT,
verification result, or message), what recovery action should be taken next?
It NEVER performs retries, modifies models, or spawns processes itself.

Safe default: uncertain -> BLOCK / FAIL / REPLAN; never retry blindly on
unknown errors. Unknown failures classify conservatively as ``ErrorKind.FATAL``.
"""

from __future__ import annotations

from enum import Enum
from typing import Any, Mapping

from . import capability as _capability_facade
from .state import RecoveryDecision, VerificationStatus
from .trace import emit
from .verification import check_status, normalize_status

DEFAULT_MAX_RETRIES = 2


class ErrorKind(str, Enum):
    """Normalized execution-layer error categories."""

    TRANSIENT = "transient"
    INVALID_ARGUMENT = "invalid_argument"
    ENVIRONMENT_MISSING = "environment_missing"
    TOOL_UNAVAILABLE = "tool_unavailable"
    BACKEND_UNAVAILABLE = "backend_unavailable"
    VERIFICATION_FAILED = "verification_failed"
    USER_ACTION_REQUIRED = "user_action_required"
    POLICY_BLOCKED = "policy_blocked"
    CAPABILITY_GAP = "capability_gap"
    FATAL = "fatal"


# Inventor-specific and general structured error codes -> ErrorKind
_ERROR_CODE_KIND: dict[str, ErrorKind] = {
    # Inventor COM attachment, UAC/ROT, and apartment initialization
    "inv_mk_e_unavailable": ErrorKind.USER_ACTION_REQUIRED,
    "mk_e_unavailable": ErrorKind.USER_ACTION_REQUIRED,
    "inv_uac_mismatch": ErrorKind.USER_ACTION_REQUIRED,
    "inv_not_running": ErrorKind.BACKEND_UNAVAILABLE,
    "inv_not_installed": ErrorKind.ENVIRONMENT_MISSING,
    "inv_com_not_initialized": ErrorKind.ENVIRONMENT_MISSING,
    "co_e_notinitialized": ErrorKind.ENVIRONMENT_MISSING,
    "inv_rpc_call_rejected": ErrorKind.TRANSIENT,
    "rpc_e_call_rejected": ErrorKind.TRANSIENT,
    "inv_busy_modal_dialog": ErrorKind.USER_ACTION_REQUIRED,
    # Inventor TransactionManager & modeling failures
    "inv_transaction_aborted": ErrorKind.TOOL_UNAVAILABLE,
    "inv_rebuild_failed": ErrorKind.VERIFICATION_FAILED,
    "inv_sketch_underconstrained": ErrorKind.VERIFICATION_FAILED,
    "inv_one_based_index_error": ErrorKind.INVALID_ARGUMENT,
    # Inventor Design Project (.ipj), templates, and translators
    "inv_project_missing": ErrorKind.ENVIRONMENT_MISSING,
    "inv_ipj_missing": ErrorKind.ENVIRONMENT_MISSING,
    "inv_template_missing": ErrorKind.ENVIRONMENT_MISSING,
    "inv_translator_missing": ErrorKind.ENVIRONMENT_MISSING,
    "inv_file_not_found": ErrorKind.INVALID_ARGUMENT,
    "inv_file_future_version": ErrorKind.USER_ACTION_REQUIRED,
    # Post-2021 Inventor API version / capability gating (Major 25-31)
    "inv_version_mismatch": ErrorKind.CAPABILITY_GAP,
    "inv_major_unsupported": ErrorKind.CAPABILITY_GAP,
    "inv_capability_gated": ErrorKind.CAPABILITY_GAP,
    "inv_post_2021_api_unavailable": ErrorKind.CAPABILITY_GAP,
    # Workspace and governance policy violations
    "inv_workspace_boundary_violation": ErrorKind.POLICY_BLOCKED,
    "inv_document_identity_mismatch": ErrorKind.POLICY_BLOCKED,
    "inv_approval_required": ErrorKind.POLICY_BLOCKED,
    # General CAD-agnostic engineering checks (DRC / DFM / Drawing)
    "invalid_neutral_document": ErrorKind.INVALID_ARGUMENT,
    "dfm_unknown_process": ErrorKind.INVALID_ARGUMENT,
    "dfm_invalid_profile": ErrorKind.INVALID_ARGUMENT,
    "dfm_invalid_brep_evidence": ErrorKind.INVALID_ARGUMENT,
    "dfm_missing_inputs": ErrorKind.INVALID_ARGUMENT,
    "dfm_brep_evidence_required": ErrorKind.ENVIRONMENT_MISSING,
    "drawing_pdf_text_parse_failed": ErrorKind.TRANSIENT,
    "drawing_pdf_text_parser_missing": ErrorKind.ENVIRONMENT_MISSING,
    "drawing_final_pdf_required": ErrorKind.VERIFICATION_FAILED,
    "drawing_review_findings": ErrorKind.VERIFICATION_FAILED,
    "unknown_operation_route": ErrorKind.CAPABILITY_GAP,
    "no_compatible_backend_available": ErrorKind.BACKEND_UNAVAILABLE,
}

_EXCEPTION_KIND: dict[str, ErrorKind] = {
    "TimeoutError": ErrorKind.TRANSIENT,
    "InventorNotInstalledError": ErrorKind.ENVIRONMENT_MISSING,
    "InventorConnectionError": ErrorKind.BACKEND_UNAVAILABLE,
    "DocumentIdentityError": ErrorKind.POLICY_BLOCKED,
    "ApprovalError": ErrorKind.POLICY_BLOCKED,
    "DesignSpecError": ErrorKind.INVALID_ARGUMENT,
    "DfmProfileError": ErrorKind.INVALID_ARGUMENT,
    "DrcProfileError": ErrorKind.INVALID_ARGUMENT,
    "UnsupportedFeatureError": ErrorKind.CAPABILITY_GAP,
    "ModuleNotFoundError": ErrorKind.ENVIRONMENT_MISSING,
    "ImportError": ErrorKind.ENVIRONMENT_MISSING,
}

# Inventor COM HRESULT / message classification hints (case-insensitive substring match)
_MESSAGE_HINTS: tuple[tuple[str, ErrorKind], ...] = (
    # MK_E_UNAVAILABLE (-2147221021 / 0x800401E3) & UAC ROT isolation
    ("mk_e_unavailable", ErrorKind.USER_ACTION_REQUIRED),
    ("-2147221021", ErrorKind.USER_ACTION_REQUIRED),
    ("0x800401e3", ErrorKind.USER_ACTION_REQUIRED),
    ("uac privilege mismatch", ErrorKind.USER_ACTION_REQUIRED),
    ("operation unavailable", ErrorKind.USER_ACTION_REQUIRED),
    # CO_E_NOTINITIALIZED (-2147221008 / 0x800401F0)
    ("co_e_notinitialized", ErrorKind.ENVIRONMENT_MISSING),
    ("-2147221008", ErrorKind.ENVIRONMENT_MISSING),
    ("0x800401f0", ErrorKind.ENVIRONMENT_MISSING),
    ("coinitialize", ErrorKind.ENVIRONMENT_MISSING),
    # RPC_E_CALL_REJECTED (-2147418111 / 0x80010001)
    ("rpc_e_call_rejected", ErrorKind.TRANSIENT),
    ("-2147418111", ErrorKind.TRANSIENT),
    ("0x80010001", ErrorKind.TRANSIENT),
    ("call was rejected by callee", ErrorKind.TRANSIENT),
    # TransactionManager abort
    ("transaction abort", ErrorKind.TOOL_UNAVAILABLE),
    ("transaction aborted", ErrorKind.TOOL_UNAVAILABLE),
    ("transactionmanager", ErrorKind.TOOL_UNAVAILABLE),
    # Missing .ipj or Metric templates
    ("no active designproject", ErrorKind.ENVIRONMENT_MISSING),
    (".ipj", ErrorKind.ENVIRONMENT_MISSING),
    ("templatespath", ErrorKind.ENVIRONMENT_MISSING),
    ("metric template", ErrorKind.ENVIRONMENT_MISSING),
    ("drawing template", ErrorKind.ENVIRONMENT_MISSING),
    # Post-2021 Inventor API version / capability gating
    ("requires inventor major", ErrorKind.CAPABILITY_GAP),
    ("version mismatch", ErrorKind.CAPABILITY_GAP),
    ("major >= 26", ErrorKind.CAPABILITY_GAP),
    ("major >= 27", ErrorKind.CAPABILITY_GAP),
    ("major >= 30", ErrorKind.CAPABILITY_GAP),
    ("major >= 31", ErrorKind.CAPABILITY_GAP),
    ("modelstates", ErrorKind.CAPABILITY_GAP),
    ("markfeatures", ErrorKind.CAPABILITY_GAP),
    ("slot_feature", ErrorKind.CAPABILITY_GAP),
    # Workspace isolation & policy
    ("outside the allowed cad workspace", ErrorKind.POLICY_BLOCKED),
    ("outside the allowed inventor cad workspace", ErrorKind.POLICY_BLOCKED),
    ("approval", ErrorKind.POLICY_BLOCKED),
    ("not allowed", ErrorKind.POLICY_BLOCKED),
    # General fallbacks
    ("timeout", ErrorKind.TRANSIENT),
    ("unstable", ErrorKind.TRANSIENT),
    ("not installed", ErrorKind.ENVIRONMENT_MISSING),
    ("not found", ErrorKind.ENVIRONMENT_MISSING),
    ("license", ErrorKind.USER_ACTION_REQUIRED),
    ("unsupported", ErrorKind.CAPABILITY_GAP),
    ("not implemented", ErrorKind.CAPABILITY_GAP),
)

_BLOCKED_HINTS: tuple[tuple[str, ErrorKind], ...] = (
    ("mk_e_unavailable", ErrorKind.USER_ACTION_REQUIRED),
    ("-2147221021", ErrorKind.USER_ACTION_REQUIRED),
    ("uac", ErrorKind.USER_ACTION_REQUIRED),
    ("license", ErrorKind.USER_ACTION_REQUIRED),
    ("approval", ErrorKind.POLICY_BLOCKED),
    ("not allowed", ErrorKind.POLICY_BLOCKED),
    ("outside the allowed", ErrorKind.POLICY_BLOCKED),
    ("coinitialize", ErrorKind.ENVIRONMENT_MISSING),
    (".ipj", ErrorKind.ENVIRONMENT_MISSING),
    ("template", ErrorKind.ENVIRONMENT_MISSING),
    ("not installed", ErrorKind.ENVIRONMENT_MISSING),
    ("missing", ErrorKind.ENVIRONMENT_MISSING),
    ("major >=", ErrorKind.CAPABILITY_GAP),
    ("version mismatch", ErrorKind.CAPABILITY_GAP),
    ("unsupported", ErrorKind.CAPABILITY_GAP),
    ("not implemented", ErrorKind.CAPABILITY_GAP),
    ("unavailable", ErrorKind.BACKEND_UNAVAILABLE),
)


def recovery_hint(
    kind: ErrorKind,
    *,
    error_code: str | None = None,
    message: str | None = None,
) -> str:
    """Return an actionable Autodesk Inventor recovery hint for a classified failure."""
    haystack = f"{error_code or ''} {message or ''}".lower()

    if any(tok in haystack for tok in ("mk_e_unavailable", "-2147221021", "0x800401e3", "uac", "operation unavailable")):
        return (
            "Ensure Autodesk Inventor is running and that Inventor and Python/VS Code run at the "
            "exact same Windows UAC elevation level (avoid running Inventor as Administrator while "
            "Python runs as a standard user), then dismiss any modal startup dialogs."
        )
    if any(tok in haystack for tok in ("co_e_notinitialized", "-2147221008", "0x800401f0", "coinitialize")):
        return (
            "Initialize the Windows COM apartment on the calling thread via pythoncom.CoInitialize() "
            "before calling GetActiveObject('Inventor.Application') or Dispatch."
        )
    if any(tok in haystack for tok in ("rpc_e_call_rejected", "-2147418111", "0x80010001", "callee")):
        return (
            "Inventor COM server is temporarily busy (rebuild or modal dialog active). "
            "Wait briefly, verify app.SilentOperation=True for automated operations, and retry."
        )
    if any(tok in haystack for tok in ("transaction", "abort")):
        return (
            "The Inventor TransactionManager aborted and rolled back the failed mutation. "
            "Inspect sketch closure, plane orientation, and mm-to-cm unit conversion before replanning."
        )
    if any(tok in haystack for tok in (".ipj", "designproject", "inv_project_missing")):
        return (
            "Activate a valid Autodesk Inventor Design Project (.ipj) and verify via inv_doctor."
        )
    if any(tok in haystack for tok in ("template", "templatespath")):
        return (
            "Verify Metric templates under FileOptions.TemplatesPath (Standard (mm).ipt, Standard (mm).iam, "
            "ISO.idw / ISO.dwg) or pin a custom company drawing template via INV_DRAWING_TEMPLATE."
        )
    if kind == ErrorKind.CAPABILITY_GAP or any(
        tok in haystack for tok in ("major >=", "version mismatch", "modelstates", "markfeatures", "slot_feature")
    ):
        return (
            "Requested API exceeds the detected Inventor SoftwareVersion.Major capability floor. "
            "Run inv_capability_probe and fall back to Major 25 (2021+) equivalents "
            "(e.g., PlanarSketch + ExtrudeCut for slots, RepresentationsManager instead of ModelStates)."
        )
    if kind == ErrorKind.POLICY_BLOCKED:
        return (
            "Blocked by governance or workspace policy. Ensure outputs target CAD-Workspace\\Inventor "
            "and obtain explicit approval when INV_MCP_APPROVAL=server is enabled."
        )
    return "Inspect inv_doctor and structured error details before replanning."


def _coerce_kind(value: Any) -> ErrorKind | None:
    if isinstance(value, ErrorKind):
        return value
    if value is None:
        return None
    text = str(value).strip().lower()
    for member in ErrorKind:
        if member.value == text:
            return member
    return None


def _hint_kind(text: str, hints: tuple[tuple[str, ErrorKind], ...]) -> ErrorKind | None:
    lowered = text.lower()
    for keyword, kind in hints:
        if keyword in lowered:
            return kind
    return None


def _classify_exception(exception: BaseException) -> ErrorKind:
    name = type(exception).__name__
    if name in _EXCEPTION_KIND:
        return _EXCEPTION_KIND[name]
    msg = str(exception)
    if msg:
        hinted = _hint_kind(msg, _MESSAGE_HINTS)
        if hinted is not None:
            return hinted
    if isinstance(exception, TimeoutError):
        return ErrorKind.TRANSIENT
    if isinstance(exception, (ModuleNotFoundError, ImportError)):
        return ErrorKind.ENVIRONMENT_MISSING
    if isinstance(exception, ValueError):
        return ErrorKind.INVALID_ARGUMENT
    return ErrorKind.FATAL


def _verification_fail_present(verification_result: Mapping[str, Any]) -> bool:
    for check in verification_result.get("checks") or []:
        if isinstance(check, Mapping) and check_status(check) == VerificationStatus.FAIL:
            return True
    return False


def _classify_blocked(result: Mapping[str, Any]) -> ErrorKind:
    text = " ".join(
        filter(
            None,
            [str(result.get("reason") or ""), str(result.get("message") or "")],
        )
    ).strip()
    if text:
        kind = _hint_kind(text, _BLOCKED_HINTS)
        if kind is not None:
            return kind
    return ErrorKind.USER_ACTION_REQUIRED


def _classify_verification(verification_result: Mapping[str, Any]) -> ErrorKind | None:
    status = normalize_status(verification_result.get("status"))
    if status in (VerificationStatus.PASS, VerificationStatus.WARN):
        return None
    if status == VerificationStatus.FAIL:
        return ErrorKind.VERIFICATION_FAILED
    if _verification_fail_present(verification_result):
        return ErrorKind.VERIFICATION_FAILED
    return _classify_blocked(verification_result)


def _classify_capability(capability_result: Mapping[str, Any]) -> ErrorKind | None:
    status = str(capability_result.get("status") or "").strip().lower()
    if status == "capability_gap":
        return ErrorKind.CAPABILITY_GAP
    code = str(capability_result.get("error_code") or "").strip().lower()
    if code and code in _ERROR_CODE_KIND:
        return _ERROR_CODE_KIND[code]
    if status == "unavailable":
        return ErrorKind.BACKEND_UNAVAILABLE
    if status == "blocked":
        return _classify_blocked(capability_result)
    return None


def _classify_execution(execution_result: Mapping[str, Any]) -> ErrorKind | None:
    if execution_result.get("success") is True:
        return None
    code = str(execution_result.get("error_code") or "").strip().lower()
    if code and code in _ERROR_CODE_KIND:
        return _ERROR_CODE_KIND[code]
    kind = _coerce_kind(execution_result.get("error_kind"))
    if kind is not None:
        return kind
    msg = str(execution_result.get("message") or "")
    if msg:
        hinted = _hint_kind(msg, _MESSAGE_HINTS)
        if hinted is not None:
            return hinted
    return ErrorKind.TOOL_UNAVAILABLE


def classify_error(
    *,
    error_kind: Any = None,
    error_code: str | None = None,
    exception: BaseException | None = None,
    execution_result: Mapping[str, Any] | None = None,
    verification_result: Mapping[str, Any] | None = None,
    capability_result: Mapping[str, Any] | None = None,
    policy_result: Mapping[str, Any] | None = None,
    message: str | None = None,
) -> ErrorKind | None:
    """Classify a failure deterministically into ErrorKind (None if no recovery needed)."""
    if error_kind is not None:
        kind = _coerce_kind(error_kind)
        if kind is not None:
            return kind

    if error_code:
        code = str(error_code).strip().lower()
        kind = _ERROR_CODE_KIND.get(code)
        if kind is not None:
            return kind

    if policy_result is not None:
        return ErrorKind.POLICY_BLOCKED

    if capability_result is not None:
        kind = _classify_capability(capability_result)
        if kind is not None:
            return kind

    if verification_result is not None:
        return _classify_verification(verification_result)

    if execution_result is not None:
        kind = _classify_execution(execution_result)
        if kind is not None:
            return kind

    if exception is not None:
        code = str(getattr(exception, "code", "") or "").lower()
        if code in _ERROR_CODE_KIND:
            return _ERROR_CODE_KIND[code]
        return _classify_exception(exception)

    if message:
        kind = _hint_kind(str(message), _MESSAGE_HINTS)
        if kind is not None:
            return kind

    return ErrorKind.FATAL


def _resolve_fallback(
    *,
    capability_id: str | None,
    explicit_fallback: str | None,
    capability_facade: Any,
) -> str | None:
    if explicit_fallback:
        return str(explicit_fallback)
    if not capability_id or capability_facade is None:
        return None
    try:
        item = capability_facade.get_capability(capability_id)
        if isinstance(item, Mapping) and item.get("fallback"):
            return str(item["fallback"])
    except Exception:
        return None
    return None


def _trace_decision(
    decision: RecoveryDecision,
    trace_dir: Any,
    run_id: str | None,
    step_id: str | None,
) -> None:
    if trace_dir is None:
        return
    if decision.decision == "retry":
        event_type = "recovery.retry"
    elif decision.decision == "fallback_backend":
        event_type = "recovery.backend_fallback"
    else:
        event_type = "recovery.decision"
    try:
        emit(
            trace_dir,
            event_type,
            run_id=run_id or None,
            step_id=step_id,
            error_code=decision.error_kind,
            retry_count=decision.retry_count,
            message=decision.reason,
            data={"action": decision.decision, "fallback_backend": decision.fallback_backend},
        )
    except Exception:
        pass


def decide(
    *,
    error_kind: Any = None,
    error_code: str | None = None,
    exception: BaseException | None = None,
    message: str | None = None,
    execution_result: Mapping[str, Any] | None = None,
    verification_result: Mapping[str, Any] | None = None,
    capability_result: Mapping[str, Any] | None = None,
    policy_result: Mapping[str, Any] | None = None,
    capability_id: str | None = None,
    operation_id: str | None = None,
    failed_backend: str | None = None,
    fallback_backend: str | None = None,
    retry_count: int = 0,
    max_retries: int | None = None,
    capability_facade: Any = None,
    trace_dir: Any = None,
    run_id: str | None = None,
    step_id: str | None = None,
) -> RecoveryDecision | None:
    """Compute a deterministic RecoveryDecision; returns None if verification passed/warned."""
    kind = classify_error(
        error_kind=error_kind,
        error_code=error_code,
        exception=exception,
        execution_result=execution_result,
        verification_result=verification_result,
        capability_result=capability_result,
        policy_result=policy_result,
        message=message,
    )
    if kind is None:
        return None

    budget = max(0, int(max_retries) if max_retries is not None else DEFAULT_MAX_RETRIES)
    count = max(0, int(retry_count or 0))
    facade = capability_facade if capability_facade is not None else _capability_facade
    raw_msg = message or (str(exception) if exception is not None else None)
    hint = recovery_hint(kind, error_code=error_code, message=raw_msg)

    action: str
    fallback: str | None = None
    reason: str

    if kind == ErrorKind.TRANSIENT:
        if count < budget:
            action = "retry"
            reason = f"Transient error; limited retry allowed. {hint}"
        else:
            action = "fail"
            reason = f"Transient error retry limit reached (max_retries={budget}). {hint}"
    elif kind == ErrorKind.INVALID_ARGUMENT:
        action = "replan_required"
        reason = f"Invalid argument; fix parameters and retry. {hint}"
    elif kind == ErrorKind.BACKEND_UNAVAILABLE:
        fallback = _resolve_fallback(
            capability_id=capability_id or operation_id,
            explicit_fallback=fallback_backend,
            capability_facade=facade,
        )
        if fallback:
            action = "fallback_backend"
            reason = f"Primary backend unavailable; falling back to {fallback}."
        else:
            action = "block"
            reason = f"Backend unavailable with no valid fallback. {hint}"
    elif kind == ErrorKind.TOOL_UNAVAILABLE:
        action = "replan_required"
        reason = f"Operation aborted or tool unavailable; replan required. {hint}"
    elif kind == ErrorKind.ENVIRONMENT_MISSING:
        fallback = _resolve_fallback(
            capability_id=capability_id or operation_id,
            explicit_fallback=fallback_backend,
            capability_facade=facade,
        )
        if fallback:
            action = "fallback_backend"
            reason = f"Environment prerequisite missing; falling back to {fallback}."
        else:
            action = "block"
            reason = f"Environment prerequisite missing. {hint}"
    elif kind == ErrorKind.VERIFICATION_FAILED:
        action = "replan_required"
        reason = "Execution succeeded but verification failed; fix defects and re-verify."
    elif kind == ErrorKind.USER_ACTION_REQUIRED:
        action = "user_action_required"
        reason = f"User action required to unblock. {hint}"
    elif kind == ErrorKind.POLICY_BLOCKED:
        action = "block"
        reason = f"Blocked by Policy Gate; recovery bypass not allowed. {hint}"
    elif kind == ErrorKind.CAPABILITY_GAP:
        fallback = _resolve_fallback(
            capability_id=capability_id or operation_id,
            explicit_fallback=fallback_backend,
            capability_facade=facade,
        )
        if fallback:
            action = "fallback_backend"
            reason = f"Capability gated for this Inventor version; use fallback '{fallback}'. {hint}"
        else:
            action = "replan_required"
            reason = f"Capability gap for this Inventor version; agent resolution required. {hint}"
    else:
        action = "fail"
        reason = f"Fatal error; automatic retry not allowed. {hint}"

    decision = RecoveryDecision(
        decision=action,
        reason=reason,
        retry_count=count,
        max_retries=budget,
        fallback_backend=fallback,
        error_kind=kind.value,
    )
    _trace_decision(decision, trace_dir, run_id, step_id)
    return decision


__all__ = [
    "DEFAULT_MAX_RETRIES",
    "ErrorKind",
    "classify_error",
    "decide",
    "recovery_hint",
]
