"""Static integrity validator for inventor-automation-skill.

Runs without launching Autodesk Inventor or requiring pywin32 COM runtime.
Verifies:
1. Required skill files and the ``standards/SKILL.md`` STV submodule entry point exist.
2. SKILL.md YAML frontmatter declares ``name: inventor-automation-skill`` and ``description:``.
3. All Python files across ``scripts/``, ``mcp-server/``, and ``tests/`` parse cleanly via AST.
4. All JSON configuration and DRC profile pack files parse cleanly.
5. Zero CJK characters (``[\\u4e00-\\u9fff]``) appear anywhere in this skill's own source/docs
   (excluding the read-only ``standards/`` git submodule).
"""

from __future__ import annotations

import ast
import json
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]

REQUIRED_FILES = [
    "SKILL.md",
    "README.md",
    "requirements.txt",
    "install.ps1",
    # STV Mechanical Standard git submodule (v1.1.0+)
    "standards/SKILL.md",
    # Windows onboarding & auto-configuration helpers
    "scripts/setup.ps1",
    "scripts/configure_mcp.py",
    # Phase 0 core COM & diagnostics
    "scripts/inv_enums.py",
    "scripts/inv_connect.py",
    "scripts/inv_capability_probe.py",
    "scripts/inv_doctor.py",
    # Phase 1A execution core
    "scripts/core/__init__.py",
    "scripts/core/state.py",
    "scripts/core/trace.py",
    "scripts/core/verification.py",
    "scripts/core/capability.py",
    "scripts/core/recovery.py",
    "scripts/core/execution.py",
    # Phase 1A CAD-agnostic engineering intelligence
    "scripts/design_spec.py",
    "scripts/design_rule_profiles.py",
    "scripts/design_rule_check.py",
    "scripts/design_audit.py",
    "scripts/fastener_audit.py",
    "scripts/dfm_profiles.py",
    "scripts/dfm_review.py",
    "scripts/drive_sizing.py",
    "scripts/validate_skill.py",
    # Phase 1B-1a session, B-Rep reference, edge/face selection, and sketch quality
    "scripts/inv_session.py",
    "scripts/inv_entity_reference.py",
    "scripts/inv_edge_select.py",
    "scripts/inv_sketch_quality.py",
    # Phase 1B-1b 3D part modeling, ISO Metric holes/slots, and patterns/mirror
    "scripts/inv_part.py",
    "scripts/inv_hole_features.py",
    "scripts/inv_pattern.py",
    # Phase 1B-2a metrology, document properties/parameters, and material/appearance
    "scripts/inv_measure.py",
    "scripts/inv_document_data.py",
    "scripts/inv_appearance.py",
    # Phase 1B-2b export, visual review, and declarative spec-driven builder
    "scripts/inv_export.py",
    "scripts/inv_review.py",
    "scripts/inv_build_from_spec.py",
    # Phase 2A automated TCVN 2D drawing core
    "scripts/inv_drawing_spec.py",
    "scripts/inv_drawing.py",
    "scripts/inv_drawing_helpers.py",
    # Phase 2B GD&T, tolerance extraction, TCVN drawing package (MODIFY_BK), and 2D drawing QA/review
    "scripts/inv_gdt_annotation.py",
    "scripts/inv_tolerance_extract.py",
    "scripts/inv_drawing_package.py",
    "scripts/inv_drawing_review.py",
    # Phase 3A Assembly & Sheet Metal parity modules
    "scripts/inv_assembly.py",
    "scripts/inv_sheet_metal.py",
    # Phase 3B-1 Delivery/Pack-and-Go, Safe File Rename, and Weldment parity modules
    "scripts/inv_delivery.py",
    "scripts/inv_file_rename.py",
    "scripts/inv_weldment.py",
    # Phase 3B-2 Standard Mechanical Parts, Mesh Reference Import, and Kinematic Motion parity modules
    "scripts/inv_standard_parts.py",
    "scripts/inv_import_mesh_reference.py",
    "scripts/inv_motion.py",
    # Phase 1A MCP server & governance layer
    "mcp-server/discovery.py",
    "mcp-server/policy.py",
    "mcp-server/approval.py",
    "mcp-server/document_identity.py",
    "mcp-server/artifact_access.py",
    "mcp-server/gate.py",
    "mcp-server/server.py",
    # References & DRC profiles
    "references/inventor-api-matrix.md",
    "references/tcvn_mechanical.md",
    "references/company_template_vba_spec.md",
    "references/modeling_drafting_lessons.md",
    "references/clone_port_map.md",
    "profiles/drc/machined_bracket.json",
    "profiles/drc/sheet_metal_panel.json",
    "profiles/drc/drilling_panel.json",
    "profiles/drc/injection_shell.json",
    # Tests
    "tests/test_inv_phase0.py",
    "tests/test_inv_phase1a.py",
    "tests/test_inv_phase1b1a.py",
    "tests/test_inv_phase1b1b.py",
    "tests/test_inv_phase1b2a.py",
    "tests/test_inv_phase1b2b.py",
    "tests/test_inv_phase2a_drawing.py",
    "tests/test_inv_phase2b_gdt_package_review.py",
    "tests/test_inv_phase3a_assembly_sheetmetal.py",
    "tests/test_inv_phase3b1_delivery_rename_weldment.py",
    "tests/test_inv_phase3b2_standard_mesh_motion.py",
]

_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_IGNORED_PARTS = {".venv", ".git", "__pycache__", ".pytest_cache", "node_modules", "standards"}


def check_required_files(root: pathlib.Path = ROOT) -> None:
    """Verify every required skill file exists."""
    missing = [rel for rel in REQUIRED_FILES if not (root / rel).exists()]
    if missing:
        raise AssertionError("Missing required files: " + ", ".join(missing))


def check_skill_frontmatter(root: pathlib.Path = ROOT) -> None:
    """Verify SKILL.md starts with valid frontmatter for inventor-automation-skill."""
    text = (root / "SKILL.md").read_text(encoding="utf-8")
    if not text.startswith("---\n") and not text.startswith("---\r\n"):
        raise AssertionError("SKILL.md must start with YAML frontmatter")
    if "name: inventor-automation-skill" not in text:
        raise AssertionError("SKILL.md is missing 'name: inventor-automation-skill'")
    if "description:" not in text:
        raise AssertionError("SKILL.md is missing 'description:'")


def check_python_syntax(root: pathlib.Path = ROOT) -> int:
    """Parse all Python source files across scripts/, mcp-server/, and tests/."""
    targets = sorted(
        path
        for relative in ("scripts", "mcp-server", "tests")
        if (root / relative).is_dir()
        for path in (root / relative).rglob("*.py")
        if not _IGNORED_PARTS.intersection(path.relative_to(root).parts)
    )
    for path in targets:
        ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    return len(targets)


def check_json_files(root: pathlib.Path = ROOT) -> int:
    """Verify all JSON files under profiles/, .agents/, and .vscode/ parse cleanly."""
    targets = sorted(
        path
        for relative in ("profiles", ".agents", ".vscode")
        if (root / relative).is_dir()
        for path in (root / relative).rglob("*.json")
        if not _IGNORED_PARTS.intersection(path.relative_to(root).parts)
    )
    for path in targets:
        json.loads(path.read_text(encoding="utf-8"))
    return len(targets)


def check_english_only(root: pathlib.Path = ROOT) -> int:
    """Verify ZERO CJK characters appear in this skill's code, docs, profiles, or tests."""
    checked = 0
    offenders: list[str] = []
    scan_paths: list[pathlib.Path] = []
    if (root / "SKILL.md").is_file():
        scan_paths.append(root / "SKILL.md")
    for relative in ("scripts", "mcp-server", "references", "profiles", "tests"):
        base = root / relative
        if base.is_dir():
            for path in sorted(base.rglob("*")):
                if path.is_file() and not _IGNORED_PARTS.intersection(path.relative_to(root).parts):
                    if path.suffix.lower() in {".py", ".md", ".json", ".yaml", ".yml", ".txt"}:
                        scan_paths.append(path)

    for path in scan_paths:
        checked += 1
        text = path.read_text(encoding="utf-8")
        if _CJK_RE.search(text):
            offenders.append(str(path.relative_to(root)))

    if offenders:
        raise AssertionError(
            "Non-English CJK characters detected in: " + ", ".join(offenders)
        )
    return checked


def validate_all(root: pathlib.Path = ROOT) -> dict[str, int | bool]:
    """Run all static integrity checks and return summary counts."""
    check_required_files(root)
    check_skill_frontmatter(root)
    python_count = check_python_syntax(root)
    json_count = check_json_files(root)
    english_checked = check_english_only(root)
    return {
        "ok": True,
        "python_files": python_count,
        "json_files": json_count,
        "english_files_checked": english_checked,
    }


def main() -> int:
    try:
        summary = validate_all()
        print(
            f"Validation passed: required files complete, {summary['python_files']} Python files, "
            f"{summary['json_files']} JSON files, {summary['english_files_checked']} English-only files verified."
        )
        return 0
    except Exception as exc:
        print(f"Validation failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
