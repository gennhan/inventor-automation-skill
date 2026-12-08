"""Unit tests for scripts/configure_mcp.py (Antigravity, Claude Code, Claude Desktop, Codex)."""

from __future__ import annotations

import json
import sys
import tomllib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import configure_mcp  # noqa: E402


def _make_fake_repo(tmp_path: Path) -> tuple[Path, Path, Path]:
    repo = tmp_path / "repo"
    (repo / "mcp-server").mkdir(parents=True)
    (repo / "mcp-server" / "server.py").write_text("# mock server\n", encoding="utf-8")
    (repo / "SKILL.md").write_text("---\nname: inventor-automation-skill\n---\n", encoding="utf-8")
    py_exe = repo / ".venv" / "Scripts" / "python.exe"
    py_exe.parent.mkdir(parents=True)
    py_exe.write_bytes(b"")
    ws = tmp_path / "CAD-Workspace" / "Inventor"
    ws.mkdir(parents=True)
    return repo, py_exe, ws


def test_configure_all_clients_preserves_existing_and_is_idempotent(tmp_path: Path) -> None:
    repo, py_exe, ws = _make_fake_repo(tmp_path)
    home = tmp_path / "home"
    appdata = tmp_path / "appdata"
    home.mkdir()
    appdata.mkdir()

    # Seed existing configs to verify non-destructive merge + backup creation
    ag_cfg = home / ".gemini" / "antigravity" / "mcp_config.json"
    ag_cfg.parent.mkdir(parents=True)
    ag_cfg.write_text(
        json.dumps({"mcpServers": {"other-server": {"command": "node", "args": ["a.js"]}}}),
        encoding="utf-8",
    )

    claude_cfg = home / ".claude.json"
    claude_cfg.write_text(
        json.dumps({"theme": "dark", "mcpServers": {"existing": {"command": "uvx"}}}),
        encoding="utf-8",
    )

    codex_cfg = home / ".codex" / "config.toml"
    codex_cfg.parent.mkdir(parents=True)
    codex_cfg.write_text(
        'model = "o3"\n\n'
        "[mcp_servers.other]\n"
        'command = "npx"\n'
        'args = ["-y", "other-mcp"]\n\n'
        "[mcp_servers.inventor-mcp]\n"
        'command = "old.exe"\n'
        'args = ["old.py"]\n\n'
        "[mcp_servers.inventor-mcp.env]\n"
        'INV_MCP_DISCOVERY = "full"\n',
        encoding="utf-8",
    )

    res = configure_mcp.configure_clients(
        repo_root=repo,
        workspace_dir=ws,
        clients=["all"],
        python_exe=py_exe,
        user_home=home,
        appdata_dir=appdata,
    )
    assert res["ok"] is True
    assert set(res["clients"].keys()) == {"antigravity", "claude-code", "claude-desktop", "codex"}

    # 1. Antigravity: existing server preserved, inventor-mcp added, backup created, no BOM
    ag_raw = ag_cfg.read_bytes()
    assert not ag_raw.startswith(b"\xef\xbb\xbf")
    ag_data = json.loads(ag_raw.decode("utf-8"))
    assert "other-server" in ag_data["mcpServers"]
    assert ag_data["mcpServers"]["inventor-mcp"]["command"] == str(py_exe.resolve())
    assert ag_data["mcpServers"]["inventor-mcp"]["env"]["INV_WORKSPACE_DIR"] == str(ws.resolve())
    assert res["clients"]["antigravity"]["mcp"]["backup_path"] is not None
    assert (home / ".gemini" / "antigravity" / "skills" / "inventor-automation-skill" / "SKILL.md").is_file()

    # 2. Claude Code: top-level keys & existing server preserved, skill linked
    claude_data = json.loads(claude_cfg.read_text(encoding="utf-8"))
    assert claude_data["theme"] == "dark"
    assert "existing" in claude_data["mcpServers"]
    assert "inventor-mcp" in claude_data["mcpServers"]
    assert (home / ".claude" / "skills" / "inventor-automation-skill" / "SKILL.md").is_file()

    # 3. Claude Desktop: created cleanly
    cd_cfg = appdata / "Claude" / "claude_desktop_config.json"
    cd_data = json.loads(cd_cfg.read_text(encoding="utf-8"))
    assert cd_data["mcpServers"]["inventor-mcp"]["env"]["INV_MCP_DISCOVERY"] == "search"

    # 4. Codex: valid TOML parsed via tomllib, old inventor-mcp replaced, other preserved, skill linked
    codex_parsed = tomllib.loads(codex_cfg.read_text(encoding="utf-8"))
    assert codex_parsed["model"] == "o3"
    assert codex_parsed["mcp_servers"]["other"]["command"] == "npx"
    inv_toml = codex_parsed["mcp_servers"]["inventor-mcp"]
    assert inv_toml["command"] == str(py_exe.resolve())
    assert inv_toml["args"] == ["-B", str((repo / "mcp-server" / "server.py").resolve())]
    assert inv_toml["env"]["INV_MCP_DISCOVERY"] == "search"
    assert inv_toml["env"]["INV_WORKSPACE_DIR"] == str(ws.resolve())
    assert (home / ".agents" / "skills" / "inventor-automation-skill" / "SKILL.md").is_file()

    # Re-run to verify idempotency (junction already_linked, TOML still valid with no duplicate tables)
    res2 = configure_mcp.configure_clients(
        repo_root=repo,
        workspace_dir=ws,
        clients=["all"],
        python_exe=py_exe,
        user_home=home,
        appdata_dir=appdata,
    )
    assert res2["clients"]["antigravity"]["skill"]["status"] == "already_linked"
    assert res2["clients"]["claude-code"]["skill"]["status"] == "already_linked"
    assert res2["clients"]["codex"]["skill"]["status"] == "already_linked"
    codex_parsed_2 = tomllib.loads(codex_cfg.read_text(encoding="utf-8"))
    assert codex_parsed_2["mcp_servers"]["inventor-mcp"]["command"] == str(py_exe.resolve())


def test_auto_detection_selects_present_clients_or_sensible_defaults(tmp_path: Path) -> None:
    repo, py_exe, ws = _make_fake_repo(tmp_path)
    home = tmp_path / "home"
    appdata = tmp_path / "appdata"
    home.mkdir()
    appdata.mkdir()

    # Create only Codex directory
    (home / ".codex").mkdir()
    detected = configure_mcp.detect_installed_clients(home, appdata)
    assert "codex" in detected

    res = configure_mcp.configure_clients(
        repo_root=repo,
        workspace_dir=ws,
        clients=["codex"],
        python_exe=py_exe,
        user_home=home,
        appdata_dir=appdata,
    )
    assert list(res["clients"].keys()) == ["codex"]


def test_configure_handles_spaces_and_vietnamese_user_paths(tmp_path: Path) -> None:
    """Ensure junction creation and JSON/TOML config work with spaces & Unicode usernames."""
    base = tmp_path / "Nguyen Van A (CAD)"
    base.mkdir()
    repo, py_exe, ws = _make_fake_repo(base)
    home = base / "Người Dùng"
    appdata = base / "App Data"
    home.mkdir()
    appdata.mkdir()

    res = configure_mcp.configure_clients(
        repo_root=repo,
        workspace_dir=ws,
        clients=["all"],
        python_exe=py_exe,
        user_home=home,
        appdata_dir=appdata,
    )
    assert res["ok"] is True
    assert (home / ".gemini" / "antigravity" / "skills" / "inventor-automation-skill" / "SKILL.md").is_file()
    assert (home / ".claude" / "skills" / "inventor-automation-skill" / "SKILL.md").is_file()
    assert (home / ".agents" / "skills" / "inventor-automation-skill" / "SKILL.md").is_file()

    codex_parsed = tomllib.loads((home / ".codex" / "config.toml").read_text(encoding="utf-8"))
    assert codex_parsed["mcp_servers"]["inventor-mcp"]["command"] == str(py_exe.resolve())
    assert codex_parsed["mcp_servers"]["inventor-mcp"]["env"]["INV_WORKSPACE_DIR"] == str(ws.resolve())

