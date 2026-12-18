"""Phase 2B mocked unit tests: GD&T annotations, STV tolerance extraction, MODIFY_BK Parts List, drawing package, 2D review, and MCP policy."""

from __future__ import annotations

import json
import math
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

import inv_drawing_package  # noqa: E402
import inv_drawing_review  # noqa: E402
import inv_gdt_annotation  # noqa: E402
import inv_tolerance_extract  # noqa: E402
import policy  # noqa: E402
import server  # noqa: E402
from inv_enums import (  # noqa: E402
    ArrowheadTypeEnum,
    BalloonTypeEnum,
    DWG_TRANSLATOR_CLSID,
    DXF_TRANSLATOR_CLSID,
    DecimalMarkerTypeEnum,
    DocumentTypeEnum,
    GeometricCharacteristicEnum,
    HeadingPlacementEnum,
    HorizontalTextAlignmentEnum,
    LayDirectionTypeEnum,
    ObjectTypeEnum,
    PDF_TRANSLATOR_CLSID,
    PROPERTY_SET_DESIGN_TRACKING_FMTID,
    PROPERTY_SET_DESIGN_TRACKING_NAME,
    PROPERTY_SET_SUMMARY_FMTID,
    PROPERTY_SET_SUMMARY_NAME,
    PROPERTY_SET_USER_DEFINED_FMTID,
    PROPERTY_SET_USER_DEFINED_NAME,
    ParameterTypeEnum,
    PartsListLevelEnum,
    SurfaceTextureTypeEnum,
    TableDirectionEnum,
    ToleranceTypeEnum,
)


# ---------------------------------------------------------------------------
# Lightweight 1-Based Inventor Drawing & Model COM Mocks
# ---------------------------------------------------------------------------


class MockCOMCollection:
    """Strict 1-based Inventor COM collection mock."""

    def __init__(self, items: list[Any] | None = None) -> None:
        self._items: list[Any] = list(items or [])

    @property
    def Count(self) -> int:
        return len(self._items)

    def Item(self, key: Any) -> Any:
        if isinstance(key, int):
            if key < 1 or key > len(self._items):
                raise IndexError(f"1-based index {key} out of range (count={len(self._items)})")
            return self._items[key - 1]
        key_l = str(key).lower()
        for item in self._items:
            if (
                str(getattr(item, "Name", "") or "").lower() == key_l
                or str(getattr(item, "InternalName", "") or "").lower() == key_l
            ):
                return item
        raise KeyError(f"Item '{key}' not found")

    def Add(self, item: Any) -> None:
        self._items.append(item)


class MockPoint2d:
    def __init__(self, x: float, y: float) -> None:
        self.X = float(x)
        self.Y = float(y)


class MockBox2d:
    def __init__(self, x0_cm: float, y0_cm: float, x1_cm: float, y1_cm: float) -> None:
        self.MinPoint = MockPoint2d(x0_cm, y0_cm)
        self.MaxPoint = MockPoint2d(x1_cm, y1_cm)


class MockTransaction:
    def __init__(self, name: str) -> None:
        self.name = name
        self.ended = False
        self.aborted = False

    def End(self) -> None:
        self.ended = True

    def Abort(self) -> None:
        self.aborted = True


class MockTransactionManager:
    def __init__(self) -> None:
        self.transactions: list[MockTransaction] = []

    def StartTransaction(self, _doc: Any, name: str) -> MockTransaction:
        tx = MockTransaction(name)
        self.transactions.append(tx)
        return tx


class MockProperty:
    def __init__(self, name: str, value: Any, prop_id: int | None = None) -> None:
        self.Name = name
        self.Value = value
        self.PropId = prop_id


class MockPropertySet(MockCOMCollection):
    def __init__(self, name: str, internal_name: str, props: list[MockProperty]) -> None:
        super().__init__(props)
        self.Name = name
        self.InternalName = internal_name

    def ItemByPropId(self, prop_id: int) -> MockProperty:
        for item in self._items:
            if item.PropId == prop_id:
                return item
        raise KeyError(f"PropId {prop_id} not found")


class MockLeader:
    def __init__(self) -> None:
        self.ArrowheadType: int | None = None


class MockDatumIdentifierSymbols(MockCOMCollection):
    def __init__(self) -> None:
        super().__init__([])
        self.calls: list[dict[str, Any]] = []

    def Add(self, leader_points: MockCOMCollection, datum_label: str, style: Any = None) -> Any:
        sym = SimpleNamespace(
            LeaderPoints=leader_points,
            Datum=datum_label,
            DatumIdentifier=datum_label,
            Style=style,
            Leader=MockLeader(),
        )
        self._items.append(sym)
        self.calls.append({"leader_points": leader_points, "datum_label": datum_label, "style": style})
        return sym


class MockFCFRow:
    def __init__(
        self,
        char_enum: int,
        tolerance: str,
        lower_tol: str = "",
        d1: str = "",
        d2: str = "",
        d3: str = "",
    ) -> None:
        self.GeometricCharacteristic = char_enum
        self.Tolerance = tolerance
        self.LowerTolerance = lower_tol
        self.DatumOne = d1
        self.DatumTwo = d2
        self.DatumThree = d3


class MockFCFRows(MockCOMCollection):
    def Add(
        self,
        char_enum: int,
        tolerance: str,
        lower_tol: str = "",
        d1: str = "",
        d2: str = "",
        d3: str = "",
    ) -> MockFCFRow:
        row = MockFCFRow(char_enum, tolerance, lower_tol, d1, d2, d3)
        self._items.append(row)
        return row


class MockFeatureControlFrames(MockCOMCollection):
    def __init__(self, *, reject_empty_rows: bool = False) -> None:
        super().__init__([])
        self.reject_empty_rows = reject_empty_rows
        self.calls: list[dict[str, Any]] = []

    def CreateFeatureControlFrameRows(self) -> MockFCFRows:
        return MockFCFRows([])

    def Add(
        self,
        leader_points: MockCOMCollection,
        rows: MockFCFRows,
        all_around: bool = False,
        datum_identifier: str = "",
        notes: str = "",
        style: Any = None,
    ) -> Any:
        if self.reject_empty_rows and rows.Count == 0:
            raise RuntimeError("COM E_INVALIDARG: FeatureControlFrameRows cannot be empty")
        pos = leader_points.Item(1) if leader_points.Count > 0 else MockPoint2d(0.0, 0.0)
        fcf = SimpleNamespace(
            LeaderPoints=leader_points,
            FeatureControlFrameRows=rows,
            AllAroundSymbol=all_around,
            DatumIdentifier=datum_identifier,
            Notes=notes,
            Style=style,
            Position=pos,
            Leader=MockLeader(),
        )
        self._items.append(fcf)
        self.calls.append(
            {
                "leader_points": leader_points,
                "rows": rows,
                "all_around": all_around,
                "datum_identifier": datum_identifier,
                "notes": notes,
                "style": style,
            }
        )
        return fcf


class MockSurfaceTextureSymbols(MockCOMCollection):
    def __init__(self) -> None:
        super().__init__([])
        self.calls: list[dict[str, Any]] = []

    def Add(
        self,
        leader_points: MockCOMCollection,
        surface_type: int = int(SurfaceTextureTypeEnum.kBasicSurfaceType),
        force_tail: bool = False,
        majority: bool = False,
        all_around: bool = False,
        max_rough: str = "",
        min_rough: str = "",
        prod_method: str = "",
        add_prod_method: str = "",
        sampling_len: str = "",
        add_sampling_len: str = "",
        lay_dir: int = 0,
        mach_allow: str = "",
        add_rough: str = "",
        waviness: str = "",
        style: Any = None,
    ) -> Any:
        pos = leader_points.Item(1) if leader_points.Count > 0 else MockPoint2d(0.0, 0.0)
        sym = SimpleNamespace(
            LeaderPoints=leader_points,
            SurfaceTextureType=surface_type,
            ForceTail=force_tail,
            Majority=majority,
            AllAroundSymbol=all_around,
            MaximumRoughness=max_rough,
            MinimumRoughness=min_rough,
            ProductionMethod=prod_method,
            SamplingLength=sampling_len,
            LayDirection=lay_dir,
            MachiningAllowance=mach_allow,
            AdditionalRoughness=add_rough,
            SurfaceWaviness=waviness,
            Style=style,
            Position=pos,
        )
        self._items.append(sym)
        self.calls.append(
            {
                "leader_points": leader_points,
                "surface_type": surface_type,
                "force_tail": force_tail,
                "majority": majority,
                "all_around": all_around,
                "max_rough": max_rough,
                "min_rough": min_rough,
                "lay_dir": lay_dir,
            }
        )
        return sym


class MockLeaderNotes(MockCOMCollection):
    def __init__(self) -> None:
        super().__init__([])
        self.calls: list[dict[str, Any]] = []

    def Add(self, leader_points: MockCOMCollection, formatted_text: str, dim_style: Any = None) -> Any:
        note = SimpleNamespace(
            LeaderPoints=leader_points,
            FormattedText=formatted_text,
            Text=formatted_text,
            DimensionStyle=dim_style,
            Leader=MockLeader(),
            RangeBox=None,
        )
        self._items.append(note)
        self.calls.append(
            {
                "leader_points": leader_points,
                "formatted_text": formatted_text,
                "dim_style": dim_style,
            }
        )
        return note


class MockPartsListCell:
    def __init__(self, value: str = "") -> None:
        self.Value = str(value)
        self.Static = False


class MockPartsListColumn:
    def __init__(self, title: str, width_cm: float = 2.0) -> None:
        self.Title = title
        self.Width = float(width_cm)
        self.TitleHorizontalJustification: int = int(HorizontalTextAlignmentEnum.kAlignTextCenter)
        self.ValueHorizontalJustification: int = int(HorizontalTextAlignmentEnum.kAlignTextLeft)


class MockPartsListRow(MockCOMCollection):
    def __init__(self, values: list[str], *, custom: bool = False) -> None:
        super().__init__([MockPartsListCell(v) for v in values])
        self.Custom = custom
        self.Visible = True
        self.Ballooned = False


class MockPartsListRows(MockCOMCollection):
    def __init__(self, rows: list[MockPartsListRow], col_count: int) -> None:
        super().__init__(rows)
        self._col_count = col_count

    def Add(self, target_index: int = 0, insert_before: bool = True) -> MockPartsListRow:
        blank = MockPartsListRow([""] * self._col_count, custom=True)
        if target_index <= 0 or target_index > len(self._items):
            self._items.append(blank)
        else:
            pos = (target_index - 1) if insert_before else target_index
            self._items.insert(pos, blank)
        return blank


class MockPartsList:
    def __init__(
        self,
        columns: list[str],
        rows_data: list[list[str]],
        *,
        ref_doc: Any = None,
        range_box_cm: MockBox2d | None = None,
    ) -> None:
        self.PartsListColumns = MockCOMCollection([MockPartsListColumn(c) for c in columns])
        self.PartsListRows = MockPartsListRows(
            [MockPartsListRow(r, custom=False) for r in rows_data],
            len(columns),
        )
        self.Title = "PARTS LIST"
        self.ShowTitle = True
        self.TableDirection = int(TableDirectionEnum.kTopDownDirection)
        self.HeadingPlacement = int(HeadingPlacementEnum.kHeadingAtTop)
        self.TitleTextStyle: Any = None
        self.ColumnHeaderTextStyle: Any = None
        self.DataTextStyle: Any = None
        self.Position = MockPoint2d(2.0, 29.0)
        self.RangeBox = range_box_cm or MockBox2d(2.0, 12.0, 20.5, 29.0)
        self.ReferencedDocumentDescriptor = SimpleNamespace(ReferencedDocument=ref_doc) if ref_doc else None
        self.ParentView: Any = None
        self.bom_saved = False
        self.sort_history: list[tuple[str, bool]] = []

    def Sort(self, primary_col_title: str, ascending: bool = True, *_rest: Any) -> None:
        self.sort_history.append((primary_col_title, ascending))
        col_idx = None
        for idx in range(1, self.PartsListColumns.Count + 1):
            if self.PartsListColumns.Item(idx).Title == primary_col_title:
                col_idx = idx
                break
        if col_idx is None:
            return

        def sort_key(row: MockPartsListRow) -> tuple[int, Any]:
            val = row.Item(col_idx).Value.strip()
            if val.isdigit():
                return (0, int(val))
            return (1, val)

        self.PartsListRows._items.sort(key=sort_key, reverse=not ascending)

    def SaveItemOverridesToBOM(self) -> None:
        self.bom_saved = True


class MockPartsLists(MockCOMCollection):
    def __init__(self, items: list[MockPartsList] | None = None, *, default_rows: list[list[str]] | None = None) -> None:
        super().__init__(items or [])
        self._default_rows = default_rows or [
            ["", "", "1", "STV-100-01", "Base Plate", "1", ""],
            ["", "", "2", "STV-100-TC", "Bolt M8x20", "4", ""],
        ]
        self.add_calls: list[dict[str, Any]] = []

    def Add(
        self,
        view_or_model: Any,
        placement_pt: MockPoint2d,
        level: int = int(PartsListLevelEnum.kStructured),
        numbering_scheme: int = 61185,
        num_sections: int = 1,
        wrap_left: bool = True,
    ) -> MockPartsList:
        ref_doc = getattr(getattr(view_or_model, "ReferencedDocumentDescriptor", None), "ReferencedDocument", None)
        pl = MockPartsList(
            ["Khổ giấy", "Miền", "Vị trí", "Ký hiệu", "Tên gọi", "Số lượng", "Chú thích"],
            [list(r) for r in self._default_rows],
            ref_doc=ref_doc,
        )
        pl.Position = placement_pt
        pl.ParentView = view_or_model
        self._items.append(pl)
        self.add_calls.append(
            {
                "view": view_or_model,
                "placement_cm": (placement_pt.X, placement_pt.Y),
                "level": level,
                "numbering_scheme": numbering_scheme,
            }
        )
        return pl


class MockBalloons(MockCOMCollection):
    def __init__(self) -> None:
        super().__init__([])
        self.add_calls: list[dict[str, Any]] = []

    def Add(self, leader_points: MockCOMCollection, *_args: Any) -> Any:
        idx = len(self._items) + 1
        bvs = MockCOMCollection([SimpleNamespace(ItemNumber=str(idx), Value=str(idx))])
        balloon = SimpleNamespace(
            LeaderPoints=leader_points,
            BalloonValueSets=bvs,
            balloon_type=None,
        )

        def _set_bt(btype: int, *_a: Any) -> None:
            balloon.balloon_type = btype

        balloon.SetBalloonType = _set_bt
        self._items.append(balloon)
        pts = [(leader_points.Item(i).X, leader_points.Item(i).Y) for i in range(1, leader_points.Count + 1) if hasattr(leader_points.Item(i), "X")]
        self.add_calls.append({"points_cm": pts, "balloon": balloon})
        return balloon


def _make_mock_model_doc(
    *,
    subject: str = "Giá đỡ động cơ",
    part_number: str = "STV-2026-01",
    material: str = "Thép C45 TCVN 1766-75",
    mass_kg: float = 2.45,
    general_tolerance: str = "TCVN 2263-1:2007-mk",
    doc_type: int = int(DocumentTypeEnum.kPartDocumentObject),
    params: list[Any] | None = None,
    hole_features: list[Any] | None = None,
    thread_features: list[Any] | None = None,
) -> Any:
    summary = MockPropertySet(
        PROPERTY_SET_SUMMARY_NAME,
        PROPERTY_SET_SUMMARY_FMTID,
        [MockProperty("Subject", subject, 3), MockProperty("Title", subject, 2)],
    )
    design = MockPropertySet(
        PROPERTY_SET_DESIGN_TRACKING_NAME,
        PROPERTY_SET_DESIGN_TRACKING_FMTID,
        [
            MockProperty("Part Number", part_number, 5),
            MockProperty("Project", "STV-AUTO", 7),
            MockProperty("Material", material, 20),
            MockProperty("Description", "Machined bracket", 29),
        ],
    )
    custom = MockPropertySet(
        PROPERTY_SET_USER_DEFINED_NAME,
        PROPERTY_SET_USER_DEFINED_FMTID,
        [MockProperty("GeneralTolerance", general_tolerance)],
    )
    comp_def = SimpleNamespace(
        MassProperties=SimpleNamespace(Mass=mass_kg),
        Parameters=MockCOMCollection(params or []),
        Features=SimpleNamespace(
            HoleFeatures=MockCOMCollection(hole_features or []),
            ThreadFeatures=MockCOMCollection(thread_features or []),
        ),
    )
    return SimpleNamespace(
        DocumentType=doc_type,
        DisplayName=f"{part_number}.ipt",
        FullFileName=f"D:\\Mock\\{part_number}.ipt",
        PropertySets=MockCOMCollection([summary, design, custom]),
        ComponentDefinition=comp_def,
    )


def _make_mock_drawing_app(
    *,
    sheet_name: str = "BVCT-A4:5",
    width_cm: float = 42.0,
    height_cm: float = 29.7,
    tb_name: str = "KTM",
    tb_box_cm: MockBox2d | None = None,
    border_name: str = "KV",
    border_box_cm: MockBox2d | None = None,
    standard_name: str = "TCVN",
    first_angle: bool = True,
    decimal_marker: int = int(DecimalMarkerTypeEnum.kCommaDecimalMarker),
    views: list[Any] | None = None,
    general_notes: list[Any] | None = None,
    parts_lists: MockPartsLists | None = None,
    with_datum_collection: bool = True,
    reject_empty_fcf_rows: bool = False,
    model_doc: Any = None,
) -> tuple[Any, Any, Any]:
    ref_model = model_doc or _make_mock_model_doc()
    default_views = views if views is not None else [
        SimpleNamespace(
            Name="Front",
            ViewType=10501,
            Scale=1.0,
            ScaleString="1:1",
            Left=4.0,
            Top=24.0,
            Width=10.0,
            Height=8.0,
            DrawingCurves=MockCOMCollection([]),
            ReferencedDocumentDescriptor=SimpleNamespace(ReferencedDocument=ref_model),
        )
    ]

    fcf_col = MockFeatureControlFrames(reject_empty_rows=reject_empty_fcf_rows)
    surf_col = MockSurfaceTextureSymbols()
    leader_notes = MockLeaderNotes()
    gen_notes = MockCOMCollection(
        general_notes
        if general_notes is not None
        else [
            SimpleNamespace(
                Text="YÊU CẦU KỸ THUẬT:\n1. Dung sai các kích thước còn lại cấp 12 theo TCVN 2263-1:2007-mk.",
                FormattedText="YÊU CẦU KỸ THUẬT:<Br/>1. Dung sai các kích thước còn lại cấp 12 theo TCVN 2263-1:2007-mk.",
                RangeBox=MockBox2d(23.0, 6.5, 41.0, 10.0),
            )
        ]
    )
    pl_col = parts_lists if parts_lists is not None else MockPartsLists([])
    balloons_col = MockBalloons()

    sheet_attrs: dict[str, Any] = {
        "Name": sheet_name,
        "Width": width_cm,
        "Height": height_cm,
        "Border": SimpleNamespace(
            Definition=SimpleNamespace(Name=border_name),
            RangeBox=border_box_cm or MockBox2d(2.0, 0.5, width_cm - 0.5, height_cm - 0.5),
        ),
        "TitleBlock": SimpleNamespace(
            Definition=SimpleNamespace(Name=tb_name),
            RangeBox=tb_box_cm or MockBox2d(width_cm - 19.0, 0.5, width_cm - 0.5, 6.0),
        ),
        "DrawingViews": MockCOMCollection(default_views),
        "DrawingDimensions": MockCOMCollection([]),
        "DrawingNotes": SimpleNamespace(
            GeneralNotes=gen_notes,
            LeaderNotes=leader_notes,
            HoleThreadNotes=MockCOMCollection([]),
        ),
        "FeatureControlFrames": fcf_col,
        "SurfaceTextureSymbols": surf_col,
        "PartsLists": pl_col,
        "Balloons": balloons_col,
        "CreateGeometryIntent": lambda curve, intent=None: SimpleNamespace(Curve=curve, Intent=intent),
    }
    if with_datum_collection:
        sheet_attrs["DatumIdentifierSymbols"] = MockDatumIdentifierSymbols()

    sheet = SimpleNamespace(**sheet_attrs)

    text_styles = MockCOMCollection(
        [
            SimpleNamespace(Name="TCVN 2.5", Font="Arial", FontSize=0.25),
            SimpleNamespace(Name="TCVN 2.5 (YCKT)", Font="Arial", FontSize=0.25),
            SimpleNamespace(Name="TCVN 3.5", Font="Arial", FontSize=0.35),
        ]
    )
    active_std = SimpleNamespace(
        Name=standard_name,
        FirstAngleProjection=first_angle,
        DecimalMarkerType=decimal_marker,
    )
    styles_mgr = SimpleNamespace(
        ActiveStandardStyle=active_std,
        TextStyles=text_styles,
        DimensionStyles=MockCOMCollection([SimpleNamespace(Name="TCVN")]),
        FeatureControlFrameStyles=MockCOMCollection([SimpleNamespace(Name="TCVN-FCF")]),
        SurfaceTextureStyles=MockCOMCollection([SimpleNamespace(Name="TCVN-SURF")]),
    )

    def _save_as(filepath: str, _copy: bool = False) -> None:
        Path(filepath).write_bytes(b"MOCK-IDW-BINARY-DATA")

    dwg_doc = SimpleNamespace(
        DocumentType=int(DocumentTypeEnum.kDrawingDocumentObject),
        DisplayName="STV-2026-01.idw",
        FullFileName="",
        ActiveSheet=sheet,
        Sheets=MockCOMCollection([sheet]),
        StylesManager=styles_mgr,
        PropertySets=MockCOMCollection([]),
        SaveAs=_save_as,
        Update2=lambda _accept=True: True,
    )
    sheet.Parent = dwg_doc

    class MockTranslatorAddIn:
        def __init__(self, clsid: str, name: str, payload: bytes) -> None:
            self.ClassIdString = clsid
            self.DisplayName = name
            self.Activated = True
            self._payload = payload
            self.last_options: dict[str, Any] = {}

        def HasSaveCopyAsOptions(self, _doc: Any, _ctx: Any, _opts: Any) -> bool:
            return True

        def SaveCopyAs(self, _doc: Any, _ctx: Any, opts: Any, medium: Any) -> None:
            self.last_options = dict(opts._data)
            Path(medium.FileName).write_bytes(self._payload)

    class MockNameValueMap:
        def __init__(self) -> None:
            self._data: dict[str, Any] = {}

        @property
        def Count(self) -> int:
            return len(self._data)

        def Name(self, idx: int) -> str:
            return list(self._data.keys())[idx - 1]

        def Add(self, k: str, v: Any) -> None:
            self._data[k] = v

        def set_Value(self, k: str, v: Any) -> None:
            self._data[k] = v

        def as_dict(self) -> dict[str, Any]:
            return dict(self._data)

    addins = MockCOMCollection(
        [
            MockTranslatorAddIn(PDF_TRANSLATOR_CLSID, "Translator: PDF", b"%PDF-1.4\n%%EOF\n"),
            MockTranslatorAddIn(DXF_TRANSLATOR_CLSID, "Translator: DXF", b"0\nSECTION\n0\nEOF\n"),
            MockTranslatorAddIn(DWG_TRANSLATOR_CLSID, "Translator: DWG", b"AC1032MOCKDWG"),
        ]
    )
    addins.ItemById = lambda clsid: next(a for a in addins._items if a.ClassIdString.lower() == clsid.lower())

    app = SimpleNamespace(
        ActiveDocument=dwg_doc,
        SilentOperation=False,
        TransactionManager=MockTransactionManager(),
        TransientGeometry=SimpleNamespace(CreatePoint2d=lambda x, y: MockPoint2d(x, y)),
        TransientObjects=SimpleNamespace(
            CreateObjectCollection=lambda: MockCOMCollection([]),
            CreateTranslationContext=lambda: SimpleNamespace(Type=0),
            CreateNameValueMap=lambda: MockNameValueMap(),
            CreateDataMedium=lambda: SimpleNamespace(FileName=""),
        ),
        ApplicationAddIns=addins,
    )
    return app, dwg_doc, sheet


# ---------------------------------------------------------------------------
# 1. GD&T Annotations: Datum, FCF, Surface Texture, Leader Note & mm -> cm
# ---------------------------------------------------------------------------


def test_gdt_datum_fcf_surface_leader_mm_to_cm_and_enums() -> None:
    app, dwg_doc, sheet = _make_mock_drawing_app(with_datum_collection=True)

    # 1. Datum identifier via Sheet.DatumIdentifierSymbols
    datum_res = inv_gdt_annotation.add_datum_identifier(
        app,
        dwg_doc,
        target_point_mm=[100.0, 150.0],
        leader_points_mm=[[120.0, 165.0], [100.0, 150.0]],
        datum_label="A",
    )
    assert datum_res["ok"] is True
    assert datum_res["method_used"] == "Sheet.DatumIdentifierSymbols.Add"
    assert datum_res["leader_points_cm"] == [[12.0, 16.5], [10.0, 15.0]]
    assert sheet.DatumIdentifierSymbols.Count == 1
    passed_col = sheet.DatumIdentifierSymbols.calls[0]["leader_points"]
    assert math.isclose(passed_col.Item(1).X, 12.0)  # 120 mm -> 12.0 cm
    assert math.isclose(passed_col.Item(2).Y, 15.0)  # 150 mm -> 15.0 cm

    # 2. Feature Control Frame (perpendicularity with diameter zone, MMC, comma decimal)
    fcf_res = inv_gdt_annotation.add_feature_control_frame(
        app,
        dwg_doc,
        geometric_characteristic="perpendicularity",
        tolerance_mm=0.02,
        datum_refs=["A"],
        material_condition="M",
        diameter_zone=True,
        leader_points_mm=[[160.0, 180.0], [140.0, 160.0]],
    )
    assert fcf_res["ok"] is True
    assert fcf_res["rows"][0]["characteristic_enum"] == int(GeometricCharacteristicEnum.kPerpendicularity)
    assert fcf_res["rows"][0]["tolerance_text"] == "\u00d80,02\u24c2"
    assert fcf_res["leader_points_cm"] == [[16.0, 18.0], [14.0, 16.0]]
    assert sheet.FeatureControlFrames.Count == 1
    com_row = sheet.FeatureControlFrames.Item(1).FeatureControlFrameRows.Item(1)
    assert com_row.GeometricCharacteristic == 64  # kPerpendicularity
    assert com_row.DatumOne == "A"

    # 3. Surface Texture Symbol (Ra 1,6 machining required + lay direction)
    surf_res = inv_gdt_annotation.add_surface_texture_symbol(
        app,
        dwg_doc,
        ra_um=1.6,
        machining_requirement="material_removal_required",
        lay_direction="perpendicular",
        leader_points_mm=[[80.0, 210.0], [70.0, 200.0]],
        all_around=False,
    )
    assert surf_res["ok"] is True
    assert surf_res["surface_texture_type_enum"] == int(SurfaceTextureTypeEnum.kMaterialRemovalRequiredSurfaceType)
    assert surf_res["lay_direction_enum"] == int(LayDirectionTypeEnum.kPerpendicularToPlaneOfProjection)
    assert surf_res["maximum_roughness_text"] == "1,6"
    assert surf_res["leader_points_cm"] == [[8.0, 21.0], [7.0, 20.0]]
    assert sheet.SurfaceTextureSymbols.Count == 1

    # 4. Leader Note with TCVN 2.5 TextStyle
    note_res = inv_gdt_annotation.add_leader_note(
        app,
        dwg_doc,
        text="2x45 deg chamfer",
        leader_points_mm=[[60.0, 120.0], [50.0, 110.0]],
        text_style="TCVN 2.5",
    )
    assert note_res["ok"] is True
    assert note_res["text_style_resolved"] == "TCVN 2.5"
    assert "Font='Arial'" in note_res["formatted_text"]
    assert note_res["leader_points_cm"] == [[6.0, 12.0], [5.0, 11.0]]
    assert sheet.DrawingNotes.LeaderNotes.Count == 1


def test_gdt_datum_major25_fallback_and_validation_and_stv_b02_lookup() -> None:
    # Major 25 Sheet lacks DatumIdentifierSymbols and rejects empty FCF rows -> clean LeaderNote fallback
    app, dwg_doc, sheet = _make_mock_drawing_app(with_datum_collection=False, reject_empty_fcf_rows=True)
    res = inv_gdt_annotation.add_datum_identifier(
        app,
        dwg_doc,
        target_point_mm=[50.0, 80.0],
        datum_label="B",
    )
    assert res["ok"] is True
    assert res["method_used"] == "Sheet.DrawingNotes.LeaderNotes.Add(DatumFallback)"
    assert res["arrowhead_type_enum"] == int(ArrowheadTypeEnum.kDatum60FilledArrowheadType)
    assert "capability_notice" in res
    assert sheet.DrawingNotes.LeaderNotes.Item(1).Leader.ArrowheadType == 71955

    # Form tolerance referencing a datum must be rejected per ISO 1101 / STV B01
    with pytest.raises(ValueError, match="Form tolerance 'flatness' cannot reference datums"):
        inv_gdt_annotation.add_feature_control_frame(
            app,
            dwg_doc,
            geometric_characteristic="flatness",
            tolerance_mm=0.05,
            datum_refs=["A"],
            leader_points_mm=[[100.0, 100.0]],
        )

    # STV B02 grade lookup via real standards/scripts/geom_tol.py --json (-B)
    fcf_stv = inv_gdt_annotation.add_feature_control_frame(
        app,
        dwg_doc,
        geometric_characteristic="perpendicularity",
        datum_refs=["A"],
        stv_grade=7,
        stv_nominal_mm=100.0,
        leader_points_mm=[[150.0, 140.0], [130.0, 130.0]],
    )
    assert fcf_stv["ok"] is True
    assert math.isclose(fcf_stv["rows"][0]["tolerance_mm"], 0.02, rel_tol=1e-6)
    assert fcf_stv["stv_lookups"][0]["stv_status"] == "[KN]"

    # Batch orchestrator apply_gdt_annotations
    batch = inv_gdt_annotation.apply_gdt_annotations(
        app,
        dwg_doc,
        {
            "datums": [{"datum_label": "C", "target_point_mm": [40.0, 50.0]}],
            "feature_control_frames": [
                {
                    "geometric_characteristic": "parallelism",
                    "tolerance_mm": 0.03,
                    "datum_refs": ["C"],
                    "leader_points_mm": [[90.0, 90.0], [70.0, 80.0]],
                }
            ],
            "surface_textures": [{"ra_um": 3.2, "leader_points_mm": [[110.0, 110.0], [100.0, 100.0]]}],
            "leader_notes": [{"text": "Deburr edges", "leader_points_mm": [[120.0, 100.0], [115.0, 95.0]]}],
        },
        strict_datum_check=True,
    )
    assert batch["ok"] is True
    assert batch["total_created"] == 4


# ---------------------------------------------------------------------------
# 2. STV Tolerance Extraction (Real standards/scripts/*.py --json + "Chưa có")
# ---------------------------------------------------------------------------


def test_tolerance_extract_real_stv_scripts_and_chua_co(tmp_path: Path) -> None:
    # Real STV fit_lookup.py --json
    fit_ok = inv_tolerance_extract.resolve_fit_stv(40.0, "H7/g6")
    assert fit_ok["ok"] is True
    assert fit_ok["stv_status"] == "verified"
    assert fit_ok["hole"]["upper_um"] == 25.0
    assert fit_ok["hole"]["lower_um"] == 0.0
    assert fit_ok["shaft"]["upper_um"] == -9.0
    assert fit_ok["shaft"]["lower_um"] == -25.0
    assert fit_ok["Smax_um"] == 50.0

    # Out-of-range fit -> graceful "Chưa có" (never fabricated)
    fit_oor = inv_tolerance_extract.resolve_fit_stv(5000.0, "H7/g6")
    assert fit_oor["ok"] is False
    assert fit_oor["stv_status"] == "Chưa có"

    # Real STV thread_tol.py --json
    thr_ok = inv_tolerance_extract.resolve_thread_stv("M8x1.25", "6H")
    assert thr_ok["ok"] is True
    assert thr_ok["stv_status"] == "verified"
    assert thr_ok["classes"][0]["d"] == 8.0

    # Out-of-range metric thread (M100 > 90 mm) and non-metric Tr thread -> "Chưa có"
    thr_m100 = inv_tolerance_extract.resolve_thread_stv("M100", "6H")
    assert thr_m100["ok"] is False
    assert thr_m100["stv_status"] == "Chưa có"

    thr_tr = inv_tolerance_extract.resolve_thread_stv("Tr20x4", "7H")
    assert thr_tr["ok"] is False
    assert thr_tr["stv_status"] == "Chưa có"

    # Mocked 3D part with fit parameter, tapped hole (M8x1.25-6H), and out-of-range M100 tapped hole
    p_bore = SimpleNamespace(
        Name="d_bore",
        Units="mm",
        Expression="40 mm",
        ModelValue=4.0,  # 40 mm in Inventor internal cm
        ParameterType=int(ParameterTypeEnum.kModelParameter),
        Comment="Bearing bore H7",
        Tolerance=SimpleNamespace(
            ToleranceType=int(ToleranceTypeEnum.kLimitsFitsStackedTolerance),
            Upper=0.0025,  # +0.025 mm in cm
            Lower=0.0,
            HoleTolerance="H7",
            ShaftTolerance="",
        ),
    )
    h_m8 = SimpleNamespace(
        Name="Hole_M8",
        Suppressed=False,
        Tapped=True,
        TapInfo=SimpleNamespace(
            ThreadDesignation="M8x1.25",
            Class="6H",
            Internal=True,
            RightHanded=True,
            ThreadDepth=SimpleNamespace(Value=1.6),  # 16 mm in cm
        ),
        Depth=SimpleNamespace(Value=2.0),
    )
    h_m100 = SimpleNamespace(
        Name="Hole_M100",
        Suppressed=False,
        Tapped=True,
        TapInfo=SimpleNamespace(
            ThreadDesignation="M100",
            Class="6H",
            Internal=True,
            RightHanded=True,
            ThreadDepth=None,
        ),
        Depth=None,
    )
    part_doc = _make_mock_model_doc(params=[p_bore], hole_features=[h_m8, h_m100])
    fake_app = SimpleNamespace(ActiveDocument=part_doc)
    summary = inv_tolerance_extract.build_tolerance_summary(fake_app, part_doc, resolve_stv=True)

    assert summary["ok"] is True
    assert summary["counts"]["fits"] == 1
    assert summary["counts"]["threads"] == 2
    assert summary["counts"]["stv_chua_co"] == 1  # M100
    assert summary["counts"]["discrepancies"] == 0
    assert summary["fits"][0]["stv_status"] == "verified"
    assert summary["stv_chua_co_items"][0]["spec"] == "M100-6H"

    # Also test 2D drawing extraction + CSV output with formula-injection guard
    app, dwg_doc, sheet = _make_mock_drawing_app()
    sheet.DrawingDimensions.Add(
        SimpleNamespace(
            Name="Dim_40",
            Type=int(ObjectTypeEnum.kDiameterGeneralDimensionObject),
            ModelValue=4.0,  # 40 mm in cm
            ModelValueOverridden=False,
            Text=SimpleNamespace(Text="Ø40 H7/g6"),
            Tolerance=SimpleNamespace(
                ToleranceType=int(ToleranceTypeEnum.kLimitsFitsLinearTolerance),
                HoleTolerance="H7",
                ShaftTolerance="g6",
                Upper=0.0025,
                Lower=0.0,
            ),
        )
    )
    sheet.DrawingNotes.HoleThreadNotes.Add(
        SimpleNamespace(Text="4x M8x1.25-6H", IsHoleNote=True)
    )
    dwg_summary = inv_tolerance_extract.build_tolerance_summary(app, dwg_doc, resolve_stv=True)
    assert dwg_summary["ok"] is True
    assert dwg_summary["counts"]["fits"] == 1
    assert dwg_summary["counts"]["threads"] == 1
    assert dwg_summary["fits"][0]["fit_spec"] == "H7/g6"

    csv_out = inv_tolerance_extract.write_tolerance_csv(
        dwg_summary["dimensions"],
        tmp_path / "tolerances.csv",
        workspace_root=tmp_path,
    )
    assert csv_out.is_file()


# ---------------------------------------------------------------------------
# 3. Headless MODIFY_BK Port (`format_parts_list_tcvn`), Parts List & Balloons
# ---------------------------------------------------------------------------


def test_format_parts_list_tcvn_modify_bk_port() -> None:
    asm_model = _make_mock_model_doc(
        subject="Cụm trục truyền động",
        part_number="STV-500-00",
        doc_type=int(DocumentTypeEnum.kAssemblyDocumentObject),
    )
    raw_rows = [
        ["", "", "1", "STV-500-TC", "Ổ bi 6205 ISO 15", "2", ""],
        ["", "", "2", "STV-500-02", "Trục chính", "1", ""],
        ["", "", "3", "STV-500-05", "Bạc lót", "2", ""],
        ["", "", "4", "STV-500-10-00", "Cụm nắp ổ", "1", ""],
    ]
    pl = MockPartsList(
        ["A", "B", "ITEM", "PART NUMBER", "SUBJECT", "QTY", "NOTE"],
        raw_rows,
        ref_doc=asm_model,
    )
    app, dwg_doc, sheet = _make_mock_drawing_app(
        sheet_name="Bang ke:2",
        width_cm=21.0,
        height_cm=29.7,
        tb_name="KTM BK",
        parts_lists=MockPartsLists([pl]),
        model_doc=asm_model,
    )

    res = inv_drawing_package.format_parts_list_tcvn(app, dwg_doc, sheet_name="Bang ke:2", parts_list_index=1)
    assert res["ok"] is True
    assert res["mode"] == "bang_ke_top_down"
    assert res["bom_overrides_saved"] is True
    assert pl.bom_saved is True
    assert pl.TableDirection == int(TableDirectionEnum.kTopDownDirection)
    assert pl.HeadingPlacement == int(HeadingPlacementEnum.kHeadingAtTop)
    assert pl.DataTextStyle.Name == "TCVN 2.5"

    # Verify STV C09 §6.1 TCVN 3824 column titles & widths converted mm -> cm (6, 8, 8, 70, 63, 10, 22 mm)
    expected_titles = ["Khổ giấy", "Miền", "Vị trí", "Ký hiệu", "Tên gọi", "Số lượng", "Chú thích"]
    expected_widths_cm = [0.6, 0.8, 0.8, 7.0, 6.3, 1.0, 2.2]
    for i, (t, w_cm) in enumerate(zip(expected_titles, expected_widths_cm), start=1):
        col = pl.PartsListColumns.Item(i)
        assert col.Title == t
        assert math.isclose(col.Width, w_cm, rel_tol=1e-6)
    assert pl.PartsListColumns.Item(3).ValueHorizontalJustification == int(HorizontalTextAlignmentEnum.kAlignTextCenter)
    assert pl.PartsListColumns.Item(5).ValueHorizontalJustification == int(HorizontalTextAlignmentEnum.kAlignTextLeft)

    # Verify MODIFY_BK rows: TAI LIEU block + 3 group sections + sequential item renumbering 1..4
    assert res["group_counts"] == {"assembly": 1, "part": 2, "purchased": 1}
    assert res["sections_inserted"] == ["TÀI LIỆU", "ĐƠN VỊ LẮP", "CHI TIẾT", "CHI TIẾT MUA SẴN"]

    rows_text = [
        [pl.PartsListRows.Item(r).Item(c).Value for c in (3, 4, 5, 6)]
        for r in range(1, pl.PartsListRows.Count + 1)
    ]
    # Row 1: TAI LIEU header; Row 3: <Part Number>.BL + <Subject>, Item & Qty blank
    assert rows_text[0] == ["", "", "TÀI LIỆU", ""]
    assert rows_text[2] == ["", "STV-500-00.BL", "Cụm trục truyền động", ""]
    # Verify data rows kept their renumbered items 1..4 in group order (00 -> 02 -> 05 -> TC)
    data_rows = [r for r in rows_text if r[0] != ""]
    assert data_rows == [
        ["1", "STV-500-10-00", "Cụm nắp ổ", "1"],
        ["2", "STV-500-02", "Trục chính", "1"],
        ["3", "STV-500-05", "Bạc lót", "2"],
        ["4", "STV-500-TC", "Ổ bi 6205 ISO 15", "2"],
    ]
    # Verify all header/spacer rows have empty Item and Quantity
    for r in rows_text:
        if not r[1]:
            assert r[0] == "" and r[3] == ""


def test_add_parts_list_and_auto_balloons() -> None:
    asm_model = _make_mock_model_doc(
        subject="Cụm bàn gá",
        part_number="STV-600-00",
        doc_type=int(DocumentTypeEnum.kAssemblyDocumentObject),
    )
    app, dwg_doc, sheet = _make_mock_drawing_app(
        sheet_name="Ban ve lap-A3:3",
        width_cm=42.0,
        height_cm=29.7,
        tb_name="KTM BL",
        model_doc=asm_model,
    )
    pl_res = inv_drawing_package.add_parts_list(
        app,
        dwg_doc,
        "Front",
        level="structured",
        format_tcvn=True,
    )
    assert pl_res["ok"] is True
    assert pl_res["level_enum"] == int(PartsListLevelEnum.kStructured)
    assert sheet.PartsLists.Count == 1
    assert pl_res["tcvn_format"]["mode"] == "ban_ve_lap_bottom_up"

    bl_res = inv_drawing_package.add_auto_balloons(
        app,
        dwg_doc,
        "Front",
        balloon_type="linear",
        targets=[
            {"target_point_mm": [80.0, 200.0], "balloon_point_mm": [160.0, 220.0]},
            {"target_point_mm": [90.0, 180.0], "balloon_point_mm": [160.0, 200.0]},
        ],
    )
    assert bl_res["ok"] is True
    assert bl_res["balloon_count"] == 2
    assert sheet.Balloons.Item(1).balloon_type == int(BalloonTypeEnum.kLinearBalloonType)
    assert sheet.Balloons.add_calls[0]["points_cm"] == [(16.0, 22.0), (8.0, 20.0)]


# ---------------------------------------------------------------------------
# 4. 2D Drawing QA & STV C10 Pre-Release Review (`inv_drawing_review`)
# ---------------------------------------------------------------------------


def test_drawing_review_clean_pass_and_blocked_violations(tmp_path: Path) -> None:
    # A. Clean compliant TCVN drawing -> PASS with score 100
    app_ok, dwg_ok, _sheet_ok = _make_mock_drawing_app()
    rep_ok = inv_drawing_review.review_drawing(
        app_ok,
        dwg_ok,
        output_dir=tmp_path,
        basename="clean_part",
        workspace_root=tmp_path,
    )
    assert rep_ok["status"] == "pass"
    assert rep_ok["score"] == 100
    assert rep_ok["issues"] == []
    assert Path(rep_ok["report_path"]).is_file()

    # B. Colliding view vs titleblock + missing <SUBJECT> + disallowed ISO 2768-mK -> BLOCKED
    bad_model = _make_mock_model_doc(subject="", part_number="STV-BAD-01", material="Thép C45 TCVN 1766-75")
    colliding_view = SimpleNamespace(
        Name="Front",
        ViewType=10501,
        Scale=1.0,
        ScaleString="1:1",
        Left=25.0,  # 250 mm (intrudes into KTM titleblock 230..415 mm, y=5..60 mm)
        Top=10.0,   # 100 mm
        Width=12.0, # 120 mm -> right 370 mm
        Height=8.0, # 80 mm -> bottom 20 mm (collides with KTM top 60 mm!)
        DrawingCurves=MockCOMCollection([]),
        ReferencedDocumentDescriptor=SimpleNamespace(ReferencedDocument=bad_model),
    )
    bad_note = SimpleNamespace(
        Text="YÊU CẦU KỸ THUẬT:\n1. Dung sai chung theo ISO 2768-mK.",
        FormattedText="1. Dung sai chung theo ISO 2768-mK.",
        RangeBox=MockBox2d(23.5, 6.5, 40.0, 9.0),
    )
    app_bad, dwg_bad, _sheet_bad = _make_mock_drawing_app(
        views=[colliding_view],
        general_notes=[bad_note],
        model_doc=bad_model,
    )
    rep_bad = inv_drawing_review.review_drawing(app_bad, dwg_bad)
    assert rep_bad["status"] == "blocked"
    issue_codes = {item["code"] for item in rep_bad["issues"]}
    assert "DRAWING_VIEW_TITLEBLOCK_COLLISION" in issue_codes
    assert "DRAWING_MISSING_SUBJECT" in issue_codes
    assert "DRAWING_FORBIDDEN_STANDARD_CODE" in issue_codes
    assert rep_bad["score"] < 50


def test_drawing_review_pdf_audit_graceful_and_mocked_fitz(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pdf_file = tmp_path / "sample.pdf"
    pdf_file.write_bytes(b"%PDF-1.4\n1 0 obj<<>>endobj\n%%EOF\n")

    # 1. Graceful degradation when fitz is unavailable
    monkeypatch.setattr(inv_drawing_review, "_try_import_fitz", lambda: None)
    degraded = inv_drawing_review.audit_pdf_document(pdf_file)
    assert degraded["ok"] is True
    assert degraded["status"] == "warn"
    assert degraded["pymupdf_available"] is False

    # 2. Mocked fitz verifying dimensions, text overlap, Vietnamese UTF-8, and PNG rasterization
    class MockPixmap:
        def save(self, out_path: str) -> None:
            Path(out_path).write_bytes(b"\x89PNG\r\n\x1a\nMOCKPNG")

    class MockPage:
        def __init__(self) -> None:
            self.rect = SimpleNamespace(width=1190.55, height=841.89)  # A3 landscape pt

        def get_text(self, _mode: str) -> dict[str, Any]:
            return {
                "blocks": [
                    {
                        "lines": [
                            {
                                "spans": [
                                    {"text": "Giá đỡ động cơ", "bbox": [100.0, 100.0, 220.0, 114.0], "font": "ArialMT", "size": 10.0},
                                    {"text": "Ø40 H7", "bbox": [210.0, 102.0, 260.0, 114.0], "font": "ArialMT", "size": 10.0},
                                ]
                            }
                        ]
                    }
                ]
            }

        def get_drawings(self) -> list[Any]:
            return [{}]

        def get_images(self) -> list[Any]:
            return []

        def get_pixmap(self, dpi: int = 150) -> MockPixmap:
            return MockPixmap()

    class MockFitzDoc:
        def __enter__(self) -> "MockFitzDoc":
            return self

        def __exit__(self, *_a: Any) -> None:
            pass

        def __len__(self) -> int:
            return 1

        def __iter__(self):
            return iter([MockPage()])

    monkeypatch.setattr(
        inv_drawing_review,
        "_try_import_fitz",
        lambda: SimpleNamespace(open=lambda _p: MockFitzDoc()),
    )
    audited = inv_drawing_review.audit_pdf_document(
        pdf_file,
        render_png_dir=tmp_path / "pngs",
        basename="sample",
        workspace_root=tmp_path,
    )
    assert audited["ok"] is True
    assert audited["status"] == "warn"  # overlap between "Giá đỡ động cơ" and "Ø40 H7"
    assert len(audited["overlaps"]) == 1
    assert audited["vietnamese_glyph_check"]["vietnamese_chars_detected"] is True
    assert audited["vietnamese_glyph_check"]["status"] == "pass"
    assert len(audited["rendered_pngs"]) == 1
    assert Path(audited["rendered_pngs"][0]).is_file()


# ---------------------------------------------------------------------------
# 5. Multi-Format Release Package & MCP Registry + 0 UNKNOWN Policy Check
# ---------------------------------------------------------------------------


def test_build_drawing_package_manifest_and_exports(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    app, dwg_doc, _sheet = _make_mock_drawing_app()
    # Avoid PyMuPDF missing-parser warning masking a clean pass check, or accept warn/pass cleanly
    monkeypatch.setattr(inv_drawing_review, "_try_import_fitz", lambda: None)

    manifest = inv_drawing_package.build_drawing_package(
        app,
        dwg_doc,
        tmp_path / "release_pkg",
        basename="STV-2026-01",
        export_pdf=True,
        export_dxf=True,
        export_dwg=True,
        run_review=True,
        format_parts_list=True,
        workspace_root=tmp_path,
    )
    assert manifest["ok"] is True
    assert manifest["status"] in {"pass", "warn"}
    assert Path(manifest["manifest_path"]).name == "drawing_package_manifest.json"
    assert Path(manifest["manifest_path"]).is_file()
    for fmt in ("idw", "pdf", "dxf", "dwg", "review_report"):
        assert manifest["artifacts"][fmt]["ok"] is True
        assert Path(manifest["artifacts"][fmt]["path"]).is_file()

    persisted = json.loads(Path(manifest["manifest_path"]).read_text(encoding="utf-8"))
    assert persisted["basename"] == "STV-2026-01"


def test_phase2b_mcp_registry_and_zero_unknown_policy() -> None:
    reg = server.build_registry()
    registered = set(reg.names())

    expected_phase2b = {
        "inv_add_datum_identifier",
        "inv_add_feature_control_frame",
        "inv_add_surface_texture_symbol",
        "inv_add_leader_note",
        "inv_apply_gdt_annotations",
        "inv_extract_tolerances",
        "inv_format_parts_list_tcvn",
        "inv_add_parts_list",
        "inv_add_balloons",
        "inv_build_drawing_package",
        "inv_review_drawing",
    }
    assert expected_phase2b <= registered

    # Assert ZERO UNKNOWN tools across the ENTIRE MCP registry (fail-closed policy)
    unknown_tools = [
        name for name in sorted(registered) if policy.classify(name)[0] is policy.Effect.UNKNOWN
    ]
    assert unknown_tools == [], f"Unclassified tools found in policy.py: {unknown_tools}"

    # Verify conditional read/write classification on Phase 2B inspection/review tools
    assert policy.classify("inv_extract_tolerances", {})[0] is policy.Effect.READ
    assert policy.classify("inv_extract_tolerances", {"csv_output_path": "out.csv"})[0] is policy.Effect.WRITE
    assert policy.classify("inv_review_drawing", {})[0] is policy.Effect.READ
    assert policy.classify("inv_review_drawing", {"output_dir": "reviews"})[0] is policy.Effect.WRITE
    assert policy.classify("inv_format_parts_list_tcvn", {})[0] is policy.Effect.WRITE
    assert policy.classify("inv_build_drawing_package", {"output_dir": "pkg"})[0] is policy.Effect.WRITE
