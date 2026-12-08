"""Workspace-confined read-only artifact publisher and hash-verified reader for Inventor MCP.

Publishes explicit tool output files strictly inside ``CAD-Workspace\\Inventor``
(configurable via ``INV_WORKSPACE_DIR`` or ``INV_CAD_WORKSPACE``) under opaque
IDs, records SHA-256 checksums in a local ledger, and verifies integrity on read
using a single file handle to prevent path-swap TOCTOU races.
"""

from __future__ import annotations

import hashlib
import json
import mimetypes
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

_LEGACY_WORKSPACE_ROOT = Path(r"D:\Antigravity\CAD-CAM-CAE\CAD-Workspace\Inventor")
DEFAULT_WORKSPACE_ROOT = (
    _LEGACY_WORKSPACE_ROOT
    if _LEGACY_WORKSPACE_ROOT.exists()
    else (Path.home() / "Documents" / "CAD-Workspace" / "Inventor")
)

INVENTOR_DELIVERY_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".ipt",
        ".iam",
        ".idw",
        ".dwg",
        ".step",
        ".stp",
        ".iges",
        ".igs",
        ".sat",
        ".x_t",
        ".x_b",
        ".jt",
        ".pdf",
        ".png",
        ".bmp",
        ".jpg",
        ".jpeg",
        ".webp",
        ".svg",
        ".dxf",
        ".stl",
        ".obj",
        ".csv",
        ".json",
        ".md",
    }
)

_ID_PATTERN = re.compile(r"^(inv-[0-9a-f]{32})-([0-9]{1,5})$")
MAX_INLINE = 8 * 1024 * 1024

_OUTPUT_PATH_KEYS = frozenset(
    {
        "output_path",
        "outputPath",
        "report_path",
        "reportPath",
        "summary_path",
        "summaryPath",
        "pdf_path",
        "drawing_path",
        "step_path",
        "stl_path",
        "iges_path",
        "sat_path",
        "obj_path",
        "ipt_path",
        "png_path",
    }
)
_OUTPUT_CONTAINER_KEYS = frozenset({"outputs", "artifacts", "previews", "preview_paths"})


def default_workspace_root() -> Path:
    """Resolve the allowed CAD workspace root from env overrides or default path."""
    for env_key in ("INV_CAD_WORKSPACE", "INV_WORKSPACE_DIR"):
        raw = os.environ.get(env_key, "").strip()
        if raw:
            return Path(raw).expanduser().resolve()
    return DEFAULT_WORKSPACE_ROOT.resolve()


def default_queue_dir(workspace_root: Path | None = None) -> Path:
    """Resolve the ledger directory for MCP artifact records."""
    raw = os.environ.get("INV_MCP_ARTIFACT_QUEUE_DIR", "").strip()
    if raw:
        return Path(raw).expanduser().resolve()
    root = (workspace_root or default_workspace_root()).resolve()
    return root / ".mcp_artifacts"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _ledger_path(queue_dir: Path, run_id: str) -> Path:
    ledgers_dir = queue_dir / "ledgers"
    ledgers_dir.mkdir(parents=True, exist_ok=True)
    return ledgers_dir / f"{run_id}.ledger.json"


class ArtifactAccess:
    """Opaque-ID artifact publisher and bounded SHA-256 verified reader."""

    def __init__(
        self,
        root: str | Path | None = None,
        queue_dir: str | Path | None = None,
    ) -> None:
        self.root = (Path(root).expanduser().resolve() if root is not None else default_workspace_root())
        self.queue_dir = (
            Path(queue_dir).expanduser().resolve()
            if queue_dir is not None
            else default_queue_dir(self.root)
        )

    def _inside(self, path: str | Path) -> Path:
        """Ensure path resolves to an existing regular file strictly inside self.root."""
        resolved = Path(path).expanduser().resolve()
        if not resolved.is_relative_to(self.root) or not resolved.is_file():
            raise ValueError(
                "Artifact path is outside the allowed Inventor CAD workspace or file was not found."
            )
        if resolved.suffix.lower() not in INVENTOR_DELIVERY_EXTENSIONS:
            raise ValueError(f"Unsupported Inventor artifact extension: '{resolved.suffix}'.")
        return resolved

    def publish(self, payload: Any) -> list[dict[str, Any]]:
        """Register explicit output files from a tool result and return opaque artifact refs."""
        candidates: list[str] = []

        def walk(value: Any, in_output_container: bool = False) -> None:
            if isinstance(value, dict):
                for key, item in value.items():
                    if key in _OUTPUT_PATH_KEYS or (in_output_container and key == "path"):
                        if isinstance(item, str) and item.strip():
                            candidates.append(item.strip())
                    else:
                        walk(item, in_output_container or key in _OUTPUT_CONTAINER_KEYS)
            elif isinstance(value, list):
                for item in value:
                    walk(item, in_output_container)
            elif in_output_container and isinstance(value, str) and value.strip():
                candidates.append(value.strip())

        walk(payload)

        paths: list[Path] = []
        for candidate in candidates:
            try:
                resolved = self._inside(candidate)
                if resolved not in paths:
                    paths.append(resolved)
            except (OSError, ValueError):
                continue

        if not paths:
            return []

        run_id = "inv-" + uuid4().hex
        artifacts: list[dict[str, Any]] = []
        for path in paths:
            stat = path.stat()
            artifacts.append(
                {
                    "path": str(path),
                    "name": path.name,
                    "extension": path.suffix.lower(),
                    "sizeBytes": stat.st_size,
                    "sha256": _sha256_file(path),
                    "producedThisRun": True,
                }
            )

        ledger = {
            "schemaVersion": "1.0",
            "runId": run_id,
            "generatedAt": _now_iso(),
            "workspaceRoot": str(self.root),
            "artifacts": artifacts,
        }
        ledger_file = _ledger_path(self.queue_dir, run_id)
        tmp_file = ledger_file.with_suffix(".tmp")
        tmp_file.write_text(json.dumps(ledger, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp_file, ledger_file)

        refs: list[dict[str, Any]] = []
        for index, item in enumerate(artifacts):
            artifact_id = f"{run_id}-{index}"
            refs.append(
                {
                    "artifact_id": artifact_id,
                    "uri": f"inv-artifact://delivery/{artifact_id}",
                    "name": item["name"],
                    "size_bytes": item["sizeBytes"],
                    "sha256": item["sha256"],
                    "mime_type": mimetypes.guess_type(item["path"])[0] or "application/octet-stream",
                }
            )
        return refs

    def read(
        self,
        artifact_id: str,
        offset: int = 0,
        max_bytes: int = MAX_INLINE,
    ) -> tuple[Path, bytes, dict[str, Any]]:
        """Read a bounded byte slice from a published artifact after verifying SHA-256."""
        match = _ID_PATTERN.fullmatch(str(artifact_id))
        if not match or offset < 0 or not 1 <= max_bytes <= MAX_INLINE:
            raise ValueError("Invalid artifact ID or read range.")

        ledger_file = _ledger_path(self.queue_dir, match.group(1))
        if not ledger_file.is_file():
            raise ValueError("Artifact ledger not found.")
        ledger = json.loads(ledger_file.read_text(encoding="utf-8"))
        items = ledger.get("artifacts") or []
        index = int(match.group(2))
        if index >= len(items):
            raise ValueError("Artifact ID not found.")

        record = items[index]
        path = self._inside(record["path"])

        # Hash and read from the exact same open handle to avoid TOCTOU races
        with path.open("rb") as stream:
            digest = hashlib.sha256()
            size = 0
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                size += len(chunk)
                digest.update(chunk)
            if digest.hexdigest() != record["sha256"] or size != record["sizeBytes"]:
                raise ValueError("Artifact content has changed since publication; re-run delivery review.")
            if offset > size:
                raise ValueError("Read offset exceeds artifact size.")
            stream.seek(offset)
            data = stream.read(max_bytes)

        meta = {
            "sha256": record["sha256"],
            "total_bytes": size,
            "offset": offset,
            "next_offset": offset + len(data) if offset + len(data) < size else None,
        }
        return path, data, meta
