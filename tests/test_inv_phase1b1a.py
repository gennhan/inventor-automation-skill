"""Phase 1B-1a unit tests for inv_session, inv_entity_reference, inv_edge_select,
inv_sketch_quality, verified inv_enums, and Phase 1B-1a MCP tool governance/discovery.

All Autodesk Inventor COM interactions are strictly mocked (1-based indexing,
internal cm/rad units) so the test suite runs deterministically offline.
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

import gate  # noqa: E402
import inv_edge_select  # noqa: E402
import inv_entity_reference  # noqa: E402
import inv_enums  # noqa: E402
import inv_session  # noqa: E402
import inv_sketch_quality  # noqa: E402
import policy  # noqa: E402
import server as mcp_server  # noqa: E402
from core.verification import VerificationStatus, verify  # noqa: E402


# ---------------------------------------------------------------------------
# Strict 1-Based Mock COM Building Blocks (cm / rad internal Inventor units)
# ---------------------------------------------------------------------------


class MockComCollection:
    """Strict 1-based Inventor COM collection mock."""

    def __init__(self, items: list[Any] | None = None) -> None:
        self._items: list[Any] = list(items or [])

    @property
    def Count(self) -> int:
        return len(self._items)

    def Item(self, index: int) -> Any:
        if index < 1 or index > len(self._items):
            raise IndexError(f"1-based COM index out of range: {index}")
        return self._items[index - 1]

    def Add(self, item: Any) -> None:
        self._items.append(item)


class MockPoint:
    def __init__(self, x_cm: float, y_cm: float, z_cm: float = 0.0) -> None:
        self.X = float(x_cm)
        self.Y = float(y_cm)
        self.Z = float(z_cm)


class MockBox:
    def __init__(self, lo_cm: tuple[float, float, float], hi_cm: tuple[float, float, float]) -> None:
        self.MinPoint = MockPoint(*lo_cm)
        self.MaxPoint = MockPoint(*hi_cm)


class MockCamera:
    def __init__(self) -> None:
        self.ViewOrientationType = int(inv_enums.ViewOrientationTypeEnum.kIsoTopRightViewOrientation)
        self.fit_calls = 0
        self.apply_calls = 0

    def Fit(self) -> None:
        self.fit_calls += 1

    def ApplyWithoutTransition(self) -> None:
        self.apply_calls += 1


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
        self.txns: list[MockTransaction] = []

    def StartTransaction(self, doc: Any, name: str) -> MockTransaction:
        t = MockTransaction(doc, name)
        self.txns.append(t)
        return t


class MockTransientObjects:
    def CreateEdgeCollection(self) -> MockComCollection:
        return MockComCollection()

    def CreateFaceCollection(self) -> MockComCollection:
        return MockComCollection()

    def CreateObjectCollection(self) -> MockComCollection:
        return MockComCollection()


class MockSelectSet:
    def __init__(self) -> None:
        self.items: list[Any] = []
        self.cleared = 0

    def Clear(self) -> None:
        self.cleared += 1
        self.items.clear()

    def Select(self, entity: Any) -> None:
        self.items.append(entity)


def _make_plane_face(
    *,
    tk: int,
    normal: tuple[float, float, float],
    point_cm: tuple[float, float, float],
    area_cm2: float,
    box_cm: tuple[tuple[float, float, float], tuple[float, float, float]],
    feature_name: str = "Extrusion1",
    is_param_reversed: bool = False,
    edge_count: int = 4,
) -> SimpleNamespace:
    geom = SimpleNamespace(
        RootPoint=MockPoint(*point_cm),
        Normal=MockPoint(*normal),
    )
    evaluator = SimpleNamespace(
        Area=area_cm2,
        RangeBox=MockBox(*box_cm),
    )
    return SimpleNamespace(
        TransientKey=tk,
        SurfaceType=int(inv_enums.SurfaceTypeEnum.kPlaneSurface),
        Geometry=geom,
        Evaluator=evaluator,
        PointOnFace=MockPoint(*point_cm),
        IsParamReversed=is_param_reversed,
        CreatedByFeature=SimpleNamespace(Name=feature_name),
        Edges=MockComCollection([None] * edge_count),
    )


def _make_cyl_face(
    *,
    tk: int,
    base_cm: tuple[float, float, float],
    axis: tuple[float, float, float],
    radius_cm: float,
    area_cm2: float,
    feature_name: str = "Hole1",
) -> SimpleNamespace:
    geom = SimpleNamespace(
        BasePoint=MockPoint(*base_cm),
        AxisVector=MockPoint(*axis),
        Radius=radius_cm,
    )
    evaluator = SimpleNamespace(
        Area=area_cm2,
        RangeBox=MockBox(
            (base_cm[0] - radius_cm, base_cm[1] - radius_cm, base_cm[2]),
            (base_cm[0] + radius_cm, base_cm[1] + radius_cm, base_cm[2] + 1.0),
        ),
    )
    return SimpleNamespace(
        TransientKey=tk,
        SurfaceType=int(inv_enums.SurfaceTypeEnum.kCylinderSurface),
        Geometry=geom,
        Evaluator=evaluator,
        PointOnFace=MockPoint(base_cm[0] + radius_cm, base_cm[1], base_cm[2] + 0.5),
        IsParamReversed=False,
        CreatedByFeature=SimpleNamespace(Name=feature_name),
        Edges=MockComCollection([None, None]),
    )


def _make_line_edge(
    *,
    tk: int,
    start_cm: tuple[float, float, float],
    end_cm: tuple[float, float, float],
    faces: list[Any],
) -> SimpleNamespace:
    dx, dy, dz = (end_cm[i] - start_cm[i] for i in range(3))
    length_cm = math.sqrt(dx * dx + dy * dy + dz * dz)
    mid_cm = [(start_cm[i] + end_cm[i]) / 2.0 for i in range(3)]
    evaluator = SimpleNamespace(
        RangeBox=MockBox(
            (min(start_cm[0], end_cm[0]), min(start_cm[1], end_cm[1]), min(start_cm[2], end_cm[2])),
            (max(start_cm[0], end_cm[0]), max(start_cm[1], end_cm[1]), max(start_cm[2], end_cm[2])),
        ),
        GetParamExtents=lambda: (0.0, 1.0),
        GetLengthAtParam=lambda a, b: length_cm,
        GetPointAtParam=lambda params: mid_cm,
        GetTangent=lambda params: [dx / length_cm, dy / length_cm, dz / length_cm],
    )
    return SimpleNamespace(
        TransientKey=tk,
        GeometryType=int(inv_enums.CurveTypeEnum.kLineSegmentCurve),
        StartVertex=SimpleNamespace(Point=MockPoint(*start_cm)),
        StopVertex=SimpleNamespace(Point=MockPoint(*end_cm)),
        Evaluator=evaluator,
        Geometry=SimpleNamespace(
            StartPoint=MockPoint(*start_cm),
            EndPoint=MockPoint(*end_cm),
            MidPoint=MockPoint(*mid_cm),
            Direction=MockPoint(dx / length_cm, dy / length_cm, dz / length_cm),
        ),
        Faces=MockComCollection(faces),
    )


def _make_circle_edge(
    *,
    tk: int,
    center_cm: tuple[float, float, float],
    normal: tuple[float, float, float],
    radius_cm: float,
    faces: list[Any],
) -> SimpleNamespace:
    circumference_cm = 2.0 * math.pi * radius_cm
    evaluator = SimpleNamespace(
        RangeBox=MockBox(
            (center_cm[0] - radius_cm, center_cm[1] - radius_cm, center_cm[2]),
            (center_cm[0] + radius_cm, center_cm[1] + radius_cm, center_cm[2]),
        ),
        GetParamExtents=lambda: (0.0, 2.0 * math.pi),
        GetLengthAtParam=lambda a, b: circumference_cm,
        GetPointAtParam=lambda params: [center_cm[0] + radius_cm, center_cm[1], center_cm[2]],
    )
    return SimpleNamespace(
        TransientKey=tk,
        GeometryType=int(inv_enums.CurveTypeEnum.kCircleCurve),
        StartVertex=SimpleNamespace(Point=MockPoint(center_cm[0] + radius_cm, center_cm[1], center_cm[2])),
        StopVertex=SimpleNamespace(Point=MockPoint(center_cm[0] + radius_cm, center_cm[1], center_cm[2])),
        Evaluator=evaluator,
        Geometry=SimpleNamespace(
            Center=MockPoint(*center_cm),
            Normal=MockPoint(*normal),
            Radius=radius_cm,
        ),
        Faces=MockComCollection(faces),
    )


def _make_mock_part_and_app(tmp_path: Path | None = None) -> tuple[Any, Any]:
    """Build a mocked 100x60x20 mm plate (10x6x2 cm) with a D10 mm through hole and sketches."""
    # Top face z=2cm (+Z), Front face y=0cm (-Y), Step inner wall (+X) & step floor (+Z) for concave edge,
    # and tangent faces for smooth edge test.
    top_face = _make_plane_face(
        tk=101,
        normal=(0.0, 0.0, 1.0),
        point_cm=(5.0, 3.0, 2.0),
        area_cm2=60.0,  # 6000 mm^2
        box_cm=((0.0, 0.0, 2.0), (10.0, 6.0, 2.0)),
        feature_name="Extrusion1",
    )
    front_face = _make_plane_face(
        tk=102,
        normal=(0.0, -1.0, 0.0),
        point_cm=(5.0, 0.0, 1.0),
        area_cm2=20.0,  # 2000 mm^2
        box_cm=((0.0, 0.0, 0.0), (10.0, 0.0, 2.0)),
        feature_name="Extrusion1",
    )
    # Test IsParamReversed=True: stored normal is (0,0,1) -> outward normal becomes (0,0,-1)
    bottom_face = _make_plane_face(
        tk=103,
        normal=(0.0, 0.0, 1.0),
        point_cm=(5.0, 3.0, 0.0),
        area_cm2=60.0,
        box_cm=((0.0, 0.0, 0.0), (10.0, 6.0, 0.0)),
        feature_name="Extrusion1",
        is_param_reversed=True,
    )
    # Two pocket walls forming a 90-deg concave interior corner along (x=4cm, y=2..4cm, z=1cm)
    pocket_floor = _make_plane_face(
        tk=104,
        normal=(0.0, 0.0, 1.0),
        point_cm=(5.0, 3.0, 1.0),  # +X from edge
        area_cm2=4.0,
        box_cm=((4.0, 2.0, 1.0), (6.0, 4.0, 1.0)),
        feature_name="Pocket1",
    )
    pocket_wall = _make_plane_face(
        tk=105,
        normal=(1.0, 0.0, 0.0),
        point_cm=(4.0, 3.0, 1.5),  # +Z from edge
        area_cm2=2.0,
        box_cm=((4.0, 2.0, 1.0), (4.0, 4.0, 2.0)),
        feature_name="Pocket1",
    )
    # Two coplanar/tangent faces forming a smooth edge
    smooth_a = _make_plane_face(
        tk=106,
        normal=(0.0, 0.0, 1.0),
        point_cm=(2.0, 5.0, 2.0),
        area_cm2=5.0,
        box_cm=((0.0, 4.0, 2.0), (4.0, 6.0, 2.0)),
        feature_name="Extrusion1",
    )
    smooth_b = _make_plane_face(
        tk=107,
        normal=(0.0, 0.0, 1.0),
        point_cm=(8.0, 5.0, 2.0),
        area_cm2=5.0,
        box_cm=((6.0, 4.0, 2.0), (10.0, 6.0, 2.0)),
        feature_name="Extrusion1",
    )
    hole_cyl = _make_cyl_face(
        tk=108,
        base_cm=(2.5, 3.0, 0.0),
        axis=(0.0, 0.0, 1.0),
        radius_cm=0.5,  # 5 mm radius -> 10 mm diameter
        area_cm2=2.0 * math.pi * 0.5 * 2.0,
        feature_name="Hole1",
    )

    # Edges:
    # E1: X-aligned top-front convex edge (0..10 cm, y=0, z=2cm -> 100mm long, mid=[50, 0, 20])
    e1 = _make_line_edge(tk=201, start_cm=(0.0, 0.0, 2.0), end_cm=(10.0, 0.0, 2.0), faces=[top_face, front_face])
    # E2: Z-aligned vertical convex edge (x=0, y=0, z=0..2cm -> 20mm long, mid=[0, 0, 10])
    e2 = _make_line_edge(tk=202, start_cm=(0.0, 0.0, 0.0), end_cm=(0.0, 0.0, 2.0), faces=[front_face, bottom_face])
    # E3: Y-aligned concave interior pocket edge (x=4cm, y=2..4cm, z=1cm -> 20mm long, mid=[40, 30, 10])
    e3 = _make_line_edge(tk=203, start_cm=(4.0, 2.0, 1.0), end_cm=(4.0, 4.0, 1.0), faces=[pocket_floor, pocket_wall])
    # E4: Smooth tangent edge along Y at (x=5cm, y=4..6cm, z=2cm -> 20mm long, mid=[50, 50, 20])
    e4 = _make_line_edge(tk=204, start_cm=(5.0, 4.0, 2.0), end_cm=(5.0, 6.0, 2.0), faces=[smooth_a, smooth_b])
    # E5: Circular hole top edge (center=[2.5, 3.0, 2.0]cm -> [25, 30, 20]mm, D=10mm, normal +Z)
    e5 = _make_circle_edge(tk=205, center_cm=(2.5, 3.0, 2.0), normal=(0.0, 0.0, 1.0), radius_cm=0.5, faces=[top_face, hole_cyl])

    body = SimpleNamespace(
        Name="Solid1",
        IsSolid=True,
        Visible=True,
        Volume=120.0,  # 120 cm^3 = 120000 mm^3
        RangeBox=MockBox((0.0, 0.0, 0.0), (10.0, 6.0, 2.0)),
        Faces=MockComCollection([top_face, front_face, bottom_face, pocket_floor, pocket_wall, smooth_a, smooth_b, hole_cyl]),
        Edges=MockComCollection([e1, e2, e3, e4, e5]),
        ConvexEdges=MockComCollection([e1, e2]),
        ConcaveEdges=MockComCollection([e3]),
    )

    work_planes = MockComCollection(
        [
            SimpleNamespace(Name="YZ Plane"),
            SimpleNamespace(Name="XZ Plane"),
            SimpleNamespace(Name="XY Plane"),
            SimpleNamespace(Name="OffsetPlane_Z20"),
        ]
    )
    work_axes = MockComCollection(
        [
            SimpleNamespace(Name="X Axis"),
            SimpleNamespace(Name="Y Axis"),
            SimpleNamespace(Name="Z Axis"),
            SimpleNamespace(Name="HoleAxis_1"),
        ]
    )

    # Healthy fully-constrained sketch (closed 100x60 mm rectangle -> 10x6 cm)
    s1_lines = [
        SimpleNamespace(
            Type=int(inv_enums.ObjectTypeEnum.kSketchLineObject),
            Construction=False,
            Reference=False,
            StartSketchPoint=SimpleNamespace(Geometry=MockPoint(0.0, 0.0)),
            EndSketchPoint=SimpleNamespace(Geometry=MockPoint(10.0, 0.0)),
        ),
        SimpleNamespace(
            Type=int(inv_enums.ObjectTypeEnum.kSketchLineObject),
            Construction=False,
            Reference=False,
            StartSketchPoint=SimpleNamespace(Geometry=MockPoint(10.0, 0.0)),
            EndSketchPoint=SimpleNamespace(Geometry=MockPoint(10.0, 6.0)),
        ),
        SimpleNamespace(
            Type=int(inv_enums.ObjectTypeEnum.kSketchLineObject),
            Construction=False,
            Reference=False,
            StartSketchPoint=SimpleNamespace(Geometry=MockPoint(10.0, 6.0)),
            EndSketchPoint=SimpleNamespace(Geometry=MockPoint(0.0, 6.0)),
        ),
        SimpleNamespace(
            Type=int(inv_enums.ObjectTypeEnum.kSketchLineObject),
            Construction=False,
            Reference=False,
            StartSketchPoint=SimpleNamespace(Geometry=MockPoint(0.0, 6.0)),
            EndSketchPoint=SimpleNamespace(Geometry=MockPoint(0.0, 0.0)),
        ),
    ]
    sketch1 = SimpleNamespace(
        Name="Sketch1",
        Type=int(inv_enums.ObjectTypeEnum.kPlanarSketchObject),
        ConstraintStatus=int(inv_enums.ConstraintStatusEnum.kFullyConstrainedConstraintStatus),
        HealthStatus=int(inv_enums.HealthStatusEnum.kUpToDateHealth),
        Consumed=True,
        Dependents=MockComCollection([SimpleNamespace(Name="Extrusion1")]),
        SketchEntities=MockComCollection(s1_lines),
        GeometricConstraints=MockComCollection(
            [
                SimpleNamespace(Type=int(inv_enums.ObjectTypeEnum.kHorizontalConstraintObject)),
                SimpleNamespace(Type=int(inv_enums.ObjectTypeEnum.kVerticalConstraintObject)),
                SimpleNamespace(Type=int(inv_enums.ObjectTypeEnum.kCoincidentConstraintObject)),
            ]
        ),
        DimensionConstraints=MockComCollection(
            [
                SimpleNamespace(
                    Type=int(inv_enums.ObjectTypeEnum.kTwoPointDistanceDimConstraintObject),
                    Driven=False,
                    Parameter=SimpleNamespace(Name="d0", Value=10.0, Units="mm", Expression="100 mm"),
                ),
                SimpleNamespace(
                    Type=int(inv_enums.ObjectTypeEnum.kTwoPointDistanceDimConstraintObject),
                    Driven=False,
                    Parameter=SimpleNamespace(Name="d1", Value=6.0, Units="mm", Expression="60 mm"),
                ),
                SimpleNamespace(
                    Type=int(inv_enums.ObjectTypeEnum.kTwoLineAngleDimConstraintObject),
                    Driven=True,
                    Parameter=SimpleNamespace(Name="d2", Value=math.pi / 2.0, Units="deg", Expression="90 deg"),
                ),
            ]
        ),
        Profiles=MockComCollection([MockComCollection([SimpleNamespace(Closed=True)])]),
        Solve=lambda: None,
    )

    comp_def = SimpleNamespace(
        SurfaceBodies=MockComCollection([body]),
        WorkPlanes=work_planes,
        WorkAxes=work_axes,
        Sketches=MockComCollection([sketch1]),
    )

    ws_dir = tmp_path if tmp_path is not None else Path(r"D:\Antigravity\CAD-CAM-CAE\CAD-Workspace\Inventor")
    saved_calls: list[tuple[str, str]] = []
    closed_calls: list[bool] = []

    class MockPartDoc:
        def __init__(self) -> None:
            self.DisplayName = "Plate.ipt"
            self.FullFileName = str(ws_dir / "Plate.ipt")
            self.DocumentType = int(inv_enums.DocumentTypeEnum.kPartDocumentObject)
            self.Dirty = False
            self.ComponentDefinition = comp_def
            self.SelectSet = MockSelectSet()
            self.Application: Any = None

        def Save(self) -> None:
            saved_calls.append(("Save", self.FullFileName))

        def SaveAs(self, path: str, copy: bool) -> None:
            saved_calls.append(("SaveAs", path))
            if not copy:
                self.FullFileName = path

        def Close(self, skip_save: bool = True) -> None:
            closed_calls.append(skip_save)

    part_doc = MockPartDoc()

    class MockDocuments(MockComCollection):
        def Add(self, doc_type: int, template: str, visible: bool = True) -> Any:
            new_doc = MockPartDoc()
            new_doc.DisplayName = f"Part{self.Count + 1}.ipt"
            new_doc.FullFileName = ""
            new_doc.DocumentType = doc_type
            new_doc.Application = app
            self._items.append(new_doc)
            app.ActiveDocument = new_doc
            return new_doc

        def Open(self, path: str, visible: bool = True) -> Any:
            opened = MockPartDoc()
            opened.DisplayName = Path(path).name
            opened.FullFileName = path
            opened.Application = app
            self._items.append(opened)
            app.ActiveDocument = opened
            return opened

    docs_col = MockDocuments([part_doc])
    camera = MockCamera()
    quit_calls: list[bool] = []

    app = SimpleNamespace(
        Visible=True,
        SilentOperation=False,
        SoftwareVersion=SimpleNamespace(DisplayName="Autodesk Inventor Professional 2021", Major=25, Minor=0),
        DesignProjectManager=SimpleNamespace(
            ActiveDesignProject=SimpleNamespace(
                Name="Default",
                FullFileName=str(ws_dir / "Default.ipj"),
                WorkspacePath=str(ws_dir),
                ProjectType=1,
            )
        ),
        FileOptions=SimpleNamespace(TemplatesPath=str(ws_dir)),
        Documents=docs_col,
        ActiveDocument=part_doc,
        ActiveEditObject=None,
        ActiveView=SimpleNamespace(Camera=camera),
        TransactionManager=MockTransactionManager(),
        TransientObjects=MockTransientObjects(),
        Quit=lambda: quit_calls.append(True),
        _saved_calls=saved_calls,
        _closed_calls=closed_calls,
        _quit_calls=quit_calls,
    )
    part_doc.Application = app
    return app, part_doc


# ---------------------------------------------------------------------------
# 1. Verified TypeLib Enums Tests
# ---------------------------------------------------------------------------


def test_verified_typelib_enums() -> None:
    assert int(inv_enums.CurveTypeEnum.kLineSegmentCurve) == 5123
    assert int(inv_enums.CurveTypeEnum.kCircleCurve) == 5124
    assert int(inv_enums.CurveTypeEnum.kCircularArcCurve) == 5125
    assert int(inv_enums.CurveTypeEnum.kBSplineCurve) == 5128
    assert int(inv_enums.SurfaceTypeEnum.kPlaneSurface) == 5890
    assert int(inv_enums.SurfaceTypeEnum.kCylinderSurface) == 5891
    assert int(inv_enums.ConstraintStatusEnum.kFullyConstrainedConstraintStatus) == 51713
    assert int(inv_enums.ConstraintStatusEnum.kUnderConstrainedConstraintStatus) == 51714
    assert int(inv_enums.ConstraintStatusEnum.kOverConstrainedConstraintStatus) == 51715
    assert int(inv_enums.HealthStatusEnum.kUpToDateHealth) == 11778
    assert int(inv_enums.HealthStatusEnum.kInErrorHealth) == 11781
    assert int(inv_enums.ObjectTypeEnum.kGroundConstraintObject) == 83901952
    assert inv_enums.curve_type_name(5123) == "line"
    assert inv_enums.surface_type_name(5891) == "cylinder"
    assert inv_enums.constraint_status_name(51713) == "fully_constrained"
    assert inv_enums.health_status_name(11778) == "up_to_date"


# ---------------------------------------------------------------------------
# 2. inv_session Tests
# ---------------------------------------------------------------------------


def test_inv_session_lifecycle_keep_open_silent_restore_and_origin_planes(tmp_path: Path) -> None:
    app, part_doc = _make_mock_part_and_app(tmp_path)
    (tmp_path / "Standard (mm).ipt").write_text("tpl", encoding="utf-8")

    with inv_session.session(app=app, keep_open=True, zoom_to_fit=True, workspace_root=tmp_path) as inv:
        # 1-based Origin WorkPlane mapping: Item(1)=YZ, Item(2)=XZ, Item(3)=XY
        assert inv.work_plane("YZ").Name == "YZ Plane"
        assert inv.work_plane("XZ").Name == "XZ Plane"
        assert inv.work_plane("XY").Name == "XY Plane"
        assert inv.work_plane("Right").Name == "YZ Plane"
        assert inv.work_plane("Top").Name == "XZ Plane"
        assert inv.work_plane("Front").Name == "XY Plane"
        assert inv.work_plane("offsetplane_z20").Name == "OffsetPlane_Z20"
        assert inv.work_axis("X").Name == "X Axis"
        assert inv.work_axis("Y").Name == "Y Axis"
        assert inv.work_axis("Z").Name == "Z Axis"
        assert inv.work_axis("HoleAxis_1").Name == "HoleAxis_1"

        # SilentOperation restores even on exception
        assert app.SilentOperation is False
        with pytest.raises(RuntimeError, match="boom"):
            with inv.silent():
                assert app.SilentOperation is True
                raise RuntimeError("boom")
        assert app.SilentOperation is False

        # Transaction commits cleanly and aborts on exception
        with inv.transaction("Safe Edit", part_doc) as txn_ok:
            pass
        assert txn_ok.ended is True and txn_ok.aborted is False
        with pytest.raises(ValueError, match="bad fillet"):
            with inv.transaction("Bad Fillet", part_doc) as txn_bad:
                raise ValueError("bad fillet")
        assert txn_bad.aborted is True

        # Workspace boundary enforcement on save
        save_res = inv.save(part_doc, "sub/Bracket.ipt")
        assert save_res["saved"] is True
        assert Path(save_res["path"]).parent == (tmp_path / "sub")

        with pytest.raises(ValueError, match="outside the allowed CAD workspace"):
            inv.save(part_doc, str(REPO_ROOT / "illegal.ipt"))

        snap = inv.snapshot()
        assert snap["ok"] is True
        assert snap["origin_work_planes"] == ["YZ Plane", "XZ Plane", "XY Plane"]

    # keep_open=True fitted camera and did NOT close documents or quit Inventor
    assert app.ActiveView.Camera.fit_calls >= 1
    assert app._closed_calls == []
    assert app._quit_calls == []


def test_inv_session_keep_open_false_closes_only_owned_docs_and_never_kills_attached(tmp_path: Path) -> None:
    app, _existing_doc = _make_mock_part_and_app(tmp_path)
    (tmp_path / "Standard (mm).ipt").write_text("tpl", encoding="utf-8")

    with inv_session.InventorSession(app=app, keep_open=False, workspace_root=tmp_path) as inv:
        created = inv.new_part()
        assert created in inv.owned_documents
        assert len(inv.documents()) == 2

    # Only the 1 created doc was closed; attached Inventor was NOT quit
    assert len(app._closed_calls) == 1
    assert app._quit_calls == []


# ---------------------------------------------------------------------------
# 3. inv_entity_reference Tests
# ---------------------------------------------------------------------------


def test_inv_entity_reference_brep_descriptors_cm_to_mm_and_resolution(tmp_path: Path) -> None:
    _app, part_doc = _make_mock_part_and_app(tmp_path)
    report = inv_entity_reference.inspect_part_entities(part_doc)

    assert report["ok"] is True
    assert report["units"] == "mm"
    assert report["body_count"] == 1
    assert report["total_face_count"] == 8
    assert report["total_edge_count"] == 5

    body = report["bodies"][0]
    assert body["volume_mm3"] == pytest.approx(120000.0)
    assert body["range_box_mm"]["size_mm"] == [100.0, 60.0, 20.0]

    # Face 1 (top plane): 60 cm^2 -> 6000 mm^2, centroid (5,3,2)cm -> (50,30,20)mm
    top_f = body["faces"][0]
    assert top_f["entity_id"] == "B1:F1"
    assert top_f["surface_type"] == "plane"
    assert top_f["area_mm2"] == pytest.approx(6000.0)
    assert top_f["centroid_mm"] == [50.0, 30.0, 20.0]
    assert top_f["normal"] == [0.0, 0.0, 1.0]

    # Face 3 (bottom plane with IsParamReversed=True): outward normal flipped to (0, 0, -1)
    bottom_f = body["faces"][2]
    assert bottom_f["normal"] == [0.0, 0.0, -1.0]

    # Face 8 (cylinder hole): radius 0.5cm -> 5mm, diameter 10mm
    cyl_f = body["faces"][7]
    assert cyl_f["surface_type"] == "cylinder"
    assert cyl_f["radius_mm"] == pytest.approx(5.0)
    assert cyl_f["diameter_mm"] == pytest.approx(10.0)

    # Deterministic semantic reference resolution round-trip
    ref = inv_entity_reference.SemanticEntityReference(**top_f["semantic_reference"])
    resolved = inv_entity_reference.resolve_entity_on_part(part_doc, ref)
    assert resolved["status"] == "resolved"
    assert resolved["entity"]["entity_id"] == "B1:F1"
    assert resolved["com_object"] is not None


# ---------------------------------------------------------------------------
# 4. inv_edge_select Tests
# ---------------------------------------------------------------------------


def test_inv_edge_select_filters_convexity_compound_collections_and_diagnostics(tmp_path: Path) -> None:
    app, part_doc = _make_mock_part_and_app(tmp_path)

    # 1. Line edge along X with midpoint & length
    res_x = inv_edge_select.select_edges(
        part_doc,
        {"curve_type": "line", "axis": "x", "length_mm": 100.0, "target_z_mm": 20.0, "tol_mm": 0.1},
        app=app,
        select_in_ui=True,
    )
    assert res_x["status"] == "ok"
    assert res_x["selected_count"] == 1
    assert res_x["selected"][0]["entity_id"] == "B1:E1"
    assert res_x["edge_collection"].Count == 1
    assert len(part_doc.SelectSet.items) == 1

    # 2. Circular hole edge by diameter and center position
    res_hole = inv_edge_select.select_edges(
        part_doc,
        {"circular": True, "diameter_mm": 10.0, "position_mm": [25.0, 30.0, 20.0], "position_tolerance_mm": 0.1},
        app=app,
    )
    assert res_hole["status"] == "ok"
    assert res_hole["selected_count"] == 1
    assert res_hole["selected"][0]["entity_id"] == "B1:E5"
    assert res_hole["selected"][0]["diameter_mm"] == pytest.approx(10.0)

    # 3. Bounding-box slice + convexity detection (convex, concave, smooth)
    res_concave = inv_edge_select.preview_select_edges(
        part_doc,
        {"concave_only": True, "min_x_mm": 35.0, "max_x_mm": 45.0},
    )
    assert res_concave["ok"] is True
    assert res_concave["selected_count"] == 1
    assert res_concave["selected"][0]["entity_id"] == "B1:E3"
    assert res_concave["selected"][0]["convexity"] == "concave"

    res_smooth = inv_edge_select.preview_select_edges(part_doc, {"convexity": "smooth"})
    assert res_smooth["ok"] is True
    assert res_smooth["selected_count"] == 1
    assert res_smooth["selected"][0]["entity_id"] == "B1:E4"

    # 4. Compound union filter combining X convex edge + circular hole edge
    res_compound = inv_edge_select.preview_select_edges(
        part_doc,
        [
            {"axis": "x", "convex_only": True},
            {"curve_type": "circle", "diameter_mm": 10.0},
        ],
        compound_mode="union",
    )
    assert res_compound["ok"] is True
    assert {e["entity_id"] for e in res_compound["selected"]} == {"B1:E1", "B1:E5"}

    # 5. Zero-match diagnostic fails cleanly with actionable message & rejection reasons
    res_none = inv_edge_select.preview_select_edges(part_doc, {"diameter_mm": 99.0})
    assert res_none["status"] == "error"
    assert res_none["ok"] is False
    assert res_none["selected_count"] == 0
    assert res_none["rejected_count"] == 5
    assert "No edges matched filter" in res_none["diagnostic"]

    # 6. Face selection & FaceCollection builder
    res_faces = inv_edge_select.select_faces(
        part_doc,
        {"surface_type": "cylinder", "diameter_mm": 10.0},
        app=app,
    )
    assert res_faces["status"] == "ok"
    assert res_faces["selected_count"] == 1
    assert res_faces["face_collection"].Count == 1


# ---------------------------------------------------------------------------
# 5. inv_sketch_quality Tests
# ---------------------------------------------------------------------------


def test_inv_sketch_quality_pass_warn_fail_and_unit_readback(tmp_path: Path) -> None:
    app, part_doc = _make_mock_part_and_app(tmp_path)

    # 1. Healthy fully-constrained sketch -> PASS with mm & deg readback
    report = inv_sketch_quality.audit_active_sketch(app)
    assert report["ok"] is True
    assert report["status"] == "pass"
    assert report["sketch_count"] == 1
    sk = report["sketches"][0]
    assert sk["constraint_status"] == "fully_constrained"
    assert sk["driving_dimension_count"] == 2
    assert sk["driven_dimension_count"] == 1
    assert sk["ground_count"] == 0
    assert sk["open_loop_detected"] is False
    dims_by_name = {d["name"]: d for d in sk["dimensions"]}
    assert dims_by_name["d0"]["value"] == pytest.approx(100.0)
    assert dims_by_name["d0"]["units"] == "mm"
    assert dims_by_name["d1"]["value"] == pytest.approx(60.0)
    assert dims_by_name["d2"]["value"] == pytest.approx(90.0)
    assert dims_by_name["d2"]["units"] == "deg"
    assert dims_by_name["d2"]["driven"] is True

    # Integrates directly with scripts/core/verification.py
    verdict = verify(reviewer_result=sk)
    assert verdict.status == VerificationStatus.PASS

    # 2. Under-constrained + Ground constraint + open loop + unreferenced construction -> WARN
    open_sketch = SimpleNamespace(
        Name="Sketch_Open",
        ConstraintStatus=int(inv_enums.ConstraintStatusEnum.kUnderConstrainedConstraintStatus),
        HealthStatus=int(inv_enums.HealthStatusEnum.kUpToDateHealth),
        SketchEntities=MockComCollection(
            [
                SimpleNamespace(
                    Type=int(inv_enums.ObjectTypeEnum.kSketchLineObject),
                    Construction=False,
                    Reference=False,
                    StartSketchPoint=SimpleNamespace(Geometry=MockPoint(0.0, 0.0)),
                    EndSketchPoint=SimpleNamespace(Geometry=MockPoint(5.0, 0.0)),
                ),
                SimpleNamespace(
                    Type=int(inv_enums.ObjectTypeEnum.kSketchLineObject),
                    Construction=True,
                    Reference=False,
                    Constraints=MockComCollection([]),
                    StartSketchPoint=SimpleNamespace(Geometry=MockPoint(0.0, 2.0)),
                    EndSketchPoint=SimpleNamespace(Geometry=MockPoint(5.0, 2.0)),
                ),
            ]
        ),
        GeometricConstraints=MockComCollection(
            [SimpleNamespace(Type=int(inv_enums.ObjectTypeEnum.kGroundConstraintObject))]
        ),
        DimensionConstraints=MockComCollection([]),
        Profiles=MockComCollection([]),
    )
    warn_rec = inv_sketch_quality.inspect_sketch(open_sketch)
    assert warn_rec["status"] == "warn"
    assert warn_rec["ground_count"] == 1
    assert warn_rec["open_loop_detected"] is True
    assert warn_rec["open_endpoint_count"] == 2
    assert len(warn_rec["unreferenced_construction"]) == 1
    assert verify(reviewer_result=warn_rec).status == VerificationStatus.WARN

    # 3. Over-constrained + degenerate zero-length line -> FAIL
    bad_sketch = SimpleNamespace(
        Name="Sketch_Bad",
        ConstraintStatus=int(inv_enums.ConstraintStatusEnum.kOverConstrainedConstraintStatus),
        HealthStatus=int(inv_enums.HealthStatusEnum.kInErrorHealth),
        SketchEntities=MockComCollection(
            [
                SimpleNamespace(
                    Type=int(inv_enums.ObjectTypeEnum.kSketchLineObject),
                    Construction=False,
                    Reference=False,
                    StartSketchPoint=SimpleNamespace(Geometry=MockPoint(1.0, 1.0)),
                    EndSketchPoint=SimpleNamespace(Geometry=MockPoint(1.0, 1.0)),
                )
            ]
        ),
        GeometricConstraints=MockComCollection([]),
        DimensionConstraints=MockComCollection([]),
        Profiles=MockComCollection([]),
    )
    fail_rec = inv_sketch_quality.inspect_sketch(bad_sketch)
    assert fail_rec["status"] == "fail"
    assert len(fail_rec["degenerate_entities"]) == 1
    assert verify(reviewer_result=fail_rec).status == VerificationStatus.FAIL


# ---------------------------------------------------------------------------
# 6. MCP Policy, Discovery & Dispatch Tests for Phase 1B-1a Tools
# ---------------------------------------------------------------------------


def test_mcp_phase1b1a_policy_discovery_and_dispatch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    phase1b1a_tools = [
        "inv_session_snapshot",
        "inv_inspect_entities",
        "inv_select_edges_preview",
        "inv_select_faces_preview",
        "inv_check_sketch_quality",
    ]

    # Zero UNKNOWN tools across entire registry, and every Phase 1B-1a tool is explicitly READ
    for name in mcp_server.registry.names():
        eff, _ = policy.classify(name)
        assert eff is not policy.Effect.UNKNOWN, f"Tool {name} is UNKNOWN in policy.py"
    for name in phase1b1a_tools:
        eff, note = policy.classify(name)
        assert eff is policy.Effect.READ
        assert note

    # Search mode still exposes ONLY the 3 top-level discovery entrypoints
    _, exposed_search = mcp_server.build_server(discovery_mode="search")
    assert exposed_search == ["inv_search_tools", "inv_describe_tool", "inv_call_tool"]

    # Discovery search & describe find all Phase 1B-1a tools
    search_insp = mcp_server.registry.search(category="inspection")
    assert {t["name"] for t in search_insp["tools"]} == {
        "inv_inspect_entities",
        "inv_select_edges_preview",
        "inv_select_faces_preview",
        "inv_check_sketch_quality",
    }
    for name in phase1b1a_tools:
        desc = mcp_server.registry.describe(name)
        assert desc["ok"] is True
        assert desc["tool"]["effect"] == "read"

    # Dispatch through ToolGate with mocked Inventor app
    app, _part_doc = _make_mock_part_and_app(tmp_path)
    monkeypatch.setattr(mcp_server, "connect_inventor", lambda allow_launch=False: app)
    tg = gate.ToolGate(mcp_server.registry, mode="search", approval_mode="server")

    snap = tg.call_tool("inv_session_snapshot")
    assert snap["ok"] is True
    assert snap["origin_work_planes"] == ["YZ Plane", "XZ Plane", "XY Plane"]

    entities = tg.call_tool("inv_inspect_entities", {"include_faces": True, "include_edges": True})
    assert entities["ok"] is True
    assert entities["total_face_count"] == 8
    assert entities["total_edge_count"] == 5

    edges_prev = tg.call_tool(
        "inv_select_edges_preview",
        {"edge_spec": {"circular": True, "diameter_mm": 10.0}},
    )
    assert edges_prev["ok"] is True
    assert edges_prev["selected_count"] == 1

    faces_prev = tg.call_tool(
        "inv_select_faces_preview",
        {"face_spec": {"surface_type": "plane", "normal": "+z"}},
    )
    assert faces_prev["ok"] is True
    assert faces_prev["selected_count"] >= 1

    sketch_res = tg.call_tool("inv_check_sketch_quality", {"sketch_name": "Sketch1"})
    assert sketch_res["ok"] is True
    assert sketch_res["status"] == "pass"
