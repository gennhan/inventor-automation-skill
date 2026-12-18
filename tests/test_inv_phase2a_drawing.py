"""Phase 2A mocked unit tests: TCVN 2D drawing spec, STV v1.1.0 adapter, COM views/annotations, PDF export, and MCP policy."""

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

import inv_drawing  # noqa: E402
import inv_drawing_spec  # noqa: E402
import policy  # noqa: E402
import server  # noqa: E402
from inv_enums import (  # noqa: E402
    Curve2dTypeEnum,
    DecimalMarkerTypeEnum,
    DocumentTypeEnum,
    DrawingEdgeTypeEnum,
    DrawingSheetSizeEnum,
    DrawingViewStyleEnum,
    DrawingViewTypeEnum,
    PDF_TRANSLATOR_CLSID,
    PROPERTY_SET_DESIGN_TRACKING_FMTID,
    PROPERTY_SET_DESIGN_TRACKING_NAME,
    PROPERTY_SET_SUMMARY_FMTID,
    PROPERTY_SET_SUMMARY_NAME,
    PROPERTY_SET_USER_DEFINED_FMTID,
    PROPERTY_SET_USER_DEFINED_NAME,
    PageOrientationTypeEnum,
    PrintRangeEnum,
    ViewOrientationTypeEnum,
)


# ---------------------------------------------------------------------------
# Lightweight 1-Based Inventor Drawing COM Mocks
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

    def Add(self, item: Any) -> None:
        self._items.append(item)


class MockPoint2d:
    def __init__(self, x: float, y: float) -> None:
        self.X = float(x)
        self.Y = float(y)


class MockProperty:
    def __init__(self, name: str, value: Any, prop_id: int | None = None) -> None:
        self.Name = name
        self.DisplayName = name
        self.Value = value
        self.PropId = prop_id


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
        txn = MockTransaction(name)
        self.transactions.append(txn)
        return txn


class MockNameValueMap:
    """Mock simulating real Inventor NameValueMap (1-based Name(idx), throws on duplicate Add)."""

    def __init__(self, initial: dict[str, Any] | None = None) -> None:
        self._keys: list[str] = []
        self._data: dict[str, Any] = {}
        for k, v in (initial or {}).items():
            self._keys.append(k)
            self._data[k] = v

    @property
    def Count(self) -> int:
        return len(self._keys)

    def Name(self, idx: int) -> str:
        if idx < 1 or idx > len(self._keys):
            raise IndexError(idx)
        return self._keys[idx - 1]

    def Add(self, key: str, value: Any) -> None:
        if key in self._data:
            raise RuntimeError(f"Duplicate key '{key}' in NameValueMap.Add()")
        self._keys.append(key)
        self._data[key] = value

    def Remove(self, key: str) -> None:
        if key in self._data:
            self._keys.remove(key)
            del self._data[key]

    @property
    def Value(self) -> dict[str, Any]:
        return dict(self._data)


def _make_model_doc(
    *,
    display_name: str = "Bracket.ipt",
    full_file_name: str = r"D:\Work\Bracket.ipt",
    doc_type: int = int(DocumentTypeEnum.kPartDocumentObject),
    subject: str = "GIA DO TRUC",
    part_number: str = "01.02.001",
    stock_number: str = "STV-01",
    material: str = "Thép C45 TCVN 1766-75",
    project: str = "MAY CAT",
    description: str = "Chi tiet gia do",
    size_mm: tuple[float, float, float] = (120.0, 80.0, 40.0),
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
            MockProperty("Project", project, prop_id=7),
            MockProperty("Material", material, prop_id=20),
            MockProperty("Description", description, prop_id=29),
            MockProperty("Stock Number", stock_number, prop_id=55),
        ],
    )
    custom_ps = MockPropertySet(
        PROPERTY_SET_USER_DEFINED_NAME,
        PROPERTY_SET_USER_DEFINED_FMTID,
        [],
    )
    dx_cm, dy_cm, dz_cm = (v / 10.0 for v in size_mm)
    body = SimpleNamespace(
        Name="Solid1",
        IsSolid=True,
        RangeBox=SimpleNamespace(
            MinPoint=SimpleNamespace(X=0.0, Y=0.0, Z=0.0),
            MaxPoint=SimpleNamespace(X=dx_cm, Y=dy_cm, Z=dz_cm),
        ),
    )
    return SimpleNamespace(
        DisplayName=display_name,
        FullFileName=full_file_name,
        DocumentType=doc_type,
        PropertySets=MockCOMCollection([summary_ps, design_ps, custom_ps]),
        ComponentDefinition=SimpleNamespace(SurfaceBodies=MockCOMCollection([body])),
    )


class MockDrawingSketch:
    def __init__(self) -> None:
        self.Name = "SectionSketch1"
        self.edited = False
        self.exited = False
        self.lines_added: list[tuple[MockPoint2d, MockPoint2d]] = []
        self.SketchLines = SimpleNamespace(AddByTwoPoints=self._add_line)

    def _add_line(self, p1: MockPoint2d, p2: MockPoint2d) -> Any:
        self.lines_added.append((p1, p2))
        return SimpleNamespace(StartPoint=p1, EndPoint=p2)

    def Edit(self) -> None:
        self.edited = True

    def ExitEdit(self) -> None:
        self.exited = True

    def SheetToSketchSpace(self, pt: MockPoint2d) -> MockPoint2d:
        return MockPoint2d(pt.X, pt.Y)


class MockDrawingView:
    def __init__(
        self,
        name: str,
        model_doc: Any,
        position_cm: MockPoint2d,
        scale: float,
        view_type: int,
        view_style: int,
        *,
        width_cm: float = 8.0,
        height_cm: float = 6.0,
        curves: list[Any] | None = None,
    ) -> None:
        self.Name = name
        self.ViewType = view_type
        self.ViewStyle = view_style
        self.Scale = float(scale)
        self.ScaleString = f"{scale:g}"
        self.Position = position_cm
        self.Center = position_cm
        self.Width = width_cm
        self.Height = height_cm
        self.Left = position_cm.X - width_cm / 2.0
        self.Top = position_cm.Y + height_cm / 2.0
        self.ShowLabel = False
        self.Label = SimpleNamespace(FormattedText="")
        self.ShowTangentEdges = True
        self.DisplayThreadFeatures = True
        self.Aligned = True
        self.Reversed = False
        self.DisplayFullBoundary = True
        self.DisplayConnectionLine = True
        self.ReferencedDocumentDescriptor = SimpleNamespace(ReferencedDocument=model_doc)
        self._curves = MockCOMCollection(curves or [])
        self._sketches: list[MockDrawingSketch] = []
        self.Sketches = SimpleNamespace(Add=self._add_sketch)

    def _add_sketch(self) -> MockDrawingSketch:
        sk = MockDrawingSketch()
        self._sketches.append(sk)
        return sk

    def DrawingCurves(self, _model_obj: Any = None) -> MockCOMCollection:
        return self._curves

    def ReverseDirection(self) -> None:
        self.Reversed = True


class MockSheet:
    def __init__(
        self,
        parent: Any,
        name: str,
        size_enum: int,
        orient_enum: int,
        width_cm: float,
        height_cm: float,
        border_name: str,
        title_block_name: str,
        *,
        default_curves: list[Any] | None = None,
    ) -> None:
        self.Parent = parent
        self.Name = name
        self.Size = size_enum
        self.Orientation = orient_enum
        self.Width = width_cm
        self.Height = height_cm
        self.Border = SimpleNamespace(
            Name=border_name,
            Definition=SimpleNamespace(Name=border_name),
        )
        tb_w_cm = min(18.5, width_cm - 2.5)
        self.TitleBlock = SimpleNamespace(
            Name=title_block_name,
            Definition=SimpleNamespace(Name=title_block_name),
            RangeBox=SimpleNamespace(
                MinPoint=MockPoint2d(width_cm - 0.5 - tb_w_cm, 0.5),
                MaxPoint=MockPoint2d(width_cm - 0.5, 6.0),
            ),
        )
        self.deleted = False
        self.updated = False
        self._default_curves = default_curves or []
        self._views: list[MockDrawingView] = []
        self.view_calls: list[dict[str, Any]] = []
        self.centermarks_calls: list[dict[str, Any]] = []
        self.centerlines_calls: list[dict[str, Any]] = []
        self.retrieve_calls: list[str] = []
        self.arrange_calls: int = 0
        self.hole_note_calls: list[dict[str, Any]] = []
        self.general_note_calls: list[dict[str, Any]] = []

        self.DrawingViews = self._build_drawing_views()
        self.Centermarks = SimpleNamespace(Add=self._add_centermark)
        self.Centerlines = SimpleNamespace(AddBisector=self._add_bisector)
        self.DrawingDimensions = SimpleNamespace(
            GeneralDimensions=SimpleNamespace(Retrieve=self._retrieve_dims),
            Arrange=self._arrange_dims,
        )
        self.DrawingNotes = SimpleNamespace(
            GeneralNotes=SimpleNamespace(
                AddFitted=self._add_general_note_fitted,
                AddByRectangle=self._add_general_note_rect,
            ),
            HoleThreadNotes=SimpleNamespace(Add=self._add_hole_note),
        )

    def _build_drawing_views(self) -> Any:
        sheet = self

        class _Views(MockCOMCollection):
            def AddBaseView(
                self,
                model: Any,
                pos: MockPoint2d,
                scale: float,
                orient: int,
                style: int,
            ) -> MockDrawingView:
                sheet.view_calls.append(
                    {
                        "method": "AddBaseView",
                        "pos_cm": (pos.X, pos.Y),
                        "scale": scale,
                        "orientation": orient,
                        "style": style,
                    }
                )
                v = MockDrawingView(
                    f"VIEW{len(self._items) + 1}",
                    model,
                    pos,
                    scale,
                    int(DrawingViewTypeEnum.kStandardDrawingViewType),
                    style,
                    curves=list(sheet._default_curves),
                )
                self._items.append(v)
                sheet._views.append(v)
                return v

            def AddProjectedView(
                self,
                parent_view: MockDrawingView,
                pos: MockPoint2d,
                style: int,
                scale: float | None = None,
            ) -> MockDrawingView:
                eff_scale = scale if scale is not None else parent_view.Scale
                sheet.view_calls.append(
                    {
                        "method": "AddProjectedView",
                        "parent": parent_view.Name,
                        "pos_cm": (pos.X, pos.Y),
                        "style": style,
                        "scale": eff_scale,
                    }
                )
                v = MockDrawingView(
                    f"VIEW{len(self._items) + 1}",
                    parent_view.ReferencedDocumentDescriptor.ReferencedDocument,
                    pos,
                    eff_scale,
                    int(DrawingViewTypeEnum.kProjectedDrawingViewType),
                    style,
                    curves=list(sheet._default_curves),
                )
                self._items.append(v)
                sheet._views.append(v)
                return v

            def AddSectionView(
                self,
                parent_view: MockDrawingView,
                sketch: MockDrawingSketch,
                pos: MockPoint2d,
                style: int,
                scale: float,
                show_label: bool = True,
                name: str = "A",
                reserved: bool = False,
                full_depth: bool = True,
                section_depth: float | None = None,
            ) -> MockDrawingView:
                sheet.view_calls.append(
                    {
                        "method": "AddSectionView",
                        "parent": parent_view.Name,
                        "sketch_lines_cm": [
                            ((p1.X, p1.Y), (p2.X, p2.Y)) for p1, p2 in sketch.lines_added
                        ],
                        "pos_cm": (pos.X, pos.Y),
                        "style": style,
                        "scale": scale,
                        "show_label": show_label,
                        "name": name,
                        "reserved": reserved,
                        "full_depth": full_depth,
                        "section_depth_cm": section_depth,
                    }
                )
                v = MockDrawingView(
                    f"SECTION_{name}",
                    parent_view.ReferencedDocumentDescriptor.ReferencedDocument,
                    pos,
                    scale,
                    int(DrawingViewTypeEnum.kSectionDrawingViewType),
                    style,
                )
                v.ShowLabel = show_label
                self._items.append(v)
                sheet._views.append(v)
                return v

            def AddDetailView(
                self,
                parent_view: MockDrawingView,
                pos: MockPoint2d,
                style: int,
                circular_fence: bool,
                fence_pt1: MockPoint2d,
                fence_arg2: Any,
                attach_point: Any,
                scale: float,
                show_label: bool,
                name: str,
                reserved: bool,
            ) -> MockDrawingView:
                sheet.view_calls.append(
                    {
                        "method": "AddDetailView",
                        "parent": parent_view.Name,
                        "pos_cm": (pos.X, pos.Y),
                        "style": style,
                        "circular_fence": circular_fence,
                        "fence_center_cm": (fence_pt1.X, fence_pt1.Y),
                        "fence_arg2": (
                            (fence_arg2.X, fence_arg2.Y)
                            if isinstance(fence_arg2, MockPoint2d)
                            else fence_arg2
                        ),
                        "attach_point": attach_point,
                        "scale": scale,
                        "show_label": show_label,
                        "name": name,
                        "reserved": reserved,
                    }
                )
                v = MockDrawingView(
                    f"DETAIL_{name}",
                    parent_view.ReferencedDocumentDescriptor.ReferencedDocument,
                    pos,
                    scale,
                    int(DrawingViewTypeEnum.kDetailDrawingViewType),
                    style,
                )
                v.ShowLabel = show_label
                self._items.append(v)
                sheet._views.append(v)
                return v

        return _Views([])

    def Activate(self) -> None:
        self.Parent.ActiveSheet = self

    def Delete(self, _retain: bool = False) -> None:
        self.deleted = True
        if self in self.Parent.Sheets._items:
            self.Parent.Sheets._items.remove(self)

    def Update(self) -> None:
        self.updated = True

    def CreateGeometryIntent(self, geom: Any, intent: Any = None) -> Any:
        return SimpleNamespace(Geometry=geom, Intent=intent)

    def _add_centermark(self, intent: Any, ext_vis: bool = True, at_punch: bool = False) -> Any:
        self.centermarks_calls.append({"intent": intent, "ext_vis": ext_vis, "at_punch": at_punch})
        return SimpleNamespace(Intent=intent)

    def _add_bisector(self, intent1: Any, intent2: Any) -> Any:
        self.centerlines_calls.append({"intent1": intent1, "intent2": intent2})
        return SimpleNamespace(Intent1=intent1, Intent2=intent2)

    def _retrieve_dims(self, view: Any) -> MockCOMCollection:
        self.retrieve_calls.append(view.Name)
        return MockCOMCollection([SimpleNamespace(Name=f"{view.Name}_Dim1"), SimpleNamespace(Name=f"{view.Name}_Dim2")])

    def _arrange_dims(self, _dims_col: Any) -> None:
        self.arrange_calls += 1

    def _add_hole_note(self, pos: MockPoint2d, curve: Any, linear_dia: bool = False) -> Any:
        self.hole_note_calls.append({"pos_cm": (pos.X, pos.Y), "curve": curve, "linear_dia": linear_dia})
        return SimpleNamespace(Text="4x Ø10 THRU")

    def _add_general_note_fitted(self, pos: MockPoint2d, text: str, style: Any = None) -> Any:
        self.general_note_calls.append(
            {
                "method": "AddFitted",
                "pos_cm": (pos.X, pos.Y),
                "formatted_text": text,
                "text_style": getattr(style, "Name", None) if style is not None else None,
            }
        )
        return SimpleNamespace(Text=text.replace("<Br/>", "\n"))

    def _add_general_note_rect(
        self, c1: MockPoint2d, c2: MockPoint2d, text: str, style: Any = None
    ) -> Any:
        self.general_note_calls.append(
            {
                "method": "AddByRectangle",
                "c1_cm": (c1.X, c1.Y),
                "c2_cm": (c2.X, c2.Y),
                "formatted_text": text,
                "text_style": getattr(style, "Name", None) if style is not None else None,
            }
        )
        return SimpleNamespace(Text=text.replace("<Br/>", "\n"))


def _make_ttcn_drawing_doc(
    *,
    is_ttcn: bool = True,
    first_angle: bool = True,
    default_curves: list[Any] | None = None,
) -> Any:
    doc = SimpleNamespace(
        DocumentType=int(DocumentTypeEnum.kDrawingDocumentObject),
        DisplayName="Drawing1.idw",
        FullFileName="",
        saved_paths=[],
    )

    if is_ttcn:
        sheets_list = [
            MockSheet(doc, "Danh ke:1", int(DrawingSheetSizeEnum.kA3DrawingSheetSize), int(PageOrientationTypeEnum.kLandscapePageOrientation), 42.0, 29.7, "KV", "Danh muc bang ke DK", default_curves=default_curves),
            MockSheet(doc, "Bang ke:2", int(DrawingSheetSizeEnum.kA4DrawingSheetSize), int(PageOrientationTypeEnum.kPortraitPageOrientation), 21.0, 29.7, "KV", "KTM BK", default_curves=default_curves),
            MockSheet(doc, "Ban ve lap-A3:3", int(DrawingSheetSizeEnum.kA3DrawingSheetSize), int(PageOrientationTypeEnum.kLandscapePageOrientation), 42.0, 29.7, "KV", "KTM BL", default_curves=default_curves),
            MockSheet(doc, "Ban ve nguyen ly-A3:4", int(DrawingSheetSizeEnum.kA3DrawingSheetSize), int(PageOrientationTypeEnum.kLandscapePageOrientation), 42.0, 29.7, "KV", "Ban ve nguyen ly BS", default_curves=default_curves),
            MockSheet(doc, "BVCT-A4:5", int(DrawingSheetSizeEnum.kA4DrawingSheetSize), int(PageOrientationTypeEnum.kPortraitPageOrientation), 21.0, 29.7, "KV", "KTM", default_curves=default_curves),
        ]
        std_style = SimpleNamespace(
            Name="TCVN",
            FirstAngleProjection=first_angle,
            DecimalMarkerType=int(DecimalMarkerTypeEnum.kCommaDecimalMarker),
        )
        text_styles = MockCOMCollection(
            [
                SimpleNamespace(Name="TCVN 2"),
                SimpleNamespace(Name="TCVN 2.5"),
                SimpleNamespace(Name="TCVN 2.5 (YCKT)"),
                SimpleNamespace(Name="TCVN 3.5"),
            ]
        )
    else:
        sheets_list = [
            MockSheet(doc, "Sheet:1", int(DrawingSheetSizeEnum.kA3DrawingSheetSize), int(PageOrientationTypeEnum.kLandscapePageOrientation), 42.0, 29.7, "Default Border", "ISO", default_curves=default_curves),
        ]
        std_style = SimpleNamespace(
            Name="Default Standard (ISO)",
            FirstAngleProjection=first_angle,
            DecimalMarkerType=int(DecimalMarkerTypeEnum.kPeriodDecimalMarker),
        )
        text_styles = MockCOMCollection([SimpleNamespace(Name="Note Text (ISO)")])

    doc.Sheets = MockCOMCollection(sheets_list)
    doc.ActiveSheet = sheets_list[0]
    doc.StylesManager = SimpleNamespace(
        ActiveStandardStyle=std_style,
        StandardStyles=MockCOMCollection([std_style]),
        TextStyles=text_styles,
    )
    doc.BorderDefinitions = MockCOMCollection([SimpleNamespace(Name="KV")])
    doc.TitleBlockDefinitions = MockCOMCollection(
        [
            SimpleNamespace(Name="KTM"),
            SimpleNamespace(Name="KTM BL"),
            SimpleNamespace(Name="KTM BK"),
        ]
    )

    def _save_as(path_str: str, _copy: bool = False) -> None:
        p = Path(path_str)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"INVENTOR-IDW-MOCK")
        doc.FullFileName = str(p)
        doc.saved_paths.append(str(p))

    doc.SaveAs = _save_as
    doc.Save = lambda: _save_as(doc.FullFileName)
    doc.Update2 = lambda _accept=True: True
    return doc


def _make_mock_app(
    tmp_path: Path,
    *,
    create_ttcn_file: bool = True,
    first_angle_in_template: bool = True,
    default_curves: list[Any] | None = None,
    open_docs: list[Any] | None = None,
) -> tuple[Any, dict[str, Any]]:
    tpl_dir = tmp_path / "Templates"
    tpl_dir.mkdir(parents=True, exist_ok=True)
    if create_ttcn_file:
        (tpl_dir / "TTCN-Arial - Inventor 2021.idw").write_bytes(b"ttcn-tpl")
    (tpl_dir / "ISO.idw").write_bytes(b"iso-tpl")

    state: dict[str, Any] = {
        "added_templates": [],
        "pdf_options_captured": None,
        "pdf_clsid_called": None,
    }

    docs_list = list(open_docs or [])

    class _MockDocuments(MockCOMCollection):
        def Add(self, doc_type: int, template_path: str, _visible: bool = True) -> Any:
            state["added_templates"].append((doc_type, template_path))
            is_ttcn = Path(template_path).name.lower() == "ttcn-arial - inventor 2021.idw"
            ddoc = _make_ttcn_drawing_doc(
                is_ttcn=is_ttcn,
                first_angle=first_angle_in_template,
                default_curves=default_curves,
            )
            self._items.append(ddoc)
            app.ActiveDocument = ddoc
            return ddoc

        def Open(self, path_str: str, _visible: bool = False) -> Any:
            mdoc = _make_model_doc(display_name=Path(path_str).name, full_file_name=path_str)
            self._items.append(mdoc)
            return mdoc

    class _MockPdfTranslator:
        ClassIdString = PDF_TRANSLATOR_CLSID
        DisplayName = "Translator: PDF"
        Activated = True

        def HasSaveCopyAsOptions(self, _doc: Any, _ctx: Any, options: MockNameValueMap) -> bool:
            # Pre-populate keys just like real Inventor 2021 PDF Translator so _set_nvm_option overwrite is tested!
            options.Add("All_Color_AS_Black", 0)
            options.Add("Remove_Line_Weights", 1)
            options.Add("Vector_Resolution", 150)
            options.Add("Sheet_Range", int(PrintRangeEnum.kPrintCurrentSheet))
            return True

        def SaveCopyAs(self, _doc: Any, _ctx: Any, options: MockNameValueMap, data_medium: Any) -> None:
            state["pdf_options_captured"] = options.Value
            out_path = Path(data_medium.FileName)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_bytes(b"%PDF-1.4\n%MOCK-TCVN\n%%EOF\n")

    pdf_addin = _MockPdfTranslator()

    class _MockAddIns(MockCOMCollection):
        def ItemById(self, clsid: str) -> Any:
            if clsid.lower() == PDF_TRANSLATOR_CLSID.lower():
                state["pdf_clsid_called"] = clsid
                return pdf_addin
            raise KeyError(clsid)

    app = SimpleNamespace(
        SilentOperation=False,
        SoftwareVersion=SimpleNamespace(Major=25, Minor=0, DisplayName="Autodesk Inventor 2021"),
        FileOptions=SimpleNamespace(TemplatesPath=str(tpl_dir)),
        Documents=_MockDocuments(docs_list),
        ActiveDocument=docs_list[0] if docs_list else None,
        TransactionManager=MockTransactionManager(),
        TransientGeometry=SimpleNamespace(CreatePoint2d=lambda x, y: MockPoint2d(x, y)),
        TransientObjects=SimpleNamespace(
            CreateTranslationContext=lambda: SimpleNamespace(Type=0),
            CreateNameValueMap=lambda: MockNameValueMap(),
            CreateDataMedium=lambda: SimpleNamespace(FileName=""),
            CreateObjectCollection=lambda: MockCOMCollection([]),
        ),
        ApplicationAddIns=_MockAddIns([pdf_addin]),
    )
    return app, state


# ---------------------------------------------------------------------------
# 1. STV v1.1.0 Read-Only Adapter, Scale Selection & General Tolerance Tests
# ---------------------------------------------------------------------------


def test_stv_standards_readonly_c01_c02_a05_and_script_lookup() -> None:
    assert inv_drawing_spec.load_stv_version() == "1.1.0"

    # Paper sizes & margins parsed dynamically from standards/references/C01
    c01 = inv_drawing_spec.load_stv_paper_formats()
    assert set(c01["formats"].keys()) == {"A0", "A1", "A2", "A3", "A4"}
    assert c01["formats"]["A4"]["short_mm"] == 210.0
    assert c01["formats"]["A4"]["long_mm"] == 297.0
    assert c01["formats"]["A4"]["default_orientation"] == "portrait"
    assert c01["formats"]["A3"]["short_mm"] == 297.0
    assert c01["formats"]["A3"]["long_mm"] == 420.0
    assert c01["formats"]["A3"]["default_orientation"] == "landscape"
    assert c01["margins_mm"] == {"left": 20.0, "right": 5.0, "top": 5.0, "bottom": 5.0}
    assert c01["title_block_mm"] == {"width": 185.0, "height": 55.0}

    # Preferred 1-2-5 scales parsed dynamically from standards/references/C02
    c02 = inv_drawing_spec.load_stv_drawing_scales()
    preferred_labels = [item["label"] for item in c02["preferred"]]
    assert "1:1" in preferred_labels
    assert "1:2" in preferred_labels
    assert "1:5" in preferred_labels
    assert "2:1" in preferred_labels
    assert "1:2.5" not in preferred_labels  # Strictly ISO 5455 1-2-5 series
    assert any(item["label"] == "1:2.5" for item in c02["extended_tcvn"])

    # Scale auto-selection picks largest standard scale <= max_fit_scale
    pick_pref = inv_drawing_spec.select_standard_scale(0.45, allow_extended=False)
    assert pick_pref["label"] == "1:5"  # 0.2 <= 0.45 (skips 1:2.5 in strict ISO 5455 mode)
    pick_ext = inv_drawing_spec.select_standard_scale(0.45, allow_extended=True)
    assert pick_ext["label"] == "1:2.5"  # 0.4 <= 0.45 in extended TCVN 3-74 mode

    # General tolerance from STV A05 (mandatory TCVN 2263-1:2007-mk replacing ISO 2768-mK)
    a05 = inv_drawing_spec.load_stv_general_tolerance_defaults()
    assert a05["default_code"] == "TCVN 2263-1:2007-mk"
    assert a05["default_note"] == "Dung sai các kích thước còn lại cấp 12 theo TCVN 2263-1:2007-mk."
    assert inv_drawing_spec.format_tcvn_decimal(0.025) == "0,025"

    # Live read-only STV script --json call (-B, zero bytecode pollution)
    fit_res = inv_drawing_spec.query_stv_script("fit_lookup", "40", "H7/g6")
    assert fit_res["ok"] is True
    assert fit_res["data"]["hole"]["upper_um"] == 25.0
    assert fit_res["data"]["shaft"]["upper_um"] == -9.0


def test_validate_drawing_spec_blocks_fabricated_tcvn_2263_and_third_angle() -> None:
    bad_tol = inv_drawing_spec.validate_drawing_spec(
        {
            "source_model": "part.ipt",
            "standard": "TCVN",
            "projection": "first_angle",
            "technical_requirements": {"general_tolerance": "ISO 2768-mK"},
        }
    )
    assert bad_tol["ok"] is False
    assert bad_tol["status"] == "blocked"
    assert any(i["code"] == "DRAWING_FORBIDDEN_STANDARD_CODE" for i in bad_tol["issues"])

    bad_proj = inv_drawing_spec.validate_drawing_spec(
        {
            "source_model": "part.ipt",
            "standard": "TCVN",
            "projection": "third_angle",
        }
    )
    assert bad_proj["ok"] is False
    assert any(i["code"] == "DRAWING_TCVN_PROJECTION_CONFLICT" for i in bad_proj["issues"])


# ---------------------------------------------------------------------------
# 2. First-Angle Projection Layout, Y-Up Mapping & Title-Block Avoidance
# ---------------------------------------------------------------------------


def test_first_angle_layout_positions_and_titleblock_exclusion() -> None:
    # Case A: Front + Top + Left + Isometric on A3 Landscape
    layout_left = inv_drawing_spec.plan_standard_view_layout(
        [100.0, 70.0, 40.0],
        paper_size="A3",
        sheet_preset="BVCT",
        projection="first_angle",
        side_view="left",
        include_top=True,
        include_side=True,
        include_isometric=True,
    )
    assert layout_left["ok"] is True
    assert layout_left["first_angle_projection"] is True
    assert layout_left["collisions"] == []

    views = layout_left["views_by_role"]
    front = views["front"]
    top = views["top"]
    left = views["left"]
    iso = views["isometric"]

    # First-Angle rules: Top BELOW Front (aligned X); Left RIGHT of Front (aligned Y)
    assert top["center_mm"][0] == pytest.approx(front["center_mm"][0])
    assert top["center_mm"][1] < front["center_mm"][1]
    assert left["center_mm"][1] == pytest.approx(front["center_mm"][1])
    assert left["center_mm"][0] > front["center_mm"][0]
    # Isometric strictly in upper-right corner
    assert iso["center_mm"][0] > left["center_mm"][0]
    assert iso["box_mm"]["top"] <= layout_left["zones"]["working_area_mm"]["top"]

    # Every view clears bottom-right KTM title block zone (185 x 55 mm)
    tb = layout_left["zones"]["title_block_box_mm"]
    for v in layout_left["views"]:
        assert not inv_drawing_spec._boxes_overlap(v["box_mm"], tb)
        assert v["box_mm"]["bottom"] > tb["top"]

    # Case B: Front + Top + Right on A4 Portrait -> Right placed LEFT of Front
    layout_right = inv_drawing_spec.plan_standard_view_layout(
        [120.0, 90.0, 50.0],
        paper_size="A4",
        orientation="portrait",
        projection="first_angle",
        side_view="right",
        include_top=True,
        include_side=True,
        include_isometric=False,
    )
    assert layout_right["ok"] is True
    assert layout_right["scale"] == pytest.approx(0.5)  # Auto-scales down to 1:2 on A4 Portrait
    r_views = layout_right["views_by_role"]
    assert r_views["right"]["center_mm"][0] < r_views["front"]["center_mm"][0]
    assert r_views["right"]["center_mm"][1] == pytest.approx(r_views["front"]["center_mm"][1])
    assert r_views["top"]["center_mm"][1] < r_views["front"]["center_mm"][1]
    assert r_views["top"]["box_mm"]["bottom"] > layout_right["zones"]["title_block_box_mm"]["top"]


def test_yup_vs_zup_base_view_orientation_mapping() -> None:
    y_front = inv_drawing_spec.resolve_base_view_orientation("front", model_up_axis="Y")
    assert y_front["orientation_enum"] == int(ViewOrientationTypeEnum.kFrontViewOrientation)
    assert (y_front["width_axis"], y_front["height_axis"], y_front["depth_axis"]) == ("X", "Y", "Z")

    z_front = inv_drawing_spec.resolve_base_view_orientation("front", model_up_axis="Z")
    assert z_front["orientation_enum"] == int(ViewOrientationTypeEnum.kBottomViewOrientation)
    assert (z_front["width_axis"], z_front["height_axis"], z_front["depth_axis"]) == ("X", "Z", "Y")


# ---------------------------------------------------------------------------
# 3. TTCN-Arial Template Selection, Sheet Pruning & VBA Sheet Auto-Naming
# ---------------------------------------------------------------------------


def test_ttcn_template_sheet_selection_bvct_vs_ban_ve_lap_and_pruning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("INV_DRAWING_TEMPLATE", raising=False)

    # Part -> BVCT-A4:5 selected, 4 unused sheets deleted, resized to A3 Landscape keeping KV & KTM
    part_doc = _make_model_doc(doc_type=int(DocumentTypeEnum.kPartDocumentObject))
    app, state = _make_mock_app(tmp_path, create_ttcn_file=True, open_docs=[part_doc])

    ddoc_part, meta_part = inv_drawing.create_drawing_from_template(
        app,
        part_doc,
        sheet_preset="BVCT",
        sheet_size="A3",
        orientation="landscape",
        prune_unused_sheets=True,
    )
    assert meta_part["ok"] is True
    assert meta_part["template"]["is_company_template"] is True
    assert meta_part["template"]["fallback_used"] is False
    assert meta_part["sheet_preset"] == "BVCT"
    assert meta_part["active_sheet_name"] == "BVCT-A4:5"
    assert len(meta_part["pruned_sheets"]) == 4
    assert meta_part["remaining_sheet_count"] == 1
    assert ddoc_part.ActiveSheet.Size == int(DrawingSheetSizeEnum.kA3DrawingSheetSize)
    assert ddoc_part.ActiveSheet.Orientation == int(PageOrientationTypeEnum.kLandscapePageOrientation)
    assert meta_part["border_name"] == "KV"
    assert meta_part["title_block_name"] == "KTM"
    assert meta_part["standard_check"]["active_standard"] == "TCVN"
    assert meta_part["standard_check"]["first_angle_projection"] is True

    # Assembly -> auto preset resolves to Ban ve lap-A3:3 with KTM BL
    asm_doc = _make_model_doc(
        display_name="Gearbox.iam",
        doc_type=int(DocumentTypeEnum.kAssemblyDocumentObject),
        part_number="ASM-00",
        material="",
    )
    ddoc_asm, meta_asm = inv_drawing.create_drawing_from_template(
        app,
        asm_doc,
        sheet_preset="auto",
        prune_unused_sheets=True,
    )
    assert meta_asm["sheet_preset"] == "Ban ve lap"
    assert meta_asm["active_sheet_name"] == "Ban ve lap-A3:3"
    assert meta_asm["title_block_name"] == "KTM BL"
    assert meta_asm["remaining_sheet_count"] == 1
    assert len(state["added_templates"]) == 2


def test_iso_fallback_warning_and_first_angle_enforcement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("INV_DRAWING_TEMPLATE", raising=False)
    part_doc = _make_model_doc()
    app, _state = _make_mock_app(
        tmp_path,
        create_ttcn_file=False,
        first_angle_in_template=False,  # Simulate misconfigured third-angle fallback template
        open_docs=[part_doc],
    )
    ddoc, meta = inv_drawing.create_drawing_from_template(app, part_doc, sheet_preset="BVCT")
    assert meta["template"]["fallback_used"] is True
    assert any("TTCN-Arial - Inventor 2021.idw" in w for w in meta["warnings"])
    # Automatically corrected FirstAngleProjection to True
    assert ddoc.StylesManager.ActiveStandardStyle.FirstAngleProjection is True
    assert meta["standard_check"]["first_angle_projection"] is True
    assert meta["standard_check"]["projection_corrected"] is True


def test_vba_sheet_auto_naming_stock_part_and_empty_stock_fallback(tmp_path: Path) -> None:
    app, _state = _make_mock_app(tmp_path)
    ddoc = _make_ttcn_drawing_doc(is_ttcn=True)
    # Keep 2 sheets to test both full Stock-Part and empty-Stock fallback
    sh1 = ddoc.Sheets.Item(5)  # BVCT-A4:5
    sh2 = ddoc.Sheets.Item(3)  # Ban ve lap-A3:3
    ddoc.Sheets._items = [sh1, sh2]

    model_with_stock = _make_model_doc(stock_number="STV-2026", part_number="01.05.012")
    model_no_stock = _make_model_doc(stock_number="", part_number="BRK-404")

    inv_drawing.add_base_view(app, sh1, model_with_stock, [100.0, 180.0], 1.0, drawing_doc=ddoc)
    inv_drawing.add_base_view(app, sh2, model_no_stock, [150.0, 180.0], 1.0, drawing_doc=ddoc)

    res = inv_drawing.sync_sheet_names(app, ddoc)
    assert res["ok"] is True
    assert res["updated_count"] == 2
    assert sh1.Name == "STV-2026-01.05.012"
    assert sh2.Name == "BRK-404"


# ---------------------------------------------------------------------------
# 4. View COM Calls (mm -> cm Verification), Annotations, YCKT & PDF Export
# ---------------------------------------------------------------------------


def test_views_mm_to_cm_annotations_yckt_and_pdf_export_nvm_overwrite(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("INV_DRAWING_TEMPLATE", raising=False)
    # Create mock circular + parallel linear curves for centermarks, bisector centerlines, and hole notes
    curves = [
        SimpleNamespace(
            CurveType=int(Curve2dTypeEnum.kCircleCurve2d),
            EdgeType=int(DrawingEdgeTypeEnum.kThreadEdge),
            CenterPoint=MockPoint2d(10.0, 20.0),  # 100 mm, 200 mm in cm
        ),
        SimpleNamespace(
            CurveType=int(Curve2dTypeEnum.kLineSegmentCurve2d),
            EdgeType=int(DrawingEdgeTypeEnum.kUnknownEdge),
            StartPoint=MockPoint2d(8.0, 18.0),
            EndPoint=MockPoint2d(8.0, 22.0),
        ),
        SimpleNamespace(
            CurveType=int(Curve2dTypeEnum.kLineSegmentCurve2d),
            EdgeType=int(DrawingEdgeTypeEnum.kUnknownEdge),
            StartPoint=MockPoint2d(12.0, 18.0),
            EndPoint=MockPoint2d(12.0, 22.0),
        ),
    ]
    part_doc = _make_model_doc(size_mm=(100.0, 70.0, 40.0))
    app, state = _make_mock_app(tmp_path, default_curves=curves, open_docs=[part_doc])

    ddoc, _meta = inv_drawing.create_drawing_from_template(
        app, part_doc, sheet_preset="BVCT", sheet_size="A3", prune_unused_sheets=True
    )
    sheet = ddoc.ActiveSheet

    # BaseView: (120 mm, 210 mm) -> (12.0 cm, 21.0 cm)
    base_v, base_meta = inv_drawing.add_base_view(
        app, sheet, part_doc, [120.0, 210.0], "1:2", orientation="front", drawing_doc=ddoc
    )
    assert base_meta["ok"] is True
    assert sheet.view_calls[0]["method"] == "AddBaseView"
    assert sheet.view_calls[0]["pos_cm"] == pytest.approx((12.0, 21.0))
    assert sheet.view_calls[0]["scale"] == pytest.approx(0.5)
    assert sheet.view_calls[0]["orientation"] == int(ViewOrientationTypeEnum.kFrontViewOrientation)

    # ProjectedView: (120 mm, 130 mm) -> (12.0 cm, 13.0 cm) (Top below Front in First-Angle)
    _proj_v, proj_meta = inv_drawing.add_projected_view(
        app, sheet, base_v, [120.0, 130.0], drawing_doc=ddoc
    )
    assert proj_meta["first_angle_placement"] == "below_top_first_angle"
    assert sheet.view_calls[1]["pos_cm"] == pytest.approx((12.0, 13.0))

    # SectionView: cut line (120, 170)->(120, 250) mm, position (230, 210) mm, depth 15 mm -> 1.5 cm
    _sec_v, sec_meta = inv_drawing.add_section_view(
        app,
        sheet,
        base_v,
        [120.0, 170.0],
        [120.0, 250.0],
        [230.0, 210.0],
        label="A",
        full_depth=False,
        section_depth_mm=15.0,
        drawing_doc=ddoc,
    )
    assert sec_meta["ok"] is True
    sec_call = sheet.view_calls[2]
    assert sec_call["method"] == "AddSectionView"
    assert sec_call["pos_cm"] == pytest.approx((23.0, 21.0))
    assert sec_call["sketch_lines_cm"] == [((12.0, 17.0), (12.0, 25.0))]
    assert sec_call["section_depth_cm"] == pytest.approx(1.5)

    # DetailView: center (100, 200) mm -> (10, 20) cm, radius 12 mm -> 1.2 cm, pos (330, 220) mm -> (33, 22) cm
    _det_v, det_meta = inv_drawing.add_detail_view(
        app,
        sheet,
        base_v,
        [100.0, 200.0],
        12.0,
        [330.0, 220.0],
        label="B",
        scale="2:1",
        drawing_doc=ddoc,
    )
    assert det_meta["ok"] is True
    det_call = sheet.view_calls[3]
    assert det_call["method"] == "AddDetailView"
    assert det_call["pos_cm"] == pytest.approx((33.0, 22.0))
    assert det_call["fence_center_cm"] == pytest.approx((10.0, 20.0))
    assert det_call["fence_arg2"] == pytest.approx(1.2)
    assert det_call["scale"] == pytest.approx(2.0)

    # Annotations: Centermarks + Bisector Centerlines + Retrieved/Arranged Dimensions + Hole Notes
    cm_res = inv_drawing.add_centermarks_and_centerlines(app, sheet, drawing_doc=ddoc)
    assert cm_res["ok"] is True
    assert cm_res["centermarks_added"] >= 1
    assert cm_res["centerlines_added"] >= 1

    dim_res = inv_drawing.retrieve_model_dimensions(app, sheet, arrange=True, drawing_doc=ddoc)
    assert dim_res["ok"] is True
    assert dim_res["retrieved_count"] >= 2
    assert dim_res["arranged"] is True

    hole_res = inv_drawing.add_hole_and_thread_notes(
        app, sheet, offset_mm=(10.0, 15.0), drawing_doc=ddoc
    )
    assert hole_res["ok"] is True
    assert hole_res["notes_added_count"] >= 1
    # Curve center (100, 200) mm + offset (10, 15) mm = (110, 215) mm -> (11.0, 21.5) cm
    assert sheet.hole_note_calls[0]["pos_cm"] == pytest.approx((11.0, 21.5))

    # YCKT Technical Requirements Note -> TCVN 2.5 (YCKT) + TCVN 2263-1:2007-mk
    yckt_res = inv_drawing.add_technical_requirements_note(
        app,
        sheet,
        lines=["Làm cùn cạnh sắc 0,5×45°."],
        drawing_doc=ddoc,
    )
    assert yckt_res["ok"] is True
    assert yckt_res["text_style_applied"] == "TCVN 2.5 (YCKT)"
    assert any(
        "Dung sai các kích thước còn lại cấp 12 theo TCVN 2263-1:2007-mk." in ln
        for ln in yckt_res["lines"]
    )
    assert sheet.general_note_calls[0]["text_style"] == "TCVN 2.5 (YCKT)"
    assert "<Br/>" in sheet.general_note_calls[0]["formatted_text"]

    # Rejects disallowed ISO 2768-mK in YCKT
    with pytest.raises(ValueError, match="ISO 2768-MK"):
        inv_drawing.add_technical_requirements_note(
            app, sheet, general_tolerance="ISO 2768-mK", drawing_doc=ddoc
        )

    # PDF export reuses inv_export.export_via_translator and overwrites pre-populated NameValueMap keys
    ws_root = tmp_path / "workspace"
    ws_root.mkdir()
    pdf_out = ws_root / "exports" / "bracket.pdf"
    pdf_res = inv_drawing.export_drawing_pdf(
        app,
        ddoc,
        pdf_out,
        all_color_as_black=True,
        remove_line_weights=False,
        vector_resolution=600,
        sheet_range="all",
        workspace_root=ws_root,
    )
    assert pdf_res["ok"] is True
    assert Path(pdf_res["pdf_path"]).is_file()
    assert state["pdf_clsid_called"] == PDF_TRANSLATOR_CLSID
    assert state["pdf_options_captured"] == {
        "All_Color_AS_Black": 1,
        "Remove_Line_Weights": 0,
        "Vector_Resolution": 600,
        "Sheet_Range": int(PrintRangeEnum.kPrintAllSheets),
    }


def test_generate_drawing_from_spec_end_to_end_and_dry_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("INV_DRAWING_TEMPLATE", raising=False)
    ws_root = tmp_path / "workspace"
    ws_root.mkdir()
    part_file = ws_root / "bracket.ipt"
    part_file.write_bytes(b"mock-ipt")

    spec_dict: dict[str, Any] = {
        "source_model": str(part_file),
        "document_type": "part",
        "standard": "TCVN",
        "projection": "first_angle",
        "sheet_preset": "BVCT",
        "paper_size": "A3",
        "orientation": "landscape",
        "model_size_mm": [100.0, 60.0, 30.0],
        "include_isometric": True,
        "prune_unused_sheets": True,
        "auto_name_sheet": True,
        "technical_requirements": {
            "general_tolerance": "TCVN 2263-1:2007-mk",
            "lines": ["Mép vát không chỉ dẫn 1×45°."],
        },
        "outputs": {
            "idw_path": str(ws_root / "drawings" / "bracket.idw"),
            "pdf_path": str(ws_root / "drawings" / "bracket.pdf"),
            "save_idw": True,
            "export_pdf": True,
        },
    }

    # Dry-run requires zero COM
    dry = inv_drawing.generate_drawing_from_spec(None, spec_dict, dry_run=True, workspace_root=ws_root)
    assert dry["ok"] is True
    assert dry["dry_run"] is True
    assert dry["layout_preview"]["ok"] is True
    assert any("TCVN 2263-1:2007-mk" in ln for ln in dry["yckt_preview"])

    # Full end-to-end mocked COM run
    app, _state = _make_mock_app(tmp_path)
    res = inv_drawing.generate_drawing_from_spec(app, spec_dict, dry_run=False, workspace_root=ws_root)
    assert res["ok"] is True
    assert res["status"] == "pass"
    assert res["drawing_creation"]["sheet_preset"] == "BVCT"
    assert res["drawing_creation"]["remaining_sheet_count"] == 1
    assert res["views"]["view_count"] == 4  # Front + Top + Left + Isometric
    assert res["sheet_naming"]["sheets"][0]["new_name"] == "STV-01-01.02.001"
    assert res["saved_idw"]["ok"] is True
    assert Path(res["saved_idw"]["output_path"]).is_file()
    assert res["exported_pdf"]["ok"] is True
    assert Path(res["exported_pdf"]["pdf_path"]).is_file()


# ---------------------------------------------------------------------------
# 5. MCP Registration & Fail-Closed Policy (ZERO UNKNOWN Tools)
# ---------------------------------------------------------------------------


def test_phase2a_mcp_registration_and_zero_unknown_policy() -> None:
    reg = server.registry
    expected_read = ("inv_validate_drawing_spec",)
    expected_write = (
        "inv_create_drawing",
        "inv_add_drawing_view",
        "inv_add_section_view",
        "inv_add_detail_view",
        "inv_add_drawing_annotations",
        "inv_add_technical_requirements",
        "inv_sync_sheet_names",
        "inv_export_drawing_pdf",
        "inv_generate_drawing_from_spec",
    )

    for name in expected_read:
        entry = reg.get(name)
        assert entry is not None, f"Missing READ MCP tool: {name}"
        assert entry.effect == "read"
        eff, _note = policy.classify(name)
        assert eff == policy.Effect.READ

    for name in expected_write:
        entry = reg.get(name)
        assert entry is not None, f"Missing WRITE MCP tool: {name}"
        assert entry.effect == "write"
        eff, _note = policy.classify(name)
        assert eff == policy.Effect.WRITE

    # Conditional dry_run=True policy for inv_generate_drawing_from_spec
    dry_eff, _ = policy.classify("inv_generate_drawing_from_spec", {"dry_run": True})
    assert dry_eff == policy.Effect.READ

    # Assert ZERO UNKNOWN tools across the entire MCP registry
    unknown = [name for name in reg.names() if policy.classify(name)[0] == policy.Effect.UNKNOWN]
    assert unknown == [], f"Unclassified UNKNOWN tools in policy.py: {unknown}"
