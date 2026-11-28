"""Explicit binding and verification of an active Autodesk Inventor document target.

Binds an Inventor process ID and a normalized absolute path to a saved native
Inventor document (``.ipt``, ``.iam``, ``.idw``, ``.dwg``) in a ``ContextVar``
for the duration of an MCP tool execution. Callers performing active-document
writes should obtain the live PID and ``FullFileName`` inside the COM lock,
call ``verify_bound_document(pid, full_file_name)``, and immediately operate on
that verified document object.
"""

from __future__ import annotations

import contextvars
import os
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

NATIVE_INVENTOR_EXTENSIONS: frozenset[str] = frozenset({".ipt", ".iam", ".idw", ".dwg"})


class DocumentIdentityError(ValueError):
    """Raised when a document target is invalid, unbound, or mismatches the live document."""


def _normalize_path(value: object) -> str:
    if not isinstance(value, str) or not value or value != value.strip() or "\x00" in value:
        raise DocumentIdentityError("Document path must be a valid non-empty absolute path.")
    if any(character in value for character in ("*", "?")):
        raise DocumentIdentityError("Document path must not contain wildcards.")
    candidate = Path(value)
    if not candidate.is_absolute():
        raise DocumentIdentityError(
            "Document path must be an absolute path; unsaved documents cannot use identity verification."
        )
    if candidate.suffix.lower() not in NATIVE_INVENTOR_EXTENSIONS:
        raise DocumentIdentityError(
            "Target must be a saved native Autodesk Inventor document path (.ipt, .iam, .idw, .dwg)."
        )
    try:
        return os.path.normcase(str(candidate.resolve(strict=False)))
    except (OSError, RuntimeError, ValueError) as exc:
        raise DocumentIdentityError("Document path could not be normalized.") from exc


def _normalize_pid(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise DocumentIdentityError("Autodesk Inventor process ID must be a positive integer.")
    return value


@dataclass(frozen=True)
class DocumentIdentity:
    """Approved Autodesk Inventor process ID and normalized saved document path."""

    process_id: int
    path: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "process_id", _normalize_pid(self.process_id))
        object.__setattr__(self, "path", _normalize_path(self.path))

    @classmethod
    def create(cls, process_id: object, path: object) -> DocumentIdentity:
        return cls(process_id, path)  # type: ignore[arg-type]

    def verify(self, process_id: object, path: object) -> None:
        """Verify live process ID and active document path against the bound target."""
        if _normalize_pid(process_id) != self.process_id:
            raise DocumentIdentityError("Autodesk Inventor process ID does not match the approved target.")
        if _normalize_path(path) != self.path:
            raise DocumentIdentityError("Active Autodesk Inventor document does not match the approved target.")


_target: contextvars.ContextVar[DocumentIdentity | None] = contextvars.ContextVar(
    "inventor_approved_document_identity",
    default=None,
)


@contextmanager
def bind_document(identity: DocumentIdentity) -> Iterator[None]:
    """Bind an approved DocumentIdentity for the current call context."""
    if not isinstance(identity, DocumentIdentity):
        raise DocumentIdentityError("Missing valid approved DocumentIdentity.")
    token = _target.set(identity)
    try:
        yield
    finally:
        _target.reset(token)


def verify_bound_document(process_id: object, path: object) -> None:
    """Verify live process and path against the bound identity (fails closed if unbound)."""
    identity = _target.get()
    if identity is None:
        raise DocumentIdentityError("This call has no bound approved Autodesk Inventor document identity.")
    identity.verify(process_id, path)


def has_bound_document() -> bool:
    """Return True if the current call context has a bound DocumentIdentity."""
    return _target.get() is not None
