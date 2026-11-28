"""Unified governance gate shared by search discovery mode and full mode.

Enforces ``INV_MCP_DISCOVERY`` visibility (``search`` vs ``full``),
``INV_MCP_APPROVAL`` authorization (``auto``, ``task``, ``server``, ``client``,
``elicit``, ``off``), side-effect classification from ``policy.py``,
active-document identity binding via ``document_identity.py``, and one-time
HMAC-signed call grants via ``approval.py``.
"""

from __future__ import annotations

import json
import logging
import secrets
import threading
import weakref
from contextlib import nullcontext
from typing import Any

from pydantic import BaseModel

try:
    from mcp.server.mcpserver.exceptions import ToolError
except ImportError:
    try:
        from mcp.server.fastmcp.exceptions import ToolError  # type: ignore[no-redef]
    except ImportError:
        class ToolError(RuntimeError):  # type: ignore[no-redef]
            """Fallback MCP tool execution error."""

try:
    from mcp.types import ClientCapabilities, ElicitationCapability
except ImportError:  # pragma: no cover
    ClientCapabilities = None  # type: ignore[assignment]
    ElicitationCapability = None  # type: ignore[assignment]

import policy
from approval import ApprovalError, ApprovalLedger
from artifact_access import ArtifactAccess
from discovery import ToolRegistry
from document_identity import DocumentIdentity, DocumentIdentityError, bind_document

logger = logging.getLogger("inventor_mcp.gate")

DISCOVERY_TOOLS: tuple[str, ...] = ("inv_search_tools", "inv_describe_tool", "inv_call_tool")

MODES: tuple[str, ...] = ("full", "search")
APPROVAL_MODES: tuple[str, ...] = ("auto", "task", "server", "client", "elicit", "off")
_EXTERNAL_APPROVAL_MODES: tuple[str, ...] = ("task", "client", "off")


class _Confirm(BaseModel):
    approve: bool


class ToolGate:
    """Governance proxy over ToolRegistry enforcing policy, identity, and approvals."""

    def __init__(
        self,
        registry: ToolRegistry,
        *,
        mode: str = "search",
        approval_mode: str = "auto",
        ledger: ApprovalLedger | None = None,
        artifact_access: ArtifactAccess | None = None,
    ) -> None:
        if mode not in MODES:
            raise ValueError(f"INV_MCP_DISCOVERY must be one of {'/'.join(MODES)}, got {mode!r}")
        if approval_mode not in APPROVAL_MODES:
            raise ValueError(
                f"INV_MCP_APPROVAL must be one of {'/'.join(APPROVAL_MODES)}, got {approval_mode!r}"
            )
        if mode == "search" and approval_mode == "client":
            raise ValueError(
                "Discovery mode cannot use client approval: clients only see generic entry points "
                "and cannot approve underlying tools individually."
            )

        self._registry = registry
        self.mode = mode
        if approval_mode == "auto":
            self.approval_mode = "task" if mode == "search" else "client"
        else:
            self.approval_mode = approval_mode
        self._ledger = ledger
        self._artifact_access = artifact_access
        self._internal_subject = secrets.token_hex(16)
        self._subjects: weakref.WeakKeyDictionary[Any, str] = weakref.WeakKeyDictionary()
        self._subjects_lock = threading.Lock()

    @property
    def registry(self) -> ToolRegistry:
        return self._registry

    @property
    def ledger(self) -> ApprovalLedger:
        if self._ledger is None:
            self._ledger = ApprovalLedger()
        return self._ledger

    def _subject(self, context: Any) -> str:
        """Bind approvals to the server-side MCP session rather than client-supplied IDs."""
        if context is None:
            return self._internal_subject
        try:
            session = context.session
            with self._subjects_lock:
                subject = self._subjects.get(session)
                if subject is None:
                    subject = secrets.token_hex(16)
                    self._subjects[session] = subject
                return subject
        except (AttributeError, TypeError, ValueError) as exc:
            raise ToolError(
                "Cannot bind approval to the current client session; execution denied."
            ) from exc

    # ------------------------------------------------------------------ Visibility

    def list_tools(self) -> list[str]:
        """Return tool names exposed at the MCP top level under the active mode."""
        if self.mode == "full":
            return [name for name in self._registry.names() if name not in DISCOVERY_TOOLS]
        return list(DISCOVERY_TOOLS)

    def _blocked_reason(self, name: str) -> str | None:
        if (
            self.approval_mode not in _EXTERNAL_APPROVAL_MODES
            and policy.needs_active_document_identity(name)
            and not policy.supports_document_identity(name)
        ):
            return (
                f"Blocked: {name} depends on multiple or unbound active Autodesk Inventor documents; "
                "server approval mode cannot verify single-document identity for this tool."
            )
        return None

    # ------------------------------------------------------------------ Discovery

    def search(
        self,
        query: str = "",
        category: str | None = None,
        limit: int = 10,
    ) -> dict[str, Any]:
        """Search registered tools and annotate each result with policy metadata."""
        payload = self._registry.search(query=query, category=category, limit=limit)
        for item in payload.get("tools", []):
            name = item["name"]
            effect, _ = policy.classify(name)
            item["effect"] = effect.value
            blocked = self._blocked_reason(name)
            item["available"] = blocked is None
            item["approval_required"] = (
                policy.requires_approval(effect)
                and self.approval_mode not in _EXTERNAL_APPROVAL_MODES
            )
            if (
                self.approval_mode not in _EXTERNAL_APPROVAL_MODES
                and policy.supports_document_identity(name)
            ):
                item["document_target_required"] = True
            if blocked:
                item["blocked_reason"] = blocked
        return payload

    def describe(self, tool_name: str) -> dict[str, Any]:
        """Describe a registered tool and attach policy, approval, and identity metadata."""
        payload = self._registry.describe(tool_name)
        if not payload.get("ok"):
            return payload

        tool_info = payload["tool"]
        effect, note = policy.classify(tool_name)
        tool_info["effect"] = effect.value
        tool_info["approval_required"] = (
            policy.requires_approval(effect)
            and self.approval_mode not in _EXTERNAL_APPROVAL_MODES
        )
        tool_info["approval_mode"] = self.approval_mode
        if (
            self.approval_mode not in _EXTERNAL_APPROVAL_MODES
            and policy.supports_document_identity(tool_name)
        ):
            tool_info["document_target_required"] = True
            tool_info["document_target_note"] = (
                "Provide saved document absolute 'path' (.ipt/.iam/.idw/.dwg) and "
                "Autodesk Inventor 'process_id' via inv_call_tool."
            )
        if note:
            tool_info["policy_note"] = note
        blocked = self._blocked_reason(tool_name)
        tool_info["available"] = blocked is None
        if blocked:
            tool_info["blocked_reason"] = blocked
        return payload

    # ------------------------------------------------------------------ Execution

    def _prepare_call(
        self,
        name: str,
        arguments: dict[str, Any] | None,
        document_target: dict[str, Any] | None,
    ) -> tuple[policy.Effect, str, DocumentIdentity | None, dict[str, Any]]:
        args = dict(arguments or {})
        effect, note = policy.classify(name, args)
        if effect is policy.Effect.UNKNOWN:
            raise ToolError(
                f"Tool {name} has no registered side-effect level; execution not allowed. "
                "Add classification in mcp-server/policy.py before enabling."
            )

        blocked = self._blocked_reason(name)
        if blocked:
            raise ToolError(blocked)

        identity: DocumentIdentity | None = None
        approval_arguments: dict[str, Any] = args

        if (
            document_target is not None
            and policy.needs_active_document_identity(name)
            and not policy.supports_document_identity(name)
        ):
            raise ToolError(
                f"{name} does not support single-document document_target verification."
            )

        if policy.supports_document_identity(name) and (
            self.approval_mode not in _EXTERNAL_APPROVAL_MODES or document_target is not None
        ):
            if not isinstance(document_target, dict) or set(document_target) != {"process_id", "path"}:
                raise ToolError(
                    "This operation requires document_target: saved Inventor document absolute "
                    "'path' (.ipt/.iam/.idw/.dwg) and Inventor 'process_id'."
                )
            try:
                identity = DocumentIdentity.create(
                    document_target["process_id"],
                    document_target["path"],
                )
            except DocumentIdentityError as exc:
                raise ToolError(str(exc)) from exc
            approval_arguments = {
                "arguments": args,
                "document_target": {
                    "process_id": identity.process_id,
                    "path": identity.path,
                },
            }

        return effect, note, identity, approval_arguments

    def _attach_artifacts(self, result: Any) -> Any:
        if self._artifact_access is not None and isinstance(result, dict):
            refs = self._artifact_access.publish(result)
            if refs:
                result = dict(result)
                result["artifact_refs"] = refs
        return result

    def call_tool(
        self,
        name: str,
        arguments: dict[str, Any] | None = None,
        *,
        context: Any = None,
        document_target: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Synchronously enforce policy, document identity, and server approval before dispatch."""
        args = dict(arguments or {})
        effect, _note, identity, approval_arguments = self._prepare_call(name, args, document_target)

        if policy.requires_approval(effect) and self.approval_mode not in _EXTERNAL_APPROVAL_MODES:
            subject = self._subject(context)
            if self.ledger.consume(name, approval_arguments, subject=subject) is None:
                raise ToolError(
                    allowed_reason(self.ledger, name, approval_arguments, effect, subject)
                )

        with bind_document(identity) if identity else nullcontext():
            result = self._registry.call(name, args)
        return self._attach_artifacts(result)

    async def call_tool_async(
        self,
        name: str,
        arguments: dict[str, Any] | None = None,
        *,
        context: Any = None,
        document_target: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Async variant supporting MCP client elicitation when approval_mode='elicit'."""
        args = dict(arguments or {})
        effect, note, identity, approval_arguments = self._prepare_call(name, args, document_target)

        if policy.requires_approval(effect) and self.approval_mode not in _EXTERNAL_APPROVAL_MODES:
            subject = self._subject(context)
            allowed = await self._authorize_async(
                name,
                approval_arguments,
                effect,
                note,
                context,
                subject,
            )
            if not allowed:
                raise ToolError(
                    allowed_reason(self.ledger, name, approval_arguments, effect, subject)
                )

        with bind_document(identity) if identity else nullcontext():
            result = self._registry.call(name, args)
        return self._attach_artifacts(result)

    async def _authorize_async(
        self,
        name: str,
        arguments: dict[str, Any],
        effect: policy.Effect,
        note: str,
        context: Any,
        subject: str,
    ) -> bool:
        if self.ledger.consume(name, arguments, subject=subject) is not None:
            return True
        if self.approval_mode == "elicit":
            return await self._confirm_via_client(name, arguments, effect, note, context)
        return False

    async def _confirm_via_client(
        self,
        name: str,
        arguments: dict[str, Any],
        effect: policy.Effect,
        note: str,
        context: Any,
    ) -> bool:
        """Request interactive user confirmation via MCP elicitation if supported."""
        if context is None or ClientCapabilities is None or ElicitationCapability is None:
            return False
        try:
            capabilities = context.session.check_client_capability(
                ClientCapabilities(elicitation=ElicitationCapability(form=None))
            )
        except Exception:
            return False
        if not capabilities:
            return False

        parameters = json.dumps(arguments, ensure_ascii=False, sort_keys=True, default=str)
        if len(parameters) > 4000:
            logger.warning("Approval arguments exceed elicitation display limit")
            return False

        target_list = policy.targets(arguments)
        message = (
            f"Autodesk Inventor MCP requests write operation approval.\n"
            f"Tool: {name}\nLevel: {effect.value}\nArguments: {parameters}"
            + (f"\nTargets: {', '.join(target_list)}" if target_list else "")
            + (f"\nNote: {note}" if note else "")
        )
        try:
            result = await context.elicit(message=message, schema=_Confirm)
        except Exception as exc:
            logger.warning("MCP elicitation failed: %s", exc)
            return False
        return result.action == "accept" and bool(result.data.approve)


def allowed_reason(
    ledger: ApprovalLedger,
    name: str,
    arguments: dict[str, Any],
    effect: policy.Effect,
    subject: str | None = None,
) -> str:
    """Return an actionable refusal explaining how to approve the pending call."""
    try:
        request = ledger.request(name, arguments, effect.value, subject=subject)
        request_id = request["id"]
        ttl = int(request["expires_at"] - request["created_at"])
        detail = f"Approval request {request_id} (valid for {ttl}s)"
    except ApprovalError as exc:
        return (
            f"Tool {name} requires manual approval, but the approval ledger is unavailable: {exc}"
        )
    return (
        f"Blocked: {name} is a {effect.value} operation and requires manual approval before execution.\n"
        f"{detail}\n"
        f"Approve request {request_id} via ApprovalLedger.approve('{request_id}') in the Inventor MCP "
        f"approval ledger, then retry with identical arguments; any change invalidates the approval."
    )
