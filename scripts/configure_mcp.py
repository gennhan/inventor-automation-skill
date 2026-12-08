"""Automatic Skill linker and MCP client configurator for inventor-automation-skill.

Safely installs skill junctions and merges ``inventor-mcp`` into:
- Antigravity (``%USERPROFILE%\\.gemini\\antigravity\\mcp_config.json`` + ``skills/``)
- Claude Code (``%USERPROFILE%\\.claude.json`` + ``%USERPROFILE%\\.claude\\skills/``)
- Claude Desktop (``%APPDATA%\\Claude\\claude_desktop_config.json``)
- OpenAI Codex (``%USERPROFILE%\\.codex\\config.toml`` + ``%USERPROFILE%\\.agents\\skills/``)

All JSON/TOML writes use UTF-8 without BOM, preserve existing servers/settings,
create timestamped ``.bak`` backups before modifying existing files, and are
idempotent across repeated runs.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

SKILL_NAME = "inventor-automation-skill"
MCP_SERVER_NAME = "inventor-mcp"
SUPPORTED_CLIENTS = ("antigravity", "claude-code", "claude-desktop", "codex")


def _backup_file(path: Path) -> Path | None:
    """Create a backup copy before modifying an existing config file."""
    if not path.is_file():
        return None
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_path = path.with_name(f"{path.name}.{stamp}.bak")
    shutil.copy2(path, backup_path)
    return backup_path


def _build_mcp_entry(
    python_exe: Path,
    server_py: Path,
    workspace_dir: Path,
    discovery_mode: str = "search",
) -> dict[str, Any]:
    """Return the canonical stdio MCP server entry for JSON clients."""
    return {
        "command": str(python_exe),
        "args": ["-B", str(server_py)],
        "env": {
            "INV_MCP_DISCOVERY": discovery_mode,
            "INV_WORKSPACE_DIR": str(workspace_dir),
            "PYTHONUTF8": "1",
            "PYTHONUNBUFFERED": "1",
        },
    }


def _merge_json_mcp_config(
    config_path: Path,
    entry: dict[str, Any],
    *,
    server_name: str = MCP_SERVER_NAME,
) -> dict[str, Any]:
    """Merge ``mcpServers[server_name]`` into a JSON config file without BOM."""
    config_path.parent.mkdir(parents=True, exist_ok=True)
    backup_path: Path | None = None

    if config_path.is_file():
        raw = config_path.read_text(encoding="utf-8-sig").strip()
        if raw:
            data = json.loads(raw)
            if not isinstance(data, dict):
                raise ValueError(f"Expected JSON object in {config_path}")
        else:
            data = {}
        backup_path = _backup_file(config_path)
    else:
        data = {}

    mcp_servers = data.get("mcpServers")
    if mcp_servers is None:
        mcp_servers = {}
        data["mcpServers"] = mcp_servers
    elif not isinstance(mcp_servers, dict):
        raise ValueError(f"'mcpServers' in {config_path} is not a JSON object")

    mcp_servers[server_name] = entry
    config_path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return {
        "config_path": str(config_path),
        "backup_path": str(backup_path) if backup_path else None,
        "status": "configured",
    }


def _toml_escape(value: str) -> str:
    """Escape a Python string as a TOML basic string literal."""
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _render_codex_toml_block(
    python_exe: Path,
    server_py: Path,
    workspace_dir: Path,
    *,
    server_name: str = MCP_SERVER_NAME,
    discovery_mode: str = "search",
) -> str:
    """Render clean TOML sections for Codex ``config.toml``."""
    lines = [
        f"[mcp_servers.{server_name}]",
        f"command = {_toml_escape(str(python_exe))}",
        f'args = ["-B", {_toml_escape(str(server_py))}]',
        "",
        f"[mcp_servers.{server_name}.env]",
        f"INV_MCP_DISCOVERY = {_toml_escape(discovery_mode)}",
        f"INV_WORKSPACE_DIR = {_toml_escape(str(workspace_dir))}",
        'PYTHONUTF8 = "1"',
        'PYTHONUNBUFFERED = "1"',
    ]
    return "\n".join(lines) + "\n"


def _strip_toml_sections(text: str, section_headers: set[str]) -> str:
    """Remove specific top-level TOML table sections while preserving everything else."""
    out_lines: list[str] = []
    skipping = False
    header_re = re.compile(r"^\s*\[([^\]]+)\]\s*(?:#.*)?$")

    for line in text.splitlines(keepends=True):
        m = header_re.match(line)
        if m:
            section_name = m.group(1).strip()
            skipping = section_name in section_headers
            if skipping:
                continue
        if not skipping:
            out_lines.append(line)

    result = "".join(out_lines).rstrip()
    return (result + "\n") if result else ""


def _merge_codex_toml_config(
    config_path: Path,
    python_exe: Path,
    server_py: Path,
    workspace_dir: Path,
    *,
    server_name: str = MCP_SERVER_NAME,
    discovery_mode: str = "search",
) -> dict[str, Any]:
    """Upsert ``[mcp_servers.inventor-mcp]`` and its ``.env`` table in Codex ``config.toml``."""
    config_path.parent.mkdir(parents=True, exist_ok=True)
    backup_path: Path | None = None

    if config_path.is_file():
        existing = config_path.read_text(encoding="utf-8-sig")
        backup_path = _backup_file(config_path)
    else:
        existing = ""

    target_sections = {
        f"mcp_servers.{server_name}",
        f"mcp_servers.{server_name}.env",
        f'mcp_servers."{server_name}"',
        f'mcp_servers."{server_name}".env',
    }
    cleaned = _strip_toml_sections(existing, target_sections)
    block = _render_codex_toml_block(
        python_exe=python_exe,
        server_py=server_py,
        workspace_dir=workspace_dir,
        server_name=server_name,
        discovery_mode=discovery_mode,
    )

    if cleaned:
        updated = cleaned.rstrip() + "\n\n" + block
    else:
        updated = block

    config_path.write_text(updated, encoding="utf-8")
    return {
        "config_path": str(config_path),
        "backup_path": str(backup_path) if backup_path else None,
        "status": "configured",
    }


def _paths_same(a: Path, b: Path) -> bool:
    """Return True if two paths refer to the same directory."""
    try:
        return a.resolve() == b.resolve()
    except OSError:
        return os.path.normcase(os.path.abspath(str(a))) == os.path.normcase(os.path.abspath(str(b)))


def link_skill_directory(repo_root: Path, target_dir: Path) -> dict[str, Any]:
    """Link ``target_dir`` to ``repo_root`` via Windows junction (or symlink on POSIX).

    If ``target_dir`` already points to ``repo_root``, returns ``already_linked``.
    If ``target_dir`` is an existing real directory with different content, leaves it
    untouched and reports ``existing_directory`` to avoid data loss.
    """
    repo_resolved = repo_root.resolve()
    if target_dir.exists() or target_dir.is_symlink():
        if _paths_same(target_dir, repo_resolved):
            return {"skill_path": str(target_dir), "status": "already_linked"}
        return {
            "skill_path": str(target_dir),
            "status": "skipped_existing_directory",
            "note": "A separate directory already exists at this path; left untouched.",
        }

    target_dir.parent.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        try:
            import _winapi  # type: ignore[import-not-found]

            if hasattr(_winapi, "CreateJunction"):
                _winapi.CreateJunction(str(repo_resolved), str(target_dir))
                return {"skill_path": str(target_dir), "status": "linked"}
        except OSError as exc:
            raise RuntimeError(
                f"Failed to create directory junction '{target_dir}' -> '{repo_resolved}': {exc}"
            ) from exc

        proc = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(target_dir), str(repo_resolved)],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError(
                f"Failed to create directory junction '{target_dir}' -> '{repo_resolved}': "
                f"{proc.stderr.strip() or proc.stdout.strip()}"
            )
    else:
        os.symlink(repo_resolved, target_dir, target_is_directory=True)

    return {"skill_path": str(target_dir), "status": "linked"}


def detect_installed_clients(user_home: Path, appdata_dir: Path | None = None) -> list[str]:
    """Detect which AI clients appear to be installed on this machine."""
    detected: list[str] = []
    appdata = appdata_dir or Path(os.environ.get("APPDATA", str(user_home / "AppData" / "Roaming")))

    if (user_home / ".gemini" / "antigravity").exists():
        detected.append("antigravity")
    if (user_home / ".claude").exists() or (user_home / ".claude.json").exists() or shutil.which("claude"):
        detected.append("claude-code")
    if (appdata / "Claude").exists():
        detected.append("claude-desktop")
    if (user_home / ".codex").exists() or (user_home / ".agents").exists() or shutil.which("codex"):
        detected.append("codex")

    return detected


def configure_clients(
    repo_root: Path,
    workspace_dir: Path,
    clients: list[str],
    *,
    python_exe: Path | None = None,
    user_home: Path | None = None,
    appdata_dir: Path | None = None,
    discovery_mode: str = "search",
) -> dict[str, Any]:
    """Install skill junctions and merge MCP configurations for the requested clients."""
    repo_resolved = repo_root.resolve()
    py_exe = (python_exe or (repo_resolved / ".venv" / "Scripts" / "python.exe")).resolve()
    server_py = (repo_resolved / "mcp-server" / "server.py").resolve()
    ws_resolved = workspace_dir.expanduser().resolve()
    home = (user_home or Path.home()).resolve()
    appdata = (
        appdata_dir.resolve()
        if appdata_dir is not None
        else Path(os.environ.get("APPDATA", str(home / "AppData" / "Roaming"))).resolve()
    )

    normalized: list[str] = []
    for raw in clients:
        token = raw.strip().lower()
        if not token:
            continue
        if token == "all":
            normalized = list(SUPPORTED_CLIENTS)
            break
        if token == "auto":
            detected = detect_installed_clients(home, appdata)
            normalized = detected if detected else ["antigravity", "claude-code", "codex"]
            break
        if token == "claude":
            for c in ("claude-code", "claude-desktop"):
                if c not in normalized:
                    normalized.append(c)
            continue
        if token not in SUPPORTED_CLIENTS:
            raise ValueError(
                f"Unsupported client '{token}'. Supported: {', '.join(SUPPORTED_CLIENTS)}, claude, auto, all."
            )
        if token not in normalized:
            normalized.append(token)

    entry = _build_mcp_entry(py_exe, server_py, ws_resolved, discovery_mode=discovery_mode)
    results: dict[str, Any] = {}

    for client in normalized:
        if client == "antigravity":
            skill_res = link_skill_directory(
                repo_resolved,
                home / ".gemini" / "antigravity" / "skills" / SKILL_NAME,
            )
            mcp_res = _merge_json_mcp_config(
                home / ".gemini" / "antigravity" / "mcp_config.json",
                entry,
            )
            results[client] = {"skill": skill_res, "mcp": mcp_res}

        elif client == "claude-code":
            skill_res = link_skill_directory(
                repo_resolved,
                home / ".claude" / "skills" / SKILL_NAME,
            )
            mcp_res = _merge_json_mcp_config(
                home / ".claude.json",
                entry,
            )
            results[client] = {"skill": skill_res, "mcp": mcp_res}

        elif client == "claude-desktop":
            mcp_res = _merge_json_mcp_config(
                appdata / "Claude" / "claude_desktop_config.json",
                entry,
            )
            results[client] = {
                "skill": {
                    "skill_path": str(repo_resolved / "SKILL.md"),
                    "status": "attach_in_claude_project",
                },
                "mcp": mcp_res,
            }

        elif client == "codex":
            skill_res = link_skill_directory(
                repo_resolved,
                home / ".agents" / "skills" / SKILL_NAME,
            )
            mcp_res = _merge_codex_toml_config(
                home / ".codex" / "config.toml",
                py_exe,
                server_py,
                ws_resolved,
                discovery_mode=discovery_mode,
            )
            results[client] = {"skill": skill_res, "mcp": mcp_res}

    return {
        "ok": True,
        "repo_root": str(repo_resolved),
        "workspace_dir": str(ws_resolved),
        "python_exe": str(py_exe),
        "server_py": str(server_py),
        "clients": results,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Auto-configure inventor-automation-skill and inventor-mcp for Antigravity, Claude, and Codex."
    )
    parser.add_argument(
        "--repo-root",
        default=str(Path(__file__).resolve().parents[1]),
        help="Path to the inventor-automation-skill repository root.",
    )
    parser.add_argument(
        "--workspace-dir",
        default=str(Path.home() / "Documents" / "CAD-Workspace" / "Inventor"),
        help="CAD output workspace root outside the Git repository.",
    )
    parser.add_argument(
        "--clients",
        default="auto",
        help="Comma-separated list: auto, all, antigravity, claude-code, claude-desktop, claude, codex.",
    )
    parser.add_argument(
        "--python-exe",
        default="",
        help="Optional explicit path to .venv\\Scripts\\python.exe.",
    )
    parser.add_argument(
        "--discovery",
        default="search",
        choices=("search", "full"),
        help="INV_MCP_DISCOVERY mode (default: search).",
    )
    args = parser.parse_args(argv)

    client_list = [item.strip() for item in args.clients.split(",") if item.strip()]
    summary = configure_clients(
        repo_root=Path(args.repo_root),
        workspace_dir=Path(args.workspace_dir),
        clients=client_list,
        python_exe=Path(args.python_exe) if args.python_exe else None,
        discovery_mode=args.discovery,
    )
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
