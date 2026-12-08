"""Phase 0 unit tests for Autodesk Inventor COM automation and MCP server.

All COM interactions are mocked so tests run deterministically without
requiring a live Autodesk Inventor window.
"""

from __future__ import annotations

import math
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

import inv_capability_probe  # noqa: E402
import inv_connect  # noqa: E402
import inv_doctor  # noqa: E402
import inv_enums  # noqa: E402
import server as mcp_server  # noqa: E402


# ---------------------------------------------------------------------------
# Mock COM Helpers
# ---------------------------------------------------------------------------


class MockComCollection:
    """Strict 1-based COM collection mock matching Autodesk Inventor semantics."""

    def __init__(self, items: list[Any]) -> None:
        self._items = list(items)

    @property
    def Count(self) -> int:
        return len(self._items)

    def Item(self, index: int) -> Any:
        if index < 1 or index > len(self._items):
            raise IndexError(f"1-based COM index out of range: {index}")
        return self._items[index - 1]


class MockApplicationAddIns(MockComCollection):
    """Mock ApplicationAddIns supporting both ItemById and 1-based Item."""

    def ItemById(self, clsid: str) -> Any:
        target = clsid.strip().lower()
        for item in self._items:
            if str(item.ClassIdString).strip().lower() == target:
                return item
        raise KeyError(f"AddIn not found: {clsid}")


class MockTransaction:
    def __init__(self, doc: Any, name: str) -> None:
        self.doc = doc
        self.name = name
        self.ended = False
        self.aborted = False

    def End(self) -> None:
        self.ended = True

    def Abort(self) -> None:
        self.aborted = True


class MockTransactionManager:
    def __init__(self) -> None:
        self.started: list[MockTransaction] = []

    def StartTransaction(self, doc: Any, name: str) -> MockTransaction:
        txn = MockTransaction(doc, name)
        self.started.append(txn)
        return txn


class MockActiveView:
    def __init__(self) -> None:
        self.saved_calls: list[tuple[str, int, int]] = []

    def SaveAsBitmap(self, output_path: str, width: int, height: int) -> None:
        self.saved_calls.append((output_path, width, height))
        Path(output_path).write_bytes(b"\x89PNG\r\n\x1a\nMOCK")


def _make_mock_templates(base: Path, nested_en_us: bool = True) -> Path:
    metric_dir = base / "en-US" / "Metric" if nested_en_us else base / "Metric"
    metric_dir.mkdir(parents=True, exist_ok=True)
    for fname in (
        "Standard (mm).ipt",
        "Sheet Metal (mm).ipt",
        "Standard (mm).iam",
        "ISO.idw",
        "ISO.dwg",
    ):
        (metric_dir / fname).write_text("template", encoding="utf-8")
    return base


def _make_mock_inventor_app(
    major: int = 25,
    minor: int = 0,
    templates_root: Path | None = None,
    include_translators: bool = True,
) -> SimpleNamespace:
    year = inv_enums.major_to_year(major) or 2021
    doc1 = SimpleNamespace(
        DisplayName="Bracket.ipt",
        FullFileName=r"D:\Antigravity\CAD-CAM-CAE\CAD-Workspace\Inventor\Bracket.ipt",
        DocumentType=inv_enums.kPartDocumentObject,
        Dirty=False,
        UnitsOfMeasure=SimpleNamespace(
            LengthUnits=inv_enums.UnitsTypeEnum.kMillimeterLengthUnits,
            AngleUnits=inv_enums.UnitsTypeEnum.kDegreeAngleUnits,
            MassUnits=inv_enums.UnitsTypeEnum.kGramMassUnits,
        ),
    )
    doc2 = SimpleNamespace(
        DisplayName="Fixture.iam",
        FullFileName=r"D:\Antigravity\CAD-CAM-CAE\CAD-Workspace\Inventor\Fixture.iam",
        DocumentType=inv_enums.kAssemblyDocumentObject,
        Dirty=True,
        UnitsOfMeasure=None,
    )

    addins_list = []
    if include_translators:
        addins_list = [
            SimpleNamespace(
                ClassIdString=inv_enums.STEP_TRANSLATOR_CLSID,
                DisplayName="Translator: STEP",
                Activated=True,
            ),
            SimpleNamespace(
                ClassIdString=inv_enums.PDF_TRANSLATOR_CLSID,
                DisplayName="Translator: PDF",
                Activated=True,
            ),
        ]

    return SimpleNamespace(
        Visible=True,
        SilentOperation=False,
        SoftwareVersion=SimpleNamespace(
            DisplayName=f"Autodesk Inventor Professional {year}",
            Major=major,
            Minor=minor,
            BuildIdentifier=f"{major}0123",
        ),
        FileOptions=SimpleNamespace(
            TemplatesPath=str(templates_root) if templates_root else "",
        ),
        DesignProjectManager=SimpleNamespace(
            ActiveDesignProject=SimpleNamespace(
                Name="Default",
                FullFileName=r"D:\Antigravity\CAD-CAM-CAE\CAD-Workspace\Inventor\Default.ipj",
                WorkspacePath=r"D:\Antigravity\CAD-CAM-CAE\CAD-Workspace\Inventor",
                ProjectType=1,
            )
        ),
        ApplicationAddIns=MockApplicationAddIns(addins_list),
        Documents=MockComCollection([doc1, doc2]),
        ActiveDocument=doc1,
        ActiveView=MockActiveView(),
        TransactionManager=MockTransactionManager(),
    )


# ---------------------------------------------------------------------------
# 1. Unit Conversion Tests
# ---------------------------------------------------------------------------


def test_unit_conversions_mmgs_to_com_and_back() -> None:
    assert inv_connect.mm_to_cm(25.4) == pytest.approx(2.54)
    assert inv_connect.cm_to_mm(2.54) == pytest.approx(25.4)
    assert inv_connect.mm_to_cm(0.0) == 0.0
    assert inv_connect.cm_to_mm(inv_connect.mm_to_cm(125.0)) == pytest.approx(125.0)

    assert inv_connect.deg_to_rad(180.0) == pytest.approx(math.pi)
    assert inv_connect.rad_to_deg(math.pi / 2.0) == pytest.approx(90.0)
    assert inv_connect.rad_to_deg(inv_connect.deg_to_rad(45.0)) == pytest.approx(45.0)


# ---------------------------------------------------------------------------
# 2. Strict 1-Based COM Indexing & Enums Tests
# ---------------------------------------------------------------------------


def test_one_based_com_indexing() -> None:
    col = MockComCollection(["first", "second", "third"])

    with pytest.raises(IndexError, match="1-based"):
        inv_connect.get_com_item(col, 0)

    with pytest.raises(IndexError):
        inv_connect.get_com_item(col, 4)

    assert inv_connect.get_com_item(col, 1) == "first"
    assert inv_connect.get_com_item(col, 3) == "third"
    assert list(inv_connect.iter_com_collection(col)) == [
        (1, "first"),
        (2, "second"),
        (3, "third"),
    ]


def test_explicit_enums_and_translator_clsids() -> None:
    assert inv_enums.kPartDocumentObject == 12290
    assert inv_enums.kAssemblyDocumentObject == 12291
    assert inv_enums.kDrawingDocumentObject == 12292
    assert inv_enums.STEP_TRANSLATOR_CLSID == "{90AF7F40-0C01-11D5-8E83-0010B541CD80}"
    assert inv_enums.PDF_TRANSLATOR_CLSID == "{0AC6FD96-2F4D-42CE-8BE0-8AEA580399E4}"
    assert inv_enums.major_to_year(25) == 2021
    assert inv_enums.major_to_year(27) == 2023
    assert inv_enums.major_to_year(31) == 2027
    assert inv_enums.major_to_year(24) is None


# ---------------------------------------------------------------------------
# 3. Version Capability Gating (2021 vs 2023 vs 2027)
# ---------------------------------------------------------------------------


def test_version_capability_gating_2021_2023_2027() -> None:
    caps_2021 = inv_capability_probe.evaluate_capabilities(25)
    assert caps_2021["supported_baseline"] is True
    assert caps_2021["representations_manager"] is True
    assert caps_2021["model_states"] is False
    assert caps_2021["mark_feature"] is False
    assert caps_2021["sketch_based_breaks"] is False
    assert caps_2021["detail_view_id_tag"] is False
    assert caps_2021["slot_feature"] is False
    assert caps_2021["replace_bom_view"] is False
    assert caps_2021["browser_folder"] is False
    assert inv_capability_probe.recommended_slot_strategy(25) == "PlanarSketch + ExtrudeCut"

    caps_2023 = inv_capability_probe.evaluate_capabilities(27)
    assert caps_2023["supported_baseline"] is True
    assert caps_2023["model_states"] is True
    assert caps_2023["mark_feature"] is True
    assert caps_2023["sketch_based_breaks"] is False
    assert caps_2023["slot_feature"] is False
    assert inv_capability_probe.recommended_slot_strategy(27) == "PlanarSketch + ExtrudeCut"

    caps_2026 = inv_capability_probe.evaluate_capabilities(30)
    assert caps_2026["sketch_based_breaks"] is True
    assert caps_2026["detail_view_id_tag"] is True
    assert caps_2026["slot_feature"] is False

    caps_2027 = inv_capability_probe.evaluate_capabilities(31)
    assert caps_2027["model_states"] is True
    assert caps_2027["mark_feature"] is True
    assert caps_2027["sketch_based_breaks"] is True
    assert caps_2027["detail_view_id_tag"] is True
    assert caps_2027["slot_feature"] is True
    assert caps_2027["replace_bom_view"] is True
    assert caps_2027["browser_folder"] is True
    assert inv_capability_probe.recommended_slot_strategy(31) == "slot_feature"


def test_probe_inventor_with_mocked_2021_instance(tmp_path: Path) -> None:
    tpl_root = _make_mock_templates(tmp_path / "Templates", nested_en_us=True)
    app = _make_mock_inventor_app(major=25, templates_root=tpl_root)
    result = inv_capability_probe.probe_inventor(app=app)

    assert result["ok"] is True
    assert result["version"]["major"] == 25
    assert result["version"]["mapped_year"] == 2021
    assert result["slot_strategy"] == "PlanarSketch + ExtrudeCut"
    assert result["active_project"]["available"] is True
    assert result["metric_templates"]["ready"] is True
    assert result["translators"]["all_ready"] is True


# ---------------------------------------------------------------------------
# 4. Template Resolution & Attach-First Connection Tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("nested_en_us", [True, False])
def test_resolve_metric_templates(tmp_path: Path, nested_en_us: bool) -> None:
    tpl_root = _make_mock_templates(tmp_path / "Templates", nested_en_us=nested_en_us)
    app = _make_mock_inventor_app(major=25, templates_root=tpl_root)

    resolved = inv_connect.resolve_metric_templates(app, allow_public_fallback=False)
    assert resolved["ready"] is True
    assert resolved["missing"] == []
    assert resolved["fallback_used"] is False
    assert Path(resolved["templates"]["part"]).name == "Standard (mm).ipt"
    assert Path(resolved["templates"]["sheet_metal"]).name == "Sheet Metal (mm).ipt"
    assert Path(resolved["templates"]["assembly"]).name == "Standard (mm).iam"
    assert Path(resolved["templates"]["drawing_idw"]).name == "ISO.idw"
    assert Path(resolved["templates"]["drawing_dwg"]).name == "ISO.dwg"


def test_resolve_metric_templates_custom_company_folder_search_order(tmp_path: Path) -> None:
    """Verify exact -> generic -> extension (depth <= 1, skipping OldVersions) resolution."""
    company_root = tmp_path / "Templates Inventor 2021"
    company_root.mkdir(parents=True)

    # Generic part/sheet-metal/assembly names at root (like ST-Viet company folder)
    (company_root / "Standard.ipt").write_text("ipt", encoding="utf-8")
    (company_root / "Sheet Metal.ipt").write_text("sm", encoding="utf-8")
    (company_root / "Standard.iam").write_text("iam", encoding="utf-8")

    # Custom company drawing at root (extension fallback)
    (company_root / "BMTL-2021.idw").write_text("idw", encoding="utf-8")

    # 1-level subfolder with a custom DWG template
    sub_dir = company_root / "Mau dwg"
    sub_dir.mkdir()
    (sub_dir / "Company_X3.dwg").write_text("dwg", encoding="utf-8")

    # OldVersions must be ignored even if it has ISO.idw
    old_versions = company_root / "OldVersions"
    old_versions.mkdir()
    (old_versions / "ISO.idw").write_text("backup", encoding="utf-8")
    (old_versions / "ISO.dwg").write_text("backup", encoding="utf-8")

    # Depth 2 subfolder must not be scanned
    deep_dir = sub_dir / "Nested"
    deep_dir.mkdir()
    (deep_dir / "ISO.idw").write_text("too-deep", encoding="utf-8")

    app = _make_mock_inventor_app(major=25, templates_root=company_root)
    resolved = inv_connect.resolve_metric_templates(app, allow_public_fallback=False)

    assert resolved["ready"] is True
    assert resolved["missing"] == []
    assert Path(resolved["templates"]["part"]).name == "Standard.ipt"
    assert Path(resolved["templates"]["sheet_metal"]).name == "Sheet Metal.ipt"
    assert Path(resolved["templates"]["assembly"]).name == "Standard.iam"
    assert Path(resolved["templates"]["drawing_idw"]).name == "BMTL-2021.idw"
    assert Path(resolved["templates"]["drawing_dwg"]).name == "Company_X3.dwg"

    # Exact Metric/ISO name in a 1-level subfolder beats generic/custom names
    iso_sub = company_root / "ISO Subfolder"
    iso_sub.mkdir()
    (iso_sub / "ISO.idw").write_text("iso-idw", encoding="utf-8")
    (iso_sub / "Standard.dwg").write_text("std-dwg", encoding="utf-8")

    resolved_exact = inv_connect.resolve_metric_templates(app, allow_public_fallback=False)
    assert Path(resolved_exact["templates"]["drawing_idw"]).name == "ISO.idw"
    assert Path(resolved_exact["templates"]["drawing_dwg"]).name == "Standard.dwg"


def test_resolve_metric_templates_public_documents_fallback(tmp_path: Path) -> None:
    """Verify fallback to Public Documents Inventor <year>\\Templates\\en-US\\Metric."""
    company_root = tmp_path / "CompanyTemplates"
    company_root.mkdir(parents=True)
    (company_root / "Standard.ipt").write_text("ipt", encoding="utf-8")
    (company_root / "Standard.iam").write_text("iam", encoding="utf-8")

    public_base = tmp_path / "PublicAutodesk"
    public_metric = public_base / "Inventor 2021" / "Templates" / "en-US" / "Metric"
    public_metric.mkdir(parents=True)
    (public_metric / "ISO.idw").write_text("iso-idw", encoding="utf-8")
    (public_metric / "ISO.dwg").write_text("iso-dwg", encoding="utf-8")

    app = _make_mock_inventor_app(major=25, templates_root=company_root)
    resolved = inv_connect.resolve_metric_templates(
        app,
        allow_public_fallback=True,
        public_templates_base=public_base,
    )

    assert resolved["ready"] is True
    assert resolved["fallback_used"] is True
    assert Path(resolved["templates"]["part"]).parent == company_root
    assert Path(resolved["templates"]["drawing_idw"]) == public_metric / "ISO.idw"
    assert Path(resolved["templates"]["drawing_dwg"]) == public_metric / "ISO.dwg"


def test_resolve_metric_templates_inv_drawing_template_override(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify INV_DRAWING_TEMPLATE pins a specific company title-block template."""
    tpl_root = _make_mock_templates(tmp_path / "Templates", nested_en_us=True)
    custom_idw = tmp_path / "Company_TitleBlock_A3.idw"
    custom_idw.write_text("custom-title-block", encoding="utf-8")

    monkeypatch.setenv("INV_DRAWING_TEMPLATE", str(custom_idw))
    app = _make_mock_inventor_app(major=25, templates_root=tpl_root)
    resolved = inv_connect.resolve_metric_templates(app, allow_public_fallback=False)

    assert resolved["ready"] is True
    assert resolved["drawing_template_override"] == str(custom_idw.resolve())
    assert resolved["templates"]["drawing_idw"] == str(custom_idw.resolve())
    assert Path(resolved["templates"]["drawing_dwg"]).name == "ISO.dwg"

    # Also verify .dwg override
    custom_dwg = tmp_path / "Company_TitleBlock_A3.dwg"
    custom_dwg.write_text("custom-dwg", encoding="utf-8")
    monkeypatch.setenv("INV_DRAWING_TEMPLATE", str(custom_dwg))
    resolved_dwg = inv_connect.resolve_metric_templates(app, allow_public_fallback=False)

    assert resolved_dwg["ready"] is True
    assert resolved_dwg["drawing_template_override"] == str(custom_dwg.resolve())
    assert resolved_dwg["templates"]["drawing_dwg"] == str(custom_dwg.resolve())
    assert Path(resolved_dwg["templates"]["drawing_idw"]).name == "ISO.idw"

    # Missing override file falls back cleanly with an informational note
    monkeypatch.setenv("INV_DRAWING_TEMPLATE", str(tmp_path / "DoesNotExist.idw"))
    resolved_missing = inv_connect.resolve_metric_templates(app, allow_public_fallback=False)
    assert resolved_missing["ready"] is True
    assert resolved_missing["drawing_template_override"] is None
    assert Path(resolved_missing["templates"]["drawing_idw"]).name == "ISO.idw"
    assert any("does not exist" in note for note in resolved_missing["notes"])


def test_connect_inventor_attach_first_and_launch_guard() -> None:
    calls: list[str] = []
    fake_app = SimpleNamespace(Visible=False)

    class FakeClientAttachOk:
        @staticmethod
        def GetActiveObject(progid: str) -> Any:
            calls.append(f"GetActiveObject:{progid}")
            return fake_app

        @staticmethod
        def Dispatch(progid: str) -> Any:
            calls.append(f"Dispatch:{progid}")
            return fake_app

    attached = inv_connect.connect_inventor(allow_launch=False, com_client=FakeClientAttachOk)
    assert attached is fake_app
    assert calls == ["GetActiveObject:Inventor.Application"]

    calls.clear()

    class FakeClientNoRunning:
        @staticmethod
        def GetActiveObject(progid: str) -> Any:
            calls.append(f"GetActiveObject:{progid}")
            raise OSError("Operation unavailable")

        @staticmethod
        def Dispatch(progid: str) -> Any:
            calls.append(f"Dispatch:{progid}")
            return fake_app

    with pytest.raises(RuntimeError):
        inv_connect.connect_inventor(allow_launch=False, com_client=FakeClientNoRunning)
    assert calls == ["GetActiveObject:Inventor.Application"]

    calls.clear()
    launched = inv_connect.connect_inventor(
        allow_launch=True,
        visible=True,
        com_client=FakeClientNoRunning,
    )
    assert launched is fake_app
    assert fake_app.Visible is True
    assert calls == [
        "GetActiveObject:Inventor.Application",
        "Dispatch:Inventor.Application",
    ]


# ---------------------------------------------------------------------------
# 5. Reliability Guards: silent_operation & inventor_transaction
# ---------------------------------------------------------------------------


def test_silent_operation_restores_on_success_and_error() -> None:
    app = SimpleNamespace(SilentOperation=False)

    with inv_connect.silent_operation(app):
        assert app.SilentOperation is True
    assert app.SilentOperation is False

    app.SilentOperation = True
    with pytest.raises(ValueError, match="boom"):
        with inv_connect.silent_operation(app):
            assert app.SilentOperation is True
            raise ValueError("boom")
    assert app.SilentOperation is True


def test_inventor_transaction_commit_and_abort() -> None:
    app = _make_mock_inventor_app(major=25)
    doc = app.ActiveDocument

    with inv_connect.inventor_transaction(app, doc, "Create Extrude") as txn_ok:
        assert txn_ok.ended is False
        assert txn_ok.aborted is False
    assert txn_ok.ended is True
    assert txn_ok.aborted is False

    with pytest.raises(RuntimeError, match="cut failed"):
        with inv_connect.inventor_transaction(app, doc, "Failed Cut") as txn_err:
            raise RuntimeError("cut failed")
    assert txn_err.ended is False
    assert txn_err.aborted is True


# ---------------------------------------------------------------------------
# 6. inv_doctor Schema Tests
# ---------------------------------------------------------------------------


def test_inv_doctor_schema_healthy_mock(tmp_path: Path) -> None:
    tpl_root = _make_mock_templates(tmp_path / "Templates")
    cad_ws = tmp_path / "CAD-Workspace" / "Inventor"
    app = _make_mock_inventor_app(major=25, templates_root=tpl_root)

    report = inv_doctor.run_doctor(app=app, cad_workspace_root=cad_ws)
    assert report["ok"] is True
    expected_keys = {
        "python_runtime",
        "dependencies",
        "cad_workspace",
        "inventor_com",
        "inventor_version",
        "active_project",
        "metric_templates",
        "translator_addins",
    }
    assert expected_keys.issubset(set(report["checks"].keys()))
    for key in expected_keys:
        assert report["checks"][key]["ok"] is True
    assert report["checks"]["inventor_version"]["mapped_year"] == 2021
    assert report["checks"]["cad_workspace"]["writable"] is True


@pytest.mark.parametrize(
    ("present_file", "present_key", "absent_key"),
    [
        ("Company.idw", "drawing_idw", "drawing_dwg"),
        ("Company.dwg", "drawing_dwg", "drawing_idw"),
    ],
)
def test_inv_doctor_passes_with_single_drawing_format(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    present_file: str,
    present_key: str,
    absent_key: str,
) -> None:
    """inv_doctor marks metric_templates ok=True when part, assembly, and >=1 drawing template exist."""
    monkeypatch.setattr(inv_connect, "DEFAULT_PUBLIC_AUTODESK_DIR", tmp_path / "EmptyPublic")
    company_root = tmp_path / "CompanyTemplates"
    company_root.mkdir(parents=True)
    (company_root / "Standard.ipt").write_text("ipt", encoding="utf-8")
    (company_root / "Standard.iam").write_text("iam", encoding="utf-8")
    (company_root / present_file).write_text("drw", encoding="utf-8")

    cad_ws = tmp_path / "CAD-Workspace" / "Inventor"
    app = _make_mock_inventor_app(major=25, templates_root=company_root)

    report = inv_doctor.run_doctor(app=app, cad_workspace_root=cad_ws)
    assert report["ok"] is True
    tpl_check = report["checks"]["metric_templates"]
    assert tpl_check["ok"] is True
    assert tpl_check["status"] == "pass"
    assert tpl_check["templates"][present_key] is not None
    assert tpl_check["templates"][absent_key] is None
    assert any(absent_key in note for note in tpl_check["notes"])
    assert report["recommendations"] == []


def test_inv_doctor_fails_when_no_drawing_template_found(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """inv_doctor fails metric_templates when neither .idw nor .dwg is resolved."""
    monkeypatch.setattr(inv_connect, "DEFAULT_PUBLIC_AUTODESK_DIR", tmp_path / "EmptyPublic")
    company_root = tmp_path / "CompanyTemplatesNoDrawing"
    company_root.mkdir(parents=True)
    (company_root / "Standard.ipt").write_text("ipt", encoding="utf-8")
    (company_root / "Standard.iam").write_text("iam", encoding="utf-8")

    cad_ws = tmp_path / "CAD-Workspace" / "Inventor"
    app = _make_mock_inventor_app(major=25, templates_root=company_root)

    report = inv_doctor.run_doctor(app=app, cad_workspace_root=cad_ws)
    assert report["ok"] is False
    assert report["checks"]["metric_templates"]["ok"] is False
    assert report["checks"]["metric_templates"]["status"] == "fail"


# ---------------------------------------------------------------------------
# 7. Workspace Isolation & MCP Server Search/Describe/Call Dispatch
# ---------------------------------------------------------------------------


def test_mcp_server_discovery_modes_and_dispatch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Verify search mode exposes ONLY the 3 discovery tools at top level
    _, exposed_search = mcp_server.build_server(discovery_mode="search")
    assert exposed_search == [
        "inv_search_tools",
        "inv_describe_tool",
        "inv_call_tool",
    ]

    # Verify full mode exposes all 6 Phase 0 tools (plus any later-phase registered tools)
    _, exposed_full = mcp_server.build_server(discovery_mode="full")
    phase0_tools = [
        "inv_connect_status",
        "inv_doctor",
        "inv_capability_probe",
        "inv_list_documents",
        "inv_get_active_document_info",
        "inv_capture_view_png",
    ]
    assert exposed_full[: len(phase0_tools)] == phase0_tools

    # Verify search & describe on registry
    search_res = mcp_server.registry.search(query="capability slot")
    assert search_res["ok"] is True
    assert search_res["match_count"] >= 1
    assert search_res["tools"][0]["name"] == "inv_capability_probe"

    desc_res = mcp_server.registry.describe("inv_capture_view_png")
    assert desc_res["ok"] is True
    assert desc_res["tool"]["name"] == "inv_capture_view_png"
    assert "output_path" in desc_res["tool"]["input_schema"]["properties"]

    unknown_desc = mcp_server.registry.describe("inv_nonexistent")
    assert unknown_desc["ok"] is False

    # Verify mocked COM dispatch through inv_call_tool
    tpl_root = _make_mock_templates(tmp_path / "Templates")
    cad_ws = tmp_path / "CAD-Workspace" / "Inventor"
    cad_ws.mkdir(parents=True, exist_ok=True)
    app = _make_mock_inventor_app(major=25, templates_root=tpl_root)

    monkeypatch.setenv("INV_CAD_WORKSPACE", str(cad_ws))
    monkeypatch.setattr(mcp_server, "connect_inventor", lambda allow_launch=False: app)

    status_res = mcp_server.registry.call("inv_connect_status")
    assert status_res["ok"] is True
    assert status_res["version"]["major"] == 25
    assert status_res["open_document_count"] == 2

    docs_res = mcp_server.registry.call("inv_list_documents")
    assert docs_res["ok"] is True
    assert docs_res["count"] == 2
    assert [d["index"] for d in docs_res["documents"]] == [1, 2]
    assert docs_res["documents"][0]["document_type_name"] == "Part"
    assert docs_res["documents"][1]["document_type_name"] == "Assembly"

    active_res = mcp_server.registry.call("inv_get_active_document_info")
    assert active_res["ok"] is True
    assert active_res["has_active_document"] is True
    assert active_res["document"]["display_name"] == "Bracket.ipt"
    assert active_res["document"]["units"]["length"] == "mm"

    # Capture inside CAD workspace succeeds
    cap_ok = mcp_server.registry.call(
        "inv_capture_view_png",
        {"output_path": "captures/test_view.png", "width": 800, "height": 600},
    )
    assert cap_ok["ok"] is True
    assert Path(cap_ok["output_path"]).is_file()
    assert len(app.ActiveView.saved_calls) == 1

    # Capture targeting the Git repo is strictly rejected
    forbidden_path = str(REPO_ROOT / "illegal_capture.png")
    cap_denied = mcp_server.registry.call(
        "inv_capture_view_png",
        {"output_path": forbidden_path},
    )
    assert cap_denied["ok"] is False
    assert "outside the allowed CAD workspace" in cap_denied["error"]


def test_portable_workspace_root_resolution(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Verify inv_connect and artifact_access share consistent env precedence and portable defaults."""
    import artifact_access  # noqa: E402

    ws_a = tmp_path / "ws_a"
    ws_b = tmp_path / "ws_b"
    ws_a.mkdir()
    ws_b.mkdir()

    # INV_CAD_WORKSPACE takes precedence over INV_WORKSPACE_DIR in both modules
    monkeypatch.setenv("INV_CAD_WORKSPACE", str(ws_a))
    monkeypatch.setenv("INV_WORKSPACE_DIR", str(ws_b))
    assert inv_connect.get_cad_workspace_root() == ws_a.resolve()
    assert artifact_access.default_workspace_root() == ws_a.resolve()

    # INV_WORKSPACE_DIR works when INV_CAD_WORKSPACE is unset
    monkeypatch.delenv("INV_CAD_WORKSPACE", raising=False)
    assert inv_connect.get_cad_workspace_root() == ws_b.resolve()
    assert artifact_access.default_workspace_root() == ws_b.resolve()

    # Without env overrides, both agree on the resolved default path
    monkeypatch.delenv("INV_WORKSPACE_DIR", raising=False)
    assert inv_connect.get_cad_workspace_root() == artifact_access.default_workspace_root()
