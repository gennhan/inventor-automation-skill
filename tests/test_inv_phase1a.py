"""Phase 1A unit tests for MCP governance, execution core, Inventor recovery, and engineering tools.

All tests run deterministically offline without requiring a live Inventor process.
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
MCP_DIR = REPO_ROOT / "mcp-server"

for _p in (str(SCRIPTS_DIR), str(MCP_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import approval  # noqa: E402
import artifact_access  # noqa: E402
import design_audit  # noqa: E402
import design_rule_check  # noqa: E402
import design_rule_profiles  # noqa: E402
import design_spec  # noqa: E402
import dfm_profiles  # noqa: E402
import dfm_review  # noqa: E402
import document_identity  # noqa: E402
import drive_sizing  # noqa: E402
import gate  # noqa: E402
import policy  # noqa: E402
import server as mcp_server  # noqa: E402
import validate_skill  # noqa: E402
from core import (  # noqa: E402
    ErrorKind,
    InvalidStateTransition,
    RunContext,
    RunStatus,
    StepRecord,
    StepStatus,
    VerificationStatus,
    classify_error,
    decide,
    execute_with_core,
    normalize_tool_payload,
    read_events,
    recovery_hint,
    verify,
)


# ---------------------------------------------------------------------------
# 1. MCP Governance Layer Tests (policy, document_identity, approval, artifact_access, gate)
# ---------------------------------------------------------------------------


def test_policy_classifies_all_registered_tools_and_fails_closed() -> None:
    for tool_name in mcp_server.registry.names():
        effect, _ = policy.classify(tool_name)
        assert effect is not policy.Effect.UNKNOWN, f"{tool_name} missing from policy.py"

    unknown_effect, reason = policy.classify("inv_unregistered_tool")
    assert unknown_effect is policy.Effect.UNKNOWN
    assert "denied" in reason.lower()

    # Conditional write escalation
    assert policy.classify("inv_doctor", {"allow_launch": False})[0] is policy.Effect.READ
    assert policy.classify("inv_doctor", {"allow_launch": True})[0] is policy.Effect.WRITE
    assert policy.classify("inv_dfm_review", {"document": {}})[0] is policy.Effect.READ
    assert (
        policy.classify("inv_dfm_review", {"document": {}, "output_path": "reports/dfm.json"})[0]
        is policy.Effect.WRITE
    )
    assert policy.classify("inv_capture_view_png")[0] is policy.Effect.WRITE
    assert policy.classify("inv_delete_feature")[0] is policy.Effect.DESTRUCTIVE
    assert policy.classify("inv_pack_and_go")[0] is policy.Effect.DESTRUCTIVE
    assert policy.requires_approval(policy.Effect.READ) is False
    assert policy.requires_approval(policy.Effect.WRITE) is True
    assert policy.requires_approval(policy.Effect.DESTRUCTIVE) is True

    # Path target extraction & canonical digest determinism
    extracted = policy.targets({"output_path": "out/a.png", "nested": {"target_file": "b.ipt"}})
    assert extracted == ["out/a.png", "b.ipt"]
    d1 = policy.canonical_digest("inv_dfm_review", {"b": 2, "a": 1})
    d2 = policy.canonical_digest("inv_dfm_review", {"a": 1, "b": 2})
    assert d1 == d2
    assert d1 != policy.canonical_digest("inv_dfm_review", {"a": 1, "b": 3})


def test_document_identity_inventor_extensions_and_context_binding(tmp_path: Path) -> None:
    ipt = tmp_path / "Bracket.ipt"
    iam = tmp_path / "Assembly.iam"
    idw = tmp_path / "Drawing.idw"
    dwg = tmp_path / "Drawing.dwg"
    for p in (ipt, iam, idw, dwg):
        ident = document_identity.DocumentIdentity.create(4242, str(p))
        assert ident.process_id == 4242

    # SolidWorks extensions and relative paths must be rejected
    with pytest.raises(document_identity.DocumentIdentityError):
        document_identity.DocumentIdentity.create(4242, str(tmp_path / "Legacy.sldprt"))
    with pytest.raises(document_identity.DocumentIdentityError):
        document_identity.DocumentIdentity.create(4242, "relative/Bracket.ipt")
    with pytest.raises(document_identity.DocumentIdentityError):
        document_identity.DocumentIdentity.create(0, str(ipt))

    # ContextVar binding & verification
    assert document_identity.has_bound_document() is False
    with pytest.raises(document_identity.DocumentIdentityError):
        document_identity.verify_bound_document(4242, str(ipt))

    bound = document_identity.DocumentIdentity.create(4242, str(ipt))
    with document_identity.bind_document(bound):
        assert document_identity.has_bound_document() is True
        document_identity.verify_bound_document(4242, str(ipt))
        with pytest.raises(document_identity.DocumentIdentityError):
            document_identity.verify_bound_document(9999, str(ipt))
        with pytest.raises(document_identity.DocumentIdentityError):
            document_identity.verify_bound_document(4242, str(iam))
    assert document_identity.has_bound_document() is False


def test_approval_ledger_one_time_grant_and_tamper_protection(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("INV_MCP_APPROVAL_DIR", str(tmp_path / "env_approvals"))
    assert approval.default_root() == tmp_path / "env_approvals"

    ledger = approval.ApprovalLedger(tmp_path / "approvals")
    args = {"output_path": "captures/view.png", "width": 800, "height": 600}
    req = ledger.request("inv_capture_view_png", args, "write", subject="sess-1")
    req_dup = ledger.request("inv_capture_view_png", args, "write", subject="sess-1")
    assert req_dup["id"] == req["id"]
    assert len(ledger.pending()) == 1

    # Scoped grants are disabled
    with pytest.raises(approval.ApprovalError):
        ledger.grant_scope(["inv_capture_view_png"], [str(tmp_path)])

    # Approve and consume once
    grant = ledger.approve(req["id"])
    assert grant["max_uses"] == 1

    # Wrong subject or changed argument must not match
    assert ledger.consume("inv_capture_view_png", args, subject="sess-2") is None
    assert (
        ledger.consume(
            "inv_capture_view_png",
            {"output_path": "captures/other.png", "width": 800, "height": 600},
            subject="sess-1",
        )
        is None
    )

    # Matching call consumes the one-time grant
    consumed = ledger.consume("inv_capture_view_png", args, subject="sess-1")
    assert consumed is not None
    assert ledger.consume("inv_capture_view_png", args, subject="sess-1") is None


def test_artifact_access_workspace_boundary_and_integrity(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws = tmp_path / "CAD-Workspace" / "Inventor"
    ws.mkdir(parents=True)
    monkeypatch.setenv("INV_WORKSPACE_DIR", str(ws))
    assert artifact_access.default_workspace_root() == ws.resolve()

    png_file = ws / "captures" / "iso.png"
    png_file.parent.mkdir(parents=True)
    png_bytes = b"\x89PNG\r\n\x1a\nINVENTOR_MOCK_IMAGE"
    png_file.write_bytes(png_bytes)

    outside_file = tmp_path / "outside.png"
    outside_file.write_bytes(b"outside")

    access = artifact_access.ArtifactAccess(root=ws, queue_dir=ws / ".mcp_artifacts")
    refs = access.publish({"output_path": str(png_file), "other": str(outside_file)})
    assert len(refs) == 1
    ref = refs[0]
    assert ref["artifact_id"].startswith("inv-")
    assert ref["uri"].startswith("inv-artifact://delivery/")
    assert ref["sha256"] == hashlib.sha256(png_bytes).hexdigest()

    # Bounded readback succeeds
    path, chunk, meta = access.read(ref["artifact_id"], offset=0, max_bytes=8)
    assert path == png_file.resolve()
    assert chunk == png_bytes[:8]
    assert meta["next_offset"] == 8

    # Tampering after publish is rejected
    png_file.write_bytes(b"TAMPERED")
    with pytest.raises(ValueError, match="changed"):
        access.read(ref["artifact_id"])


def test_tool_gate_modes_policy_identity_and_server_approval(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises(ValueError):
        gate.ToolGate(mcp_server.registry, mode="search", approval_mode="client")

    ws = tmp_path / "CAD-Workspace" / "Inventor"
    ws.mkdir(parents=True)
    monkeypatch.setenv("INV_WORKSPACE_DIR", str(ws))

    saved_calls: list[str] = []

    class FakeView:
        def SaveAsBitmap(self, path: str, width: int, height: int) -> None:
            saved_calls.append(path)
            Path(path).write_bytes(b"\x89PNG\r\n\x1a\nOK")

    fake_app = SimpleNamespace(ActiveView=FakeView())
    monkeypatch.setattr(mcp_server, "connect_inventor", lambda allow_launch=False: fake_app)

    ledger = approval.ApprovalLedger(tmp_path / "gate_approvals")
    access = artifact_access.ArtifactAccess(root=ws, queue_dir=ws / ".mcp_artifacts")
    tg = gate.ToolGate(
        mcp_server.registry,
        mode="search",
        approval_mode="server",
        ledger=ledger,
        artifact_access=access,
    )

    assert tg.list_tools() == ["inv_search_tools", "inv_describe_tool", "inv_call_tool"]
    desc = tg.describe("inv_capture_view_png")
    assert desc["ok"] is True
    assert desc["tool"]["effect"] == "write"
    assert desc["tool"]["approval_required"] is True
    assert desc["tool"]["document_target_required"] is True

    # Missing document_target fails in server approval mode
    with pytest.raises(gate.ToolError, match="document_target"):
        tg.call_tool("inv_capture_view_png", {"output_path": "captures/g.png"})

    doc_target = {"process_id": 1234, "path": str(ws / "Bracket.ipt")}
    # Unapproved write creates a pending request and blocks
    with pytest.raises(gate.ToolError, match="Approval request"):
        tg.call_tool(
            "inv_capture_view_png",
            {"output_path": "captures/g.png"},
            document_target=doc_target,
        )

    pending = ledger.pending()
    assert len(pending) == 1
    ledger.approve(pending[0]["id"])

    # Identical retry now succeeds and publishes artifact_refs
    result = tg.call_tool(
        "inv_capture_view_png",
        {"output_path": "captures/g.png"},
        document_target=doc_target,
    )
    assert result["ok"] is True
    assert len(saved_calls) == 1
    assert "artifact_refs" in result
    assert len(result["artifact_refs"]) == 1


# ---------------------------------------------------------------------------
# 2. scripts/core Execution, Verification, and Inventor Recovery Tests
# ---------------------------------------------------------------------------


def test_core_state_verification_and_execution_pipeline(tmp_path: Path) -> None:
    run = RunContext(run_id="run-1")
    run.transition(RunStatus.RUNNING)
    run.transition(RunStatus.FAILED)
    with pytest.raises(InvalidStateTransition):
        run.transition(RunStatus.COMPLETED)

    step = StepRecord(step_id="s1")
    step.transition(StepStatus.RUNNING)
    step.transition(StepStatus.BLOCKED)
    with pytest.raises(InvalidStateTransition):
        step.transition(StepStatus.SUCCESS)

    # Missing reviewer fails closed to BLOCKED
    verdict_missing = verify()
    assert verdict_missing.status == VerificationStatus.BLOCKED

    # Non-blocking severity downgrades fail -> WARN
    verdict_warn = verify(
        reviewer_result={"status": "pass", "checks": [{"id": "c1", "status": "fail", "severity": "info"}]}
    )
    assert verdict_warn.status == VerificationStatus.WARN

    # normalize_tool_payload prevents masking rebuild_ok=False as success
    normalized = normalize_tool_payload({"ok": True, "rebuild_ok": False})
    assert normalized["success"] is False
    assert "rebuild_ok" in normalized["failed_fields"]

    # Full execute_with_core + trace emission
    trace_dir = tmp_path / "trace_queue"
    assessment = execute_with_core(
        handler=lambda _: {"ok": True, "message": "built", "api_key": "secret123"},
        run_id="run_core_1",
        tool_name="inv_test_op",
        requires_review=True,
        reviewer=lambda: {"status": "pass", "checks": [{"id": "geo", "status": "pass"}]},
        trace_dir=trace_dir,
    )
    assert assessment.run_context.status == RunStatus.COMPLETED
    assert assessment.verification_result is not None
    assert assessment.verification_result.status == VerificationStatus.PASS
    events = read_events(trace_dir, "run_core_1")
    assert any(ev["type"] == "run.completed" for ev in events)


def test_core_recovery_inventor_com_error_classification() -> None:
    # 1. MK_E_UNAVAILABLE / UAC ROT mismatch -> USER_ACTION_REQUIRED
    d_mk = decide(message="(-2147221021, 'Operation unavailable') MK_E_UNAVAILABLE")
    assert d_mk is not None
    assert d_mk.error_kind == ErrorKind.USER_ACTION_REQUIRED.value
    assert d_mk.decision == "user_action_required"
    assert "uac" in d_mk.reason.lower()

    # 2. CoInitialize / CO_E_NOTINITIALIZED -> ENVIRONMENT_MISSING
    d_co = decide(message="(-2147221008, 'CoInitialize has not been called')")
    assert d_co is not None
    assert d_co.error_kind == ErrorKind.ENVIRONMENT_MISSING.value
    assert d_co.decision == "block"
    assert "coinitialize" in d_co.reason.lower()

    # 3. Transaction abort -> TOOL_UNAVAILABLE -> replan_required
    d_txn = decide(error_code="inv_transaction_aborted", message="TransactionManager aborted feature")
    assert d_txn is not None
    assert d_txn.error_kind == ErrorKind.TOOL_UNAVAILABLE.value
    assert d_txn.decision == "replan_required"
    assert "transaction" in d_txn.reason.lower()

    # 4. Missing .ipj / template -> ENVIRONMENT_MISSING
    assert classify_error(error_code="inv_project_missing") == ErrorKind.ENVIRONMENT_MISSING
    assert classify_error(message="Unable to determine Inventor TemplatesPath") == ErrorKind.ENVIRONMENT_MISSING
    assert ".ipj" in recovery_hint(ErrorKind.ENVIRONMENT_MISSING, error_code="inv_project_missing").lower()

    # 5. Post-2021 API version mismatch -> CAPABILITY_GAP + Major 25 fallback
    d_ver = decide(
        error_code="inv_version_mismatch",
        capability_id="slot_feature",
        message="slot_feature requires Inventor Major >= 31",
    )
    assert d_ver is not None
    assert d_ver.error_kind == ErrorKind.CAPABILITY_GAP.value
    assert d_ver.decision == "fallback_backend"
    assert d_ver.fallback_backend == "PlanarSketch + ExtrudeCut"

    # 6. RPC_E_CALL_REJECTED -> TRANSIENT bounded retry, then fail at budget
    d_rpc = decide(message="RPC_E_CALL_REJECTED (-2147418111)", retry_count=0, max_retries=2)
    assert d_rpc is not None
    assert d_rpc.decision == "retry"
    d_rpc_exhausted = decide(message="RPC_E_CALL_REJECTED (-2147418111)", retry_count=2, max_retries=2)
    assert d_rpc_exhausted is not None
    assert d_rpc_exhausted.decision == "fail"


# ---------------------------------------------------------------------------
# 3. CAD-Agnostic Engineering Scripts Tests
# ---------------------------------------------------------------------------


def test_design_spec_validation_and_verification() -> None:
    spec = {
        "schema_version": "1.0",
        "part_name": "motor_bracket",
        "units": "mm",
        "base": {"type": "rect_plate", "width": 120, "height": 80, "thickness": 10},
        "holes": [
            {"id": "H1", "type": "through", "diameter": 6.6, "position": [15, 15]},
            {
                "id": "H2",
                "type": "counterbore",
                "diameter": 6.6,
                "counterbore_diameter": 11.0,
                "counterbore_depth": 6.4,
                "position": [105, 65],
            },
        ],
        "fillets": [{"radius": 3, "axis": "z", "convex_only": True}],
        "verify": {"envelope_mm": [120, 80, 10], "hole_count": 2, "tolerance_mm": 0.1},
    }
    validated = design_spec.validate_design_spec(spec)
    assert validated["status"] == "ok"
    assert validated["normalized"]["base"]["width_mm"] == 120.0
    assert len(validated["normalized"]["holes"]) == 2

    cmp_ok = design_spec.compare_verification(
        {"envelope_mm": [120.02, 79.98, 10.0], "hole_count": 2},
        validated["normalized"]["verify"],
    )
    assert cmp_ok["status"] == "pass"

    cmp_warn = design_spec.compare_verification(
        {"envelope_mm": [122.0, 80.0, 10.0], "hole_count": 1},
        validated["normalized"]["verify"],
    )
    assert cmp_warn["status"] == "warn"
    assert set(cmp_warn["failed"]) == {"envelope_mm", "hole_count"}


def test_dfm_review_and_inventor_brep_evidence(tmp_path: Path) -> None:
    # Ensure no Chinese alias remains
    assert all(all(ord(ch) < 128 for ch in key) for key in dfm_review.PROCESS_ALIASES)

    ipt_file = tmp_path / "Bracket.ipt"
    ipt_file.write_bytes(b"MOCK_INVENTOR_IPT_SOLID")
    ipt_sha = hashlib.sha256(ipt_file.read_bytes()).hexdigest()

    doc = {
        "documentId": "bracket-01",
        "units": "mm",
        "features": [
            {"id": "base", "type": "box", "parameters": {"length": 100, "width": 60, "height": 12}},
            {"id": "H1", "type": "hole", "parameters": {"diameter": 6.0, "depth": 12, "x": 15, "y": 15}},
        ],
        "metadata": {
            "manufacturing": {
                "process": "machining",
                "material": "Al6061-T6",
                "wallThickness": 4.0,
                "internalCornerRadius": 3.0,
            }
        },
    }
    doc_path = tmp_path / "bracket.cadstudio.json"
    doc_path.write_text(json.dumps(doc), encoding="utf-8")

    profile = {
        "schema": "cadstudio.dfm-profile",
        "version": "1.0",
        "id": "shop-cnc-1",
        "source": {"type": "supplier", "name": "LocalCNC"},
        "processes": ["machining"],
        "limits": {
            "allowedMaterials": ["Al6061-T6", "S45C"],
            "minimumWallThickness": 2.0,
            "workEnvelope": [300, 200, 150],
            "requiresBrepEvidence": True,
        },
    }
    brep = {
        "backend": "inventor_brep",
        "producedThisRun": True,
        "sourceArtifact": str(ipt_file),
        "sourceSha256": ipt_sha,
        "measurements": {
            "units": "mm",
            "measurement_source": "Autodesk Inventor API B-Rep RangeBox",
            "envelope_mm": {"length": 100.0, "width": 60.0, "height": 12.0},
        },
    }

    # Without B-Rep evidence, profile blocks
    blocked = dfm_review.build_dfm_report(doc_path, process="machining", profiles=[profile])
    assert blocked["status"] == "blocked"
    assert blocked["error_code"] == "dfm_brep_evidence_required"

    # With verified inventor_brep evidence, DFM proceeds with review_required and zero violations
    report = dfm_review.build_dfm_report(
        doc_path,
        process="machining",
        profiles=[profile],
        brep_evidence=brep,
    )
    assert report["status"] == "review_required"
    assert report["brepEvidence"]["verifiedSource"] is True
    assert report["profileViolations"] == []
    assert dfm_profiles.PROFILE_SCHEMA == "cadstudio.dfm-profile"


def test_design_rule_check_rule_packs_audit_and_drive_sizing() -> None:
    packs = design_rule_profiles.list_rule_packs()
    pack_names = {p["name"] for p in packs}
    assert {"machined_bracket", "sheet_metal_panel", "drilling_panel", "injection_shell"}.issubset(pack_names)

    doc = {
        "documentId": "panel-01",
        "units": "mm",
        "features": [
            {"id": "H1", "type": "hole", "parameters": {"diameter": 6.0, "edgeDistance": 10.0, "x": 10.0, "y": 10.0}},
            {"id": "H2", "type": "hole", "parameters": {"diameter": 6.0, "edgeDistance": 10.0, "x": 17.0, "y": 10.0}},
        ],
        "metadata": {
            "design": {"minWallThicknessMm": 1.0},
            "drives": [
                {
                    "id": "Z-axis",
                    "load": {"mass_kg": 10.0, "incline_deg": 90.0, "friction_coeff": 0.05},
                    "motion": {"distance_mm": 200.0, "max_speed_mm_s": 100.0, "accel_mm_s2": 500.0},
                    "transmission": {"type": "lead_screw", "lead_mm": 5.0, "efficiency": 0.9},
                    "motor": {"peak_torque_nm": 2.0, "rated_torque_nm": 1.0, "max_speed_rpm": 3000, "has_brake": False},
                }
            ],
        },
    }

    report = design_rule_check.build_drc_report(doc, rule_packs=["machined_bracket"])
    assert report["status"] == "fail"
    ids = {c["id"] for c in report["checks"] if c["status"] == "fail"}
    assert "DRC-GEO-001" in ids  # wall 1.0 < 1.5 from machined_bracket
    assert "DRC-HOLE-005" in ids  # ligament = 7 - 3 - 3 = 1.0 < 3.0
    assert "DRC-DRV-005" in ids  # vertical axis without brake

    # Design audit waiver & regression check
    waived = design_audit.summarize_audit(
        report["checks"],
        waivers=[
            {
                "ruleId": "DRC-DRV-005",
                "target": "Z-axis",
                "reason": "External mechanical brake installed on lead screw",
                "owner": "lead-engineer",
                "expiresOn": "2099-12-31",
            }
        ],
        as_of_date="2026-11-28",
    )
    assert len(waived["waivers"]["applied"]) == 1

    # Standalone drive sizing with brake passes critical check
    drive_ok = drive_sizing.evaluate_drive(
        {
            "id": "X-axis",
            "load": {"mass_kg": 5.0, "incline_deg": 0.0, "friction_coeff": 0.05},
            "motion": {"distance_mm": 300.0, "max_speed_mm_s": 200.0, "accel_mm_s2": 800.0},
            "transmission": {"type": "belt", "pulley_radius_mm": 20.0, "efficiency": 0.92, "gear_ratio": 5.0},
            "motor": {
                "peak_torque_nm": 3.0,
                "rated_torque_nm": 1.5,
                "max_speed_rpm": 3000,
                "rated_speed_rpm": 2000,
                "rotor_inertia_kgcm2": 0.5,
                "has_brake": False,
            },
        }
    )
    assert drive_ok["reviewRequired"] is True
    assert not any(c["status"] == "fail" for c in drive_ok["checks"])


# ---------------------------------------------------------------------------
# 4. MCP Discovery, Dispatch & Static Skill Validation
# ---------------------------------------------------------------------------


def test_mcp_server_phase1a_tools_discovery_and_dispatch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws = tmp_path / "CAD-Workspace" / "Inventor"
    ws.mkdir(parents=True)
    monkeypatch.setenv("INV_WORKSPACE_DIR", str(ws))

    _, exposed_search = mcp_server.build_server(discovery_mode="search")
    assert exposed_search == ["inv_search_tools", "inv_describe_tool", "inv_call_tool"]

    _, exposed_full = mcp_server.build_server(discovery_mode="full")
    for name in ("inv_dfm_review", "inv_design_rule_check", "inv_design_audit", "inv_drive_sizing"):
        assert name in exposed_full

    search_eng = mcp_server.registry.search(category="engineering")
    assert {t["name"] for t in search_eng["tools"]} == {
        "inv_dfm_review",
        "inv_design_rule_check",
        "inv_design_audit",
        "inv_drive_sizing",
    }

    # Dispatch inv_drive_sizing through ToolGate in default search/task mode
    tg = gate.ToolGate(mcp_server.registry, mode="search", approval_mode="auto")
    drive_res = tg.call_tool(
        "inv_drive_sizing",
        {
            "spec": {
                "id": "Y-axis",
                "load": {"mass_kg": 4.0, "incline_deg": 0.0, "friction_coeff": 0.05},
                "motion": {"distance_mm": 150.0, "max_speed_mm_s": 100.0, "accel_mm_s2": 500.0},
                "transmission": {"type": "lead_screw", "lead_mm": 5.0, "efficiency": 0.9},
                "motor": {"peak_torque_nm": 1.5, "rated_torque_nm": 0.8, "max_speed_rpm": 3000},
            }
        },
    )
    assert drive_res["ok"] is True
    assert drive_res["reviewRequired"] is True

    # Dispatch inv_dfm_review writing report inside CAD workspace succeeds
    doc = {
        "documentId": "plate-1",
        "units": "mm",
        "features": [{"id": "base", "type": "box", "parameters": {"length": 80, "width": 50, "height": 5}}],
        "metadata": {"manufacturing": {"process": "machining", "material": "Al6061", "wallThickness": 5.0}},
    }
    dfm_res = tg.call_tool(
        "inv_dfm_review",
        {"document": doc, "process": "machining", "output_path": "reports/dfm_plate.json"},
    )
    assert dfm_res["ok"] is True
    assert Path(dfm_res["reportPath"]).is_file()

    # Writing outside CAD workspace is rejected
    dfm_denied = tg.call_tool(
        "inv_dfm_review",
        {"document": doc, "process": "machining", "output_path": str(REPO_ROOT / "illegal.json")},
    )
    assert dfm_denied["ok"] is False
    assert "outside the allowed CAD workspace" in dfm_denied["error"]


def test_validate_skill_passes_on_repository() -> None:
    summary = validate_skill.validate_all()
    assert summary["ok"] is True
    assert summary["python_files"] >= 18
    assert summary["english_files_checked"] >= 20
