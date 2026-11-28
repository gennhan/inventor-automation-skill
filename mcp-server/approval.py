"""Local file-backed, HMAC-signed one-time approval ledger for write operations.

Only per-call one-time approvals are supported: each grant binds the exact tool
name, canonical SHA-256 argument digest, and session subject, with a bounded TTL.
Scoped wildcard grants are disabled so mutating CAD operations cannot implicitly
bypass review. Tool arguments such as ``approved=true`` have no effect.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import time
from contextlib import contextmanager
from functools import wraps
from pathlib import Path
from typing import Any

from policy import Effect, canonical_digest, classify, targets

DEFAULT_CALL_TTL_SECONDS = 15 * 60
MAX_APPROVAL_ARGUMENT_BYTES = 64 * 1024
MAX_APPROVAL_REQUEST_RECORDS = 1000
MAX_APPROVAL_GRANT_RECORDS = 1000

# 8-character lowercase hex ID prevents path traversal (e.g. "../")
_REQUEST_ID = re.compile(r"[0-9a-f]{8}")


def default_root() -> Path:
    """Return the local user-data directory for Inventor MCP approval records."""
    override = os.environ.get("INV_MCP_APPROVAL_DIR", "").strip()
    if override:
        return Path(override)
    base = os.environ.get("LOCALAPPDATA") or str(Path.home())
    return Path(base) / "InventorMCP" / "approvals"


class ApprovalError(RuntimeError):
    """Raised when an approval record is invalid, expired, tampered, or unavailable."""


def _locked(method):
    """Serialize ledger reads, checks, and updates across processes and threads."""

    @wraps(method)
    def wrapper(self, *args, **kwargs):
        with self._lock():
            return method(self, *args, **kwargs)

    return wrapper


class ApprovalLedger:
    """Cross-process locked local ledger for pending requests and signed call grants."""

    def __init__(self, root: Path | str | None = None) -> None:
        self.root = Path(root) if root is not None else default_root()
        self.requests_dir = self.root / "requests"
        self.grants_dir = self.root / "grants"
        for path in (self.root, self.requests_dir, self.grants_dir):
            path.mkdir(parents=True, exist_ok=True)

    @contextmanager
    def _lock(self):
        lock_file = self.root / ".lock"
        with lock_file.open("a+b") as handle:
            handle.seek(0, os.SEEK_END)
            if handle.tell() == 0:
                handle.write(b"\0")
                handle.flush()
            deadline = time.monotonic() + 10.0
            while True:
                try:
                    handle.seek(0)
                    if os.name == "nt":
                        import msvcrt

                        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    else:
                        import fcntl

                        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except OSError as exc:
                    if time.monotonic() >= deadline:
                        raise ApprovalError("Approval ledger lock timeout; execution denied.") from exc
                    time.sleep(0.01)
            try:
                yield
            finally:
                handle.seek(0)
                if os.name == "nt":
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)

    # ------------------------------------------------------------------ Signing

    def _secret(self) -> bytes:
        path = self.root / "secret.key"
        if not path.exists():
            path.write_bytes(secrets.token_bytes(32))
            try:
                path.chmod(0o600)
            except OSError:
                pass
        return path.read_bytes()

    def _sign(self, body: dict[str, Any]) -> str:
        payload = json.dumps(
            body,
            sort_keys=True,
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
        return hmac.new(self._secret(), payload, hashlib.sha256).hexdigest()

    # ------------------------------------------------------------------ Requests

    @_locked
    def request(
        self,
        tool: str,
        arguments: Any,
        effect: str,
        *,
        subject: str | None = None,
    ) -> dict[str, Any]:
        """Register a pending approval request, reusing an identical active request."""
        summary = json.dumps(arguments, ensure_ascii=False, sort_keys=True, default=str)
        if len(summary.encode("utf-8")) > MAX_APPROVAL_ARGUMENT_BYTES:
            raise ApprovalError("Operation arguments exceed approval display limit; execution denied.")

        digest = canonical_digest(tool, arguments)
        for existing in self.pending():
            if (
                existing["tool"] == tool
                and existing["digest"] == digest
                and existing.get("subject") == subject
            ):
                return existing

        if sum(1 for _ in self.requests_dir.glob("*.json")) >= MAX_APPROVAL_REQUEST_RECORDS:
            raise ApprovalError(
                "Approval request capacity limit reached; archive old records and retry."
            )

        request_id = None
        for _ in range(32):
            candidate = secrets.token_hex(4)
            if (
                not (self.requests_dir / f"{candidate}.json").exists()
                and not (self.grants_dir / f"{candidate}.json").exists()
            ):
                request_id = candidate
                break
        if request_id is None:
            raise ApprovalError("Unable to generate a unique approval request ID; request creation denied.")

        now = time.time()
        record = {
            "id": request_id,
            "kind": "call",
            "tool": tool,
            "subject": subject,
            "effect": effect,
            "digest": digest,
            "summary": summary,
            "targets": targets(arguments),
            "created_at": now,
            "expires_at": now + DEFAULT_CALL_TTL_SECONDS,
            "status": "pending",
        }
        self._write(self.requests_dir / f"{record['id']}.json", record)
        return record

    def pending(self) -> list[dict[str, Any]]:
        """Return unexpired pending approval requests."""
        now = time.time()
        items: list[dict[str, Any]] = []
        for path in sorted(self.requests_dir.glob("*.json")):
            record = self._read(path)
            if record.get("status") == "pending" and record.get("expires_at", 0) > now:
                items.append(record)
        return items

    def decisions(self, limit: int = 20) -> list[dict[str, Any]]:
        """Return recent approved or denied decisions ordered newest first."""
        items = [self._read(path) for path in self.requests_dir.glob("*.json")]
        decided = [item for item in items if item.get("status") in {"approved", "denied"}]
        decided.sort(key=lambda item: item.get("decided_at") or 0, reverse=True)
        return decided[:limit]

    # ------------------------------------------------------------------ Decisions

    def _request_path(self, request_id: str) -> Path:
        if not isinstance(request_id, str) or not _REQUEST_ID.fullmatch(request_id):
            raise ApprovalError(f"Invalid request ID: {request_id!r}")
        return self.requests_dir / f"{request_id}.json"

    def request_record(self, request_id: str) -> dict[str, Any]:
        """Read a single request record by validated ID."""
        return self._read(self._request_path(request_id))

    @_locked
    def approve(
        self,
        request_id: str,
        ttl_seconds: int | None = None,
        *,
        expected_record: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Approve a pending request and issue a signed one-time call grant."""
        record = self.request_record(request_id)
        if expected_record is not None and record != expected_record:
            raise ApprovalError(f"Request {request_id} changed after display; approval denied.")
        try:
            displayed_arguments = json.loads(record["summary"])
            matches_display = (
                record["digest"] == canonical_digest(record["tool"], displayed_arguments)
                and record.get("targets", []) == targets(displayed_arguments)
            )
        except (KeyError, TypeError, ValueError):
            matches_display = False
        if not matches_display:
            raise ApprovalError(
                f"Request {request_id} argument digest does not match execution payload; approval denied."
            )

        # Unwrap document_target envelope if present when re-verifying policy effect
        policy_args = (
            displayed_arguments.get("arguments")
            if isinstance(displayed_arguments, dict)
            and set(displayed_arguments.keys()) == {"arguments", "document_target"}
            else displayed_arguments
        )
        effect, _ = classify(record["tool"], policy_args)
        if effect not in (Effect.WRITE, Effect.DESTRUCTIVE) or record.get("effect") != effect.value:
            raise ApprovalError(
                f"Request {request_id} side-effect level does not match current policy; approval denied."
            )
        if record.get("status") != "pending":
            raise ApprovalError(
                f"Request {request_id} has status {record.get('status')} and cannot be approved."
            )
        if record.get("expires_at", 0) <= time.time():
            raise ApprovalError(
                f"Request {request_id} has expired; call the tool again to create a new request."
            )
        if sum(1 for _ in self.grants_dir.glob("*.json")) >= MAX_APPROVAL_GRANT_RECORDS:
            raise ApprovalError(
                "Approval grant capacity limit reached; archive old records and retry."
            )

        record.update({"status": "approved", "decided_at": time.time()})
        self._write(self.requests_dir / f"{request_id}.json", record)

        body = {
            "kind": "call",
            "id": request_id,
            "tool": record["tool"],
            "subject": record.get("subject"),
            "digest": record["digest"],
            "targets": record.get("targets", []),
            "expires_at": time.time() + (ttl_seconds or DEFAULT_CALL_TTL_SECONDS),
            "max_uses": 1,
            "used": 0,
        }
        return self._issue(body)

    @_locked
    def deny(self, request_id: str) -> dict[str, Any]:
        """Deny a pending request."""
        record = self.request_record(request_id)
        if record.get("status") != "pending":
            raise ApprovalError(
                f"Request {request_id} has status {record.get('status')} and cannot be denied."
            )
        record.update({"status": "denied", "decided_at": time.time()})
        return self._write(self.requests_dir / f"{request_id}.json", record)

    @_locked
    def grant_scope(
        self,
        tools: list[str],
        paths: list[str],
        ttl_seconds: int | None = None,
        max_uses: int | None = None,
    ) -> dict[str, Any]:
        """Scoped grants are disabled by security policy."""
        raise ApprovalError("Scoped grants are disabled; review and approve each call individually.")

    # ------------------------------------------------------------------ Verification

    @_locked
    def consume(
        self,
        tool: str,
        arguments: Any,
        *,
        subject: str | None = None,
    ) -> dict[str, Any] | None:
        """Find and consume a valid one-time grant matching tool, digest, and subject."""
        digest = canonical_digest(tool, arguments)
        for grant in self._grants():
            if (
                grant["kind"] != "call"
                or grant["tool"] != tool
                or grant["digest"] != digest
                or grant.get("subject") != subject
            ):
                continue
            self._consume(grant)
            return grant
        return None

    def _grants(self) -> list[dict[str, Any]]:
        now = time.time()
        valid: list[dict[str, Any]] = []
        for path in sorted(self.grants_dir.glob("*.json")):
            grant = self._read(path)
            if grant.get("expires_at", 0) <= now:
                continue
            if grant.get("max_uses") is not None and grant.get("used", 0) >= grant["max_uses"]:
                continue
            if not hmac.compare_digest(self._sign(_unsigned(grant)), grant.get("signature", "")):
                continue
            valid.append(grant)
        return valid

    def _consume(self, grant: dict[str, Any]) -> None:
        grant["used"] = grant.get("used", 0) + 1
        grant["used_at"] = time.time()
        self._write(self.grants_dir / f"{grant['id']}.json", self._sign_record(grant))

    # ------------------------------------------------------------------ Storage

    def _issue(self, body: dict[str, Any]) -> dict[str, Any]:
        record = self._sign_record(body)
        self._write(self.grants_dir / f"{body['id']}.json", record)
        return record

    def _sign_record(self, body: dict[str, Any]) -> dict[str, Any]:
        record = dict(body)
        record["signature"] = self._sign(_unsigned(record))
        return record

    @staticmethod
    def _write(path: Path, record: dict[str, Any]) -> dict[str, Any]:
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)
        return record

    @staticmethod
    def _read(path: Path) -> dict[str, Any]:
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError as exc:
            raise ApprovalError(f"Approval record not found: {path.name}") from exc
        except json.JSONDecodeError as exc:
            raise ApprovalError(f"Corrupted approval record: {path.name}") from exc


def _unsigned(record: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in record.items() if key != "signature"}
