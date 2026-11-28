"""Phase 1.6 mocked unit tests: 12 company .ipt presets, headless VBA ports, and MCP policy wiring."""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
MCP_DIR = REPO_ROOT / "mcp-server"

for _dir in (str(SCRIPTS_DIR), str(MCP_DIR)):
    if _dir not in sys.path:
        sys.path.insert(0, _dir)

import inv_connect  # noqa: E402
import inv_document_data  # noqa: E402
import inv_measure  # noqa: E402
import inv_part  # noqa: E402
import policy  # noqa: E402
import server  # noqa: E402
from inv_enums import (  # noqa: E402
    DocumentTypeEnum,
    PROPERTY_SET_DESIGN_TRACKING_FMTID,
    PROPERTY_SET_DESIGN_TRACKING_NAME,
    PROPERTY_SET_SUMMARY_FMTID,
    PROPERTY_SET_SUMMARY_NAME,
    PROPERTY_SET_USER_DEFINED_FMTID,
    PROPERTY_SET_USER_DEFINED_NAME,
    SurfaceTypeEnum,
    UnitsTypeEnum,
)


# ---------------------------------------------------------------------------
# Lightweight 1-Based COM Mocks
# ---------------------------------------------------------------------------


class MockCOMCollection:
    """Strict 1-based Autodesk Inventor COM collection mock."""

    def __init__(self, items: list[Any] | None = None) -> None:
        self._items: list[Any] = list(items or [])

    @property
    def Count(self) -> int:
        return len(self._items)

    def Item(self, key: Any) -> Any:
        if isinstance(key, int):
            if key < 1 or key > len(self._items):
                raise IndexError(f"1-based index {key} out of range for count={len(self._items)}")
            return self._items[key - 1]
        key_l = str(key).lower()
        for item in self._items:
            if (
                str(getattr(item, "Name", "") or "").lower() == key_l
                or str(getattr(item, "InternalName", "") or "").lower() == key_l
            ):
                return item
        raise KeyError(f"Item '{key}' not found")

    def append(self, item: Any) -> None:
        self._items.append(item)


class MockProperty:
    def __init__(self, name: str, value: Any, prop_id: int | None = None) -> None:
        self.Name = name
        self.DisplayName = name
        self.Value = value
        self.PropId = prop_id
        self.Expression = str(value) if value is not None else ""


class MockPropertySet(MockCOMCollection):
    def __init__(self, name: str, internal_name: str, props: list[MockProperty] | None = None) -> None:
        super().__init__(props or [])
        self.Name = name
        self.DisplayName = name
        self.InternalName = internal_name

    def ItemByPropId(self, prop_id: int) -> MockProperty:
        for item in self._items:
            if getattr(item, "PropId", None) == prop_id:
                return item
        raise KeyError(f"PropId {prop_id} not found")

    def Add(self, value: Any, name: str) -> MockProperty:
        prop = MockProperty(name, value)
        self._items.append(prop)
        return prop


class MockTransaction:
    def __init__(self, doc: Any, name: str, log: list[str]) -> None:
        self.doc = doc
        self.name = name
        self._log = log
        self.ended = False
        self.aborted = False
        self._log.append(f"txn_start:{name}")

    def End(self) -> None:
        self.ended = True
        self._log.append(f"txn_end:{self.name}")

    def Abort(self) -> None:
        self.aborted = True
        self._log.append(f"txn_abort:{self.name}")


class MockTransactionManager:
    def __init__(self, log: list[str] | None = None) -> None:
        self.log: list[str] = log if log is not None else []
        self.transactions: list[MockTransaction] = []

    def StartTransaction(self, doc: Any, name: str) -> MockTransaction:
        txn = MockTransaction(doc, name, self.log)
        self.transactions.append(txn)
        return txn


def _make_doc(
    *,
    display_name: str = "Part1",
    full_file_name: str = r"D:\Work\Part1.ipt",
    doc_type: int = int(DocumentTypeEnum.kPartDocumentObject),
    part_number: str = "",
    subject: str = "",
    stock_number: str = "",
    referenced_docs: list[Any] | None = None,
    comp_def: Any = None,
) -> Any:
    summary_ps = MockPropertySet(
        PROPERTY_SET_SUMMARY_NAME,
        PROPERTY_SET_SUMMARY_FMTID,
        [
            MockProperty("Title", subject, prop_id=2),
            MockProperty("Subject", subject, prop_id=3),
        ],
    )
    design_ps = MockPropertySet(
        PROPERTY_SET_DESIGN_TRACKING_NAME,
        PROPERTY_SET_DESIGN_TRACKING_FMTID,
        [
            MockProperty("Part Number", part_number, prop_id=5),
            MockProperty("Stock Number", stock_number, prop_id=55),
        ],
    )
    custom_ps = MockPropertySet(
        PROPERTY_SET_USER_DEFINED_NAME,
        PROPERTY_SET_USER_DEFINED_FMTID,
        [],
    )
    prop_sets = MockCOMCollection([summary_ps, design_ps, custom_ps])

    class _MockDoc:
        def __init__(self) -> None:
            self.DisplayName = display_name
            self.FullFileName = full_file_name
            self.DocumentType = doc_type
            self.PropertySets = prop_sets
            self.UnitsOfMeasure = SimpleNamespace(
                LengthUnits=int(UnitsTypeEnum.kMillimeterLengthUnits),
                AngleUnits=int(UnitsTypeEnum.kDegreeAngleUnits),
                MassUnits=int(UnitsTypeEnum.kKilogramMassUnits),
            )
            self.ComponentDefinition = comp_def
            self.AllReferencedDocuments = MockCOMCollection(referenced_docs or [])
            self.rebuild_calls = 0
            self.update_calls = 0

        def Rebuild(self) -> None:
            self.rebuild_calls += 1

        def Update2(self, accept_errors: bool = True) -> bool:
            self.update_calls += 1
            return True

    return _MockDoc()


# ---------------------------------------------------------------------------
# 1. 12 Company .ipt Material Template Presets & inv_part.new_metric_part
# ---------------------------------------------------------------------------


EXPECTED_12_TEMPLATES: dict[str, str] = {
    "standard": "Standard.ipt",
    "sheet_metal": "Sheet Metal.ipt",
    "c45": "Thep C45.ipt",
    "ct38": "Thep CT38.ipt",
    "40cr": "Thep 40Cr.ipt",
    "40crmo": "Thep 40CrMo.ipt",
    "65mn": "Thep 65Mn.ipt",
    "sus304_tam": "SUS 304 tam.ipt",
    "sus304_ong": "SUS 304 Ong.ipt",
    "nhom_5052": "Nhom tam 5052.ipt",
    "nhom_6061": "Nhom tam 6061.ipt",
    "hk_dong": "HK Dong.ipt",
}


def test_all_12_company_material_presets_and_aliases_resolve(tmp_path: Path) -> None:
    assert len(inv_connect.MATERIAL_PART_TEMPLATE_PRESETS) == 12
    for filename in EXPECTED_12_TEMPLATES.values():
        (tmp_path / filename).write_bytes(b"ipt-mock")

    # Verify every canonical preset resolves to its exact .ipt file without fallback
    for canonical, expected_file in EXPECTED_12_TEMPLATES.items():
        res = inv_connect.resolve_material_part_template(canonical, template_dir=tmp_path)
        assert res["ok"] is True
        assert res["preset"] == canonical
        assert res["filename"] == expected_file
        assert Path(res["template_path"]).name == expected_file
        assert res["fallback_used"] is False
        assert res["warning"] is None

    # Verify required aliases & Vietnamese material strings
    alias_expectations = {
        "al5052": ("nhom_5052", "Nhom tam 5052.ipt"),
        "al6061": ("nhom_6061", "Nhom tam 6061.ipt"),
        "brass": ("hk_dong", "HK Dong.ipt"),
        "copper": ("hk_dong", "HK Dong.ipt"),
        "Thép C45": ("c45", "Thep C45.ipt"),
        "Hợp kim nhôm 6061-T651": ("nhom_6061", "Nhom tam 6061.ipt"),
        "SUS 304 pipe": ("sus304_ong", "SUS 304 Ong.ipt"),
    }
    for alias, (expected_key, expected_file) in alias_expectations.items():
        res = inv_connect.resolve_material_part_template(alias, template_dir=tmp_path)
        assert res["preset"] == expected_key
        assert Path(res["template_path"]).name == expected_file
        assert res["fallback_used"] is False


def test_material_preset_fallback_to_standard_and_sheet_metal(tmp_path: Path) -> None:
    (tmp_path / "Standard.ipt").write_bytes(b"standard")
    (tmp_path / "Sheet Metal.ipt").write_bytes(b"sheet")

    res = inv_connect.resolve_material_part_template("c45", template_dir=tmp_path)
    assert res["ok"] is True
    assert res["preset"] == "c45"
    assert res["fallback_used"] is True
    assert Path(res["template_path"]).name == "Standard.ipt"
    assert res["warning"] and "Thep C45.ipt" in res["warning"]

    # When Sheet Metal.ipt is missing, falls back safely to Metric Sheet Metal (mm).ipt if present
    (tmp_path / "Sheet Metal.ipt").unlink()
    (tmp_path / "Sheet Metal (mm).ipt").write_bytes(b"sheet-mm")
    sm_res = inv_connect.resolve_material_part_template("sheet_metal", template_dir=tmp_path)
    assert sm_res["ok"] is True
    assert sm_res["preset"] == "sheet_metal"
    assert sm_res["sheet_metal"] is True
    assert sm_res["fallback_used"] is True
    assert Path(sm_res["template_path"]).name == "Sheet Metal (mm).ipt"
    assert sm_res["warning"]


def test_unknown_material_preset_raises_value_error(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="Unknown material part template preset"):
        inv_connect.resolve_material_part_template("unobtainium_9000", template_dir=tmp_path)


def test_new_metric_part_with_material_preset_and_sheet_metal_auto_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("INV_TEMPLATE_DIR", raising=False)
    for filename in ("Standard.ipt", "Sheet Metal.ipt", "Thep C45.ipt", "Nhom tam 6061.ipt"):
        (tmp_path / filename).write_bytes(b"ipt")

    added_calls: list[tuple[int, str, bool]] = []

    class _MockDocuments:
        def Add(self, doc_type: int, template: str, create_visible: bool) -> Any:
            added_calls.append((doc_type, template, create_visible))
            return _make_doc(display_name="NewPart")

    mock_app = SimpleNamespace(
        SilentOperation=False,
        FileOptions=SimpleNamespace(TemplatesPath=str(tmp_path)),
        Documents=_MockDocuments(),
    )

    # 1) Material preset C45
    _doc1, meta1 = inv_part.new_metric_part(mock_app, material_preset="c45")
    assert meta1["ok"] is True
    assert meta1["material_preset"] == "c45"
    assert meta1["sheet_metal"] is False
    assert meta1["fallback_used"] is False
    assert Path(meta1["template_path"]).name == "Thep C45.ipt"
    assert Path(added_calls[-1][1]).name == "Thep C45.ipt"

    # 2) material_preset="sheet_metal" sets sheet_metal=True automatically
    _doc2, meta2 = inv_part.new_metric_part(mock_app, material_preset="sheet_metal")
    assert meta2["sheet_metal"] is True
    assert meta2["material_preset"] == "sheet_metal"
    assert Path(meta2["template_path"]).name == "Sheet Metal.ipt"

    # 3) Explicit template_path overrides material_preset
    explicit_tpl = tmp_path / "Nhom tam 6061.ipt"
    _doc3, meta3 = inv_part.new_metric_part(
        mock_app,
        template_path=explicit_tpl,
        material_preset="c45",
    )
    assert Path(meta3["template_path"]).resolve() == explicit_tpl.resolve()
    assert meta3["material_preset"] is None


# ---------------------------------------------------------------------------
# 2A. sync_browser_display_names (part_subject & stock_part modes)
# ---------------------------------------------------------------------------


def test_sync_browser_display_names_part_subject_mode() -> None:
    d1 = _make_doc(
        display_name="Part1.ipt",
        full_file_name=r"D:\Work\Part1.ipt",
        part_number="BRK-001",
        subject="Motor Bracket",
    )
    d2 = _make_doc(
        display_name="Part2.ipt",
        full_file_name=r"D:\Work\Part2.ipt",
        part_number="SHF-002",
        subject="",
    )
    d3 = _make_doc(
        display_name="Empty.ipt",
        full_file_name=r"D:\Work\Empty.ipt",
        part_number="",
        subject="",
    )
    txn_mgr = MockTransactionManager()
    app = SimpleNamespace(
        Documents=MockCOMCollection([d1, d2, d3]),
        ActiveDocument=d1,
        TransactionManager=txn_mgr,
    )

    res = inv_document_data.sync_browser_display_names(app, mode="part_subject")
    assert res["ok"] is True
    assert res["mode"] == "part_subject"
    assert res["updated_count"] == 2
    assert res["skipped_count"] == 1
    assert d1.DisplayName == "BRK-001 (Motor Bracket)"
    assert d2.DisplayName == "SHF-002"
    assert d3.DisplayName == "Empty.ipt"
    assert all(t.ended and not t.aborted for t in txn_mgr.transactions)


def test_sync_browser_display_names_stock_part_mode_with_rebuild() -> None:
    child1 = _make_doc(
        display_name="Child1.ipt",
        full_file_name=r"D:\Work\Child1.ipt",
        stock_number="ST-10",
        part_number="P-101",
    )
    child2 = _make_doc(
        display_name="Child2.ipt",
        full_file_name=r"D:\Work\Child2.ipt",
        stock_number="ST-20",
        part_number="P-102",
    )
    asm = _make_doc(
        display_name="MainAsm.iam",
        full_file_name=r"D:\Work\MainAsm.iam",
        doc_type=int(DocumentTypeEnum.kAssemblyDocumentObject),
        referenced_docs=[child1, child2],
    )
    txn_mgr = MockTransactionManager()
    app = SimpleNamespace(ActiveDocument=asm, TransactionManager=txn_mgr)

    res_no_rebuild = inv_document_data.sync_browser_display_names(
        app, asm, mode="stock_part", rebuild=False
    )
    assert res_no_rebuild["ok"] is True
    assert res_no_rebuild["updated_count"] == 2
    assert res_no_rebuild["rebuild_executed"] is False
    assert asm.rebuild_calls == 0
    assert child1.DisplayName == "ST-10 - P-101"
    assert child2.DisplayName == "ST-20 - P-102"

    res_rebuild = inv_document_data.sync_browser_display_names(
        app, asm, mode="stock_part", rebuild=True
    )
    assert res_rebuild["ok"] is True
    assert res_rebuild["unchanged_count"] == 2
    assert res_rebuild["rebuild_executed"] is True
    assert asm.rebuild_calls == 1


# ---------------------------------------------------------------------------
# 2B. measure_section_properties (cleanup + optional custom iProperties)
# ---------------------------------------------------------------------------


def _make_section_mock_env(
    *,
    area_cm2: float = 12.5,
    moments_cm4: tuple[float, float, float] = (4.1234, 8.5678, 12.6912),
    fail_on_profile: bool = False,
    one_arg_sketch_add: bool = False,
) -> tuple[Any, Any, Any, list[str]]:
    event_log: list[str] = []

    class _MockRegionProps:
        Area = area_cm2

        def PrincipalMomentsOfInertia(self) -> tuple[float, float, float]:
            event_log.append("read_moments")
            return moments_cm4

    class _MockProfile:
        RegionProperties = _MockRegionProps()

    class _MockProfiles:
        def AddForSolid(self) -> Any:
            if fail_on_profile:
                raise RuntimeError("Simulated profile failure")
            event_log.append("add_for_solid")
            return _MockProfile()

    class _MockSketch:
        def __init__(self) -> None:
            self.Name = "TempSectionSketch"
            self.Profiles = _MockProfiles()
            self.deleted = False
            self.projected_edges: list[Any] = []

        def AddByProjectingEntity(self, edge: Any) -> None:
            self.projected_edges.append(edge)

        def Delete(self) -> None:
            self.deleted = True
            event_log.append("sketch_delete")

    class _MockSketches:
        def __init__(self) -> None:
            self.created: list[_MockSketch] = []

        def Add(self, face_obj: Any, *args: Any) -> _MockSketch:
            if one_arg_sketch_add and args:
                raise TypeError("1-arg Add only")
            event_log.append(f"sketch_add:{len(args)}")
            sk = _MockSketch()
            self.created.append(sk)
            return sk

    mock_face = SimpleNamespace(
        SurfaceType=int(SurfaceTypeEnum.kPlaneSurface),
        Edges=MockCOMCollection([SimpleNamespace(id="E1"), SimpleNamespace(id="E2")]),
    )
    sketches = _MockSketches()
    comp_def = SimpleNamespace(Sketches=sketches)
    doc = _make_doc(display_name="Beam.ipt", comp_def=comp_def)
    txn_mgr = MockTransactionManager(log=event_log)
    app = SimpleNamespace(ActiveDocument=doc, TransactionManager=txn_mgr)
    return app, doc, mock_face, event_log


def test_measure_section_properties_cleanup_and_custom_iproperties() -> None:
    app, doc, mock_face, log = _make_section_mock_env(
        area_cm2=12.5,
        moments_cm4=(4.1234, 8.5678, 12.6912),
    )

    res = inv_measure.measure_section_properties(
        app,
        doc,
        face=mock_face,
        write_custom_properties=True,
    )
    assert res["ok"] is True
    assert res["area_cm2"] == pytest.approx(12.5)
    assert res["area_mm2"] == pytest.approx(1250.0)
    assert res["ix_cm4"] == pytest.approx(4.1234)
    assert res["iy_cm4"] == pytest.approx(8.5678)
    assert res["iz_cm4"] == pytest.approx(12.6912)
    assert res["ix_mm4"] == pytest.approx(41234.0)
    assert res["iy_mm4"] == pytest.approx(85678.0)
    assert res["iz_mm4"] == pytest.approx(126912.0)

    # Temporary sketch was deleted and temp transaction aborted BEFORE custom iProperties write
    assert res["cleanup"]["temp_sketch_deleted"] is True
    assert res["cleanup"]["transaction_aborted"] is True
    assert doc.ComponentDefinition.Sketches.created[0].deleted is True
    assert log.index("sketch_delete") < log.index("txn_start:Set iProperties")
    assert log.index("txn_abort:Measure Section Properties (Temp)") < log.index("txn_start:Set iProperties")

    # Custom iProperties written accurately
    assert res["custom_properties_written"] is True
    ix_prop = inv_document_data.read_property(doc, "Section_Ix", property_set=PROPERTY_SET_USER_DEFINED_NAME)
    iy_prop = inv_document_data.read_property(doc, "Section_Iy", property_set=PROPERTY_SET_USER_DEFINED_NAME)
    assert ix_prop["value"] == "4.123 cm^4"
    assert iy_prop["value"] == "8.568 cm^4"


def test_measure_section_properties_cleans_up_even_on_exception() -> None:
    app, doc, mock_face, _log = _make_section_mock_env(fail_on_profile=True, one_arg_sketch_add=True)

    with pytest.raises(RuntimeError, match="Simulated profile failure"):
        inv_measure.measure_section_properties(
            app,
            doc,
            face=mock_face,
            write_custom_properties=True,
        )

    # Sketch must still be deleted and transaction aborted in finally; custom props untouched
    created_sk = doc.ComponentDefinition.Sketches.created[0]
    assert len(created_sk.projected_edges) == 2
    assert created_sk.deleted is True
    assert app.TransactionManager.transactions[0].aborted is True
    ix_prop = inv_document_data.read_property(doc, "Section_Ix", property_set=PROPERTY_SET_USER_DEFINED_NAME)
    assert ix_prop["exists"] is False


# ---------------------------------------------------------------------------
# 3. MCP Wiring & Policy Classification (ZERO UNKNOWN tools)
# ---------------------------------------------------------------------------


def test_mcp_wiring_and_zero_unknown_tools() -> None:
    reg = server.registry

    # Verify inv_new_document exposes material_preset
    new_doc_entry = reg.get("inv_new_document")
    assert new_doc_entry is not None
    assert "material_preset" in new_doc_entry.input_schema["properties"]

    # Verify both new Phase 1.6 tools are registered and classified explicitly as WRITE
    for tool_name in ("inv_sync_browser_names", "inv_measure_section_properties"):
        entry = reg.get(tool_name)
        assert entry is not None, f"Missing MCP tool registration: {tool_name}"
        assert entry.effect == "write"
        effect, note = policy.classify(tool_name)
        assert effect == policy.Effect.WRITE
        assert note

    # Verify ZERO UNKNOWN tools across the entire MCP tool registry
    unknown_tools = [
        name for name in reg.names() if policy.classify(name)[0] == policy.Effect.UNKNOWN
    ]
    assert unknown_tools == [], f"Found UNKNOWN tools in policy.py: {unknown_tools}"
