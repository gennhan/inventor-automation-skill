"""Phase 1B-1b unit tests for inv_part, inv_hole_features, inv_pattern,
extended inv_enums, and MCP governance/discovery wiring.

All Autodesk Inventor COM interactions are strictly mocked (1-based indexing,
internal cm/rad units) so tests run deterministically offline without live Inventor.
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
import inv_enums  # noqa: E402
import inv_hole_features  # noqa: E402
import inv_part  # noqa: E402
import inv_pattern  # noqa: E402
import policy  # noqa: E402
import server as mcp_server  # noqa: E402


# ---------------------------------------------------------------------------
# Strict 1-Based Mock Inventor COM Harness (cm / rad internal units)
# ---------------------------------------------------------------------------


class MockComCollection:
    """Strict 1-based COM collection mock."""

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


class MockPoint2d:
    def __init__(self, x_cm: float, y_cm: float) -> None:
        self.X = float(x_cm)
        self.Y = float(y_cm)


class MockPoint3d:
    def __init__(self, x_cm: float, y_cm: float, z_cm: float = 0.0) -> None:
        self.X = float(x_cm)
        self.Y = float(y_cm)
        self.Z = float(z_cm)


class MockBox:
    def __init__(self, lo_cm: tuple[float, float, float], hi_cm: tuple[float, float, float]) -> None:
        self.MinPoint = MockPoint3d(*lo_cm)
        self.MaxPoint = MockPoint3d(*hi_cm)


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


class MockTransientGeometry:
    def CreatePoint2d(self, x_cm: float, y_cm: float) -> MockPoint2d:
        return MockPoint2d(x_cm, y_cm)

    def CreatePoint(self, x_cm: float, y_cm: float, z_cm: float) -> MockPoint3d:
        return MockPoint3d(x_cm, y_cm, z_cm)


class MockTransientObjects:
    def CreateEdgeCollection(self) -> MockComCollection:
        return MockComCollection()

    def CreateFaceCollection(self) -> MockComCollection:
        return MockComCollection()

    def CreateObjectCollection(self) -> MockComCollection:
        return MockComCollection()


class MockSketchPoint:
    def __init__(self, pt: MockPoint2d, hole_center: bool = True) -> None:
        self.Type = int(inv_enums.ObjectTypeEnum.kSketchPointObject)
        self.Geometry = pt
        self.HoleCenter = bool(hole_center)


class MockSketchLine:
    def __init__(self, p1: Any, p2: Any) -> None:
        self.Type = int(inv_enums.ObjectTypeEnum.kSketchLineObject)
        self.StartSketchPoint = p1 if isinstance(p1, MockSketchPoint) else MockSketchPoint(p1, False)
        self.EndSketchPoint = p2 if isinstance(p2, MockSketchPoint) else MockSketchPoint(p2, False)
        self.Construction = False
        self.Centerline = False
        self.Reference = False


class MockSketchCircle:
    def __init__(self, center: MockPoint2d, radius_cm: float) -> None:
        self.Type = int(inv_enums.ObjectTypeEnum.kSketchCircleObject)
        self.CenterSketchPoint = MockSketchPoint(center, False)
        self.Radius = float(radius_cm)
        self.Construction = False
        self.Reference = False


class MockSketchArc:
    def __init__(self, center: MockPoint2d, start: MockPoint2d, end: MockPoint2d, ccw: bool = True) -> None:
        self.Type = int(inv_enums.ObjectTypeEnum.kSketchArcObject)
        self.CenterSketchPoint = MockSketchPoint(center, False)
        self.StartSketchPoint = MockSketchPoint(start, False)
        self.EndSketchPoint = MockSketchPoint(end, False)
        self.Radius = math.hypot(start.X - center.X, start.Y - center.Y)
        self.CounterClockwise = bool(ccw)
        self.Construction = False
        self.Reference = False


class MockPlanarSketch:
    def __init__(self, name: str, plane: Any, use_face_edges: bool = False) -> None:
        self.Name = name
        self.Plane = plane
        self.UseFaceEdges = use_face_edges
        self.Type = int(inv_enums.ObjectTypeEnum.kPlanarSketchObject)
        self.ConstraintStatus = int(inv_enums.ConstraintStatusEnum.kFullyConstrainedConstraintStatus)
        self.HealthStatus = int(inv_enums.HealthStatusEnum.kUpToDateHealth)
        self.solved = 0
        self.exited = 0
        self.entities: list[Any] = []
        self.lines_list: list[Any] = []
        self.circles_list: list[Any] = []
        self.arcs_list: list[Any] = []
        self.points_list: list[Any] = []
        self.splines_list: list[Any] = []
        self.constraints_log: list[tuple[str, tuple[Any, ...]]] = []
        self.dimensions_log: list[tuple[str, Any]] = []
        self.SketchLines = self._make_lines_api()
        self.SketchCircles = self._make_circles_api()
        self.SketchArcs = self._make_arcs_api()
        self.SketchPoints = self._make_points_api()
        self.SketchSplines = self._make_splines_api()
        self.GeometricConstraints = self._make_gc_api()
        self.DimensionConstraints = self._make_dc_api()
        self.Profiles = SimpleNamespace(
            Count=0,
            Item=lambda i: None,
            AddForSolid=lambda: SimpleNamespace(Name=f"Profile_{self.Name}", Sketch=self),
        )

    @property
    def SketchEntities(self) -> MockComCollection:
        return MockComCollection(self.entities)

    def _make_lines_api(self) -> Any:
        sketch = self

        class LinesAPI:
            @property
            def Count(self) -> int:
                return len(sketch.lines_list)

            def Item(self, idx: int) -> Any:
                return sketch.lines_list[idx - 1]

            def AddByTwoPoints(self, p1: Any, p2: Any) -> MockSketchLine:
                ln = MockSketchLine(p1, p2)
                sketch.lines_list.append(ln)
                sketch.entities.append(ln)
                return ln

            def AddAsTwoPointRectangle(self, p1: MockPoint2d, p2: MockPoint2d) -> MockComCollection:
                c1 = MockPoint2d(p1.X, p1.Y)
                c2 = MockPoint2d(p2.X, p1.Y)
                c3 = MockPoint2d(p2.X, p2.Y)
                c4 = MockPoint2d(p1.X, p2.Y)
                segs = [
                    self.AddByTwoPoints(c1, c2),
                    self.AddByTwoPoints(c2, c3),
                    self.AddByTwoPoints(c3, c4),
                    self.AddByTwoPoints(c4, c1),
                ]
                return MockComCollection(segs)

            def AddAsTwoPointCenteredRectangle(self, center: MockPoint2d, corner: MockPoint2d) -> MockComCollection:
                dx = corner.X - center.X
                dy = corner.Y - center.Y
                return self.AddAsTwoPointRectangle(
                    MockPoint2d(center.X - dx, center.Y - dy),
                    MockPoint2d(center.X + dx, center.Y + dy),
                )

            def AddAsPolygon(self, sides: int, center: MockPoint2d, circum: MockPoint2d, inscribed: bool) -> MockComCollection:
                r = math.hypot(circum.X - center.X, circum.Y - center.Y)
                pts = [
                    MockPoint2d(
                        center.X + r * math.cos(2 * math.pi * k / sides),
                        center.Y + r * math.sin(2 * math.pi * k / sides),
                    )
                    for k in range(sides)
                ]
                segs = [self.AddByTwoPoints(pts[k], pts[(k + 1) % sides]) for k in range(sides)]
                return MockComCollection(segs)

        return LinesAPI()

    def _make_circles_api(self) -> Any:
        sketch = self

        class CirclesAPI:
            @property
            def Count(self) -> int:
                return len(sketch.circles_list)

            def Item(self, idx: int) -> Any:
                return sketch.circles_list[idx - 1]

            def AddByCenterRadius(self, center: MockPoint2d, radius_cm: float) -> MockSketchCircle:
                c = MockSketchCircle(center, radius_cm)
                sketch.circles_list.append(c)
                sketch.entities.append(c)
                return c

        return CirclesAPI()

    def _make_arcs_api(self) -> Any:
        sketch = self

        class ArcsAPI:
            @property
            def Count(self) -> int:
                return len(sketch.arcs_list)

            def Item(self, idx: int) -> Any:
                return sketch.arcs_list[idx - 1]

            def AddByCenterStartEndPoint(
                self, center: MockPoint2d, start: MockPoint2d, end: MockPoint2d, ccw: bool
            ) -> MockSketchArc:
                a = MockSketchArc(center, start, end, ccw)
                sketch.arcs_list.append(a)
                sketch.entities.append(a)
                return a

            def AddByCenterStartSweepAngle(
                self, center: MockPoint2d, radius_cm: float, start_rad: float, sweep_rad: float
            ) -> MockSketchArc:
                s = MockPoint2d(center.X + radius_cm * math.cos(start_rad), center.Y + radius_cm * math.sin(start_rad))
                e = MockPoint2d(
                    center.X + radius_cm * math.cos(start_rad + sweep_rad),
                    center.Y + radius_cm * math.sin(start_rad + sweep_rad),
                )
                return self.AddByCenterStartEndPoint(center, s, e, sweep_rad > 0)

        return ArcsAPI()

    def _make_points_api(self) -> Any:
        sketch = self

        class PointsAPI:
            @property
            def Count(self) -> int:
                return len(sketch.points_list)

            def Item(self, idx: int) -> Any:
                return sketch.points_list[idx - 1]

            def Add(self, pt: MockPoint2d, hole_center: bool = True) -> MockSketchPoint:
                sp = MockSketchPoint(pt, hole_center)
                sketch.points_list.append(sp)
                sketch.entities.append(sp)
                return sp

        return PointsAPI()

    def _make_splines_api(self) -> Any:
        sketch = self

        class SplinesAPI:
            def Add(self, fit_points: MockComCollection, fit_method: int = 26370) -> SimpleNamespace:
                sp = SimpleNamespace(
                    Type=int(inv_enums.ObjectTypeEnum.kSketchSplineObject),
                    FitPoints=fit_points,
                    FitMethod=fit_method,
                    Closed=False,
                )
                sketch.splines_list.append(sp)
                sketch.entities.append(sp)
                return sp

        return SplinesAPI()

    def _make_gc_api(self) -> Any:
        sketch = self
        items: list[Any] = []

        class GCAPI:
            @property
            def Count(self) -> int:
                return len(items)

            def Item(self, idx: int) -> Any:
                return items[idx - 1]

            def _rec(self, name: str, obj_type: int, *args: Any) -> SimpleNamespace:
                sketch.constraints_log.append((name, args))
                c = SimpleNamespace(Type=obj_type, Args=args)
                items.append(c)
                return c

            def AddCoincident(self, a: Any, b: Any) -> Any:
                return self._rec("coincident", int(inv_enums.ObjectTypeEnum.kCoincidentConstraintObject), a, b)

            def AddHorizontal(self, a: Any) -> Any:
                return self._rec("horizontal", int(inv_enums.ObjectTypeEnum.kHorizontalConstraintObject), a)

            def AddVertical(self, a: Any) -> Any:
                return self._rec("vertical", int(inv_enums.ObjectTypeEnum.kVerticalConstraintObject), a)

            def AddParallel(self, a: Any, b: Any) -> Any:
                return self._rec("parallel", int(inv_enums.ObjectTypeEnum.kParallelConstraintObject), a, b)

            def AddPerpendicular(self, a: Any, b: Any) -> Any:
                return self._rec("perpendicular", int(inv_enums.ObjectTypeEnum.kPerpendicularConstraintObject), a, b)

            def AddTangent(self, a: Any, b: Any) -> Any:
                return self._rec("tangent", int(inv_enums.ObjectTypeEnum.kTangentSketchConstraintObject), a, b)

            def AddConcentric(self, a: Any, b: Any) -> Any:
                return self._rec("concentric", int(inv_enums.ObjectTypeEnum.kConcentricConstraintObject), a, b)

            def AddEqualLength(self, a: Any, b: Any) -> Any:
                return self._rec("equal_length", int(inv_enums.ObjectTypeEnum.kEqualLengthConstraintObject), a, b)

            def AddEqualRadius(self, a: Any, b: Any) -> Any:
                return self._rec("equal_radius", int(inv_enums.ObjectTypeEnum.kEqualRadiusConstraintObject), a, b)

            def AddSymmetry(self, a: Any, b: Any, axis: Any) -> Any:
                return self._rec("symmetry", int(inv_enums.ObjectTypeEnum.kSymmetryConstraintObject), a, b, axis)

        return GCAPI()

    def _make_dc_api(self) -> Any:
        sketch = self
        items: list[Any] = []

        class DCAPI:
            @property
            def Count(self) -> int:
                return len(items)

            def Item(self, idx: int) -> Any:
                return items[idx - 1]

            def _make_dim(self, kind: str, obj_type: int, driven: bool, units: str = "cm") -> SimpleNamespace:
                param = SimpleNamespace(Name=f"d{len(items) + 1}", Value=1.0, Units=units, Expression="")
                dim = SimpleNamespace(Type=obj_type, Driven=bool(driven), Parameter=param)
                items.append(dim)
                sketch.dimensions_log.append((kind, dim))
                return dim

            def AddTwoPointDistance(self, p1: Any, p2: Any, ori: int, text_pt: Any, driven: bool = False) -> Any:
                return self._make_dim("distance", int(inv_enums.ObjectTypeEnum.kTwoPointDistanceDimConstraintObject), driven)

            def AddDiameter(self, ent: Any, text_pt: Any, driven: bool = False) -> Any:
                return self._make_dim("diameter", int(inv_enums.ObjectTypeEnum.kDiameterDimConstraintObject), driven)

            def AddRadius(self, ent: Any, text_pt: Any, driven: bool = False) -> Any:
                return self._make_dim("radius", int(inv_enums.ObjectTypeEnum.kRadiusDimConstraintObject), driven)

            def AddTwoLineAngle(self, l1: Any, l2: Any, text_pt: Any, driven: bool = False) -> Any:
                return self._make_dim("angle", int(inv_enums.ObjectTypeEnum.kTwoLineAngleDimConstraintObject), driven, units="rad")

        return DCAPI()

    def Solve(self) -> None:
        self.solved += 1

    def ExitEdit(self) -> None:
        self.exited += 1


class MockPartFeature:
    def __init__(self, name: str, obj_type: int, payload: dict[str, Any] | None = None) -> None:
        self.Name = name
        self.Type = obj_type
        self.HealthStatus = int(inv_enums.HealthStatusEnum.kUpToDateHealth)
        self.Suppressed = False
        self.payload = payload or {}
        self.deleted = False
        self.delete_args: tuple[bool, bool, bool] | None = None

    def Delete(self, retain_sketches: bool = False, retain_dep: bool = False, retain_wf: bool = False) -> None:
        self.deleted = True
        self.delete_args = (retain_sketches, retain_dep, retain_wf)


def _make_mock_box_body() -> SimpleNamespace:
    """Create a 100mm x 60mm x 20mm solid box body in cm (10 x 6 x 2 cm) with 6 faces and 4 vertical edges."""
    top_face = SimpleNamespace(
        TransientKey=101,
        SurfaceType=int(inv_enums.SurfaceTypeEnum.kPlaneSurface),
        Geometry=SimpleNamespace(RootPoint=MockPoint3d(5.0, 3.0, 2.0), Normal=MockPoint3d(0.0, 0.0, 1.0)),
        Evaluator=SimpleNamespace(Area=60.0, RangeBox=MockBox((0.0, 0.0, 2.0), (10.0, 6.0, 2.0))),
        PointOnFace=MockPoint3d(5.0, 3.0, 2.0),
        IsParamReversed=False,
        CreatedByFeature=SimpleNamespace(Name="Base_Boss"),
        Edges=MockComCollection([None, None, None, None]),
    )
    side_face = SimpleNamespace(
        TransientKey=102,
        SurfaceType=int(inv_enums.SurfaceTypeEnum.kPlaneSurface),
        Geometry=SimpleNamespace(RootPoint=MockPoint3d(10.0, 3.0, 1.0), Normal=MockPoint3d(1.0, 0.0, 0.0)),
        Evaluator=SimpleNamespace(Area=12.0, RangeBox=MockBox((10.0, 0.0, 0.0), (10.0, 6.0, 2.0))),
        PointOnFace=MockPoint3d(10.0, 3.0, 1.0),
        IsParamReversed=False,
        CreatedByFeature=SimpleNamespace(Name="Base_Boss"),
        Edges=MockComCollection([None, None, None, None]),
    )

    def _vert_edge(tk: int, x_cm: float, y_cm: float) -> SimpleNamespace:
        mid = [x_cm, y_cm, 1.0]
        return SimpleNamespace(
            TransientKey=tk,
            GeometryType=int(inv_enums.CurveTypeEnum.kLineSegmentCurve),
            StartVertex=SimpleNamespace(Point=MockPoint3d(x_cm, y_cm, 0.0)),
            StopVertex=SimpleNamespace(Point=MockPoint3d(x_cm, y_cm, 2.0)),
            Evaluator=SimpleNamespace(
                RangeBox=MockBox((x_cm, y_cm, 0.0), (x_cm, y_cm, 2.0)),
                GetParamExtents=lambda: (0.0, 1.0),
                GetLengthAtParam=lambda a, b: 2.0,
                GetPointAtParam=lambda params, m=mid: m,
                GetTangent=lambda params: [0.0, 0.0, 1.0],
            ),
            Geometry=SimpleNamespace(
                StartPoint=MockPoint3d(x_cm, y_cm, 0.0),
                EndPoint=MockPoint3d(x_cm, y_cm, 2.0),
                MidPoint=MockPoint3d(*mid),
                Direction=MockPoint3d(0.0, 0.0, 1.0),
            ),
            Faces=MockComCollection([top_face, side_face]),
        )

    edges = [
        _vert_edge(201, 0.0, 0.0),
        _vert_edge(202, 10.0, 0.0),
        _vert_edge(203, 10.0, 6.0),
        _vert_edge(204, 0.0, 6.0),
    ]
    return SimpleNamespace(
        Name="Solid1",
        IsSolid=True,
        Visible=True,
        Volume=120.0,
        RangeBox=MockBox((0.0, 0.0, 0.0), (10.0, 6.0, 2.0)),
        Faces=MockComCollection([top_face, side_face]),
        Edges=MockComCollection(edges),
        ConvexEdges=MockComCollection(edges),
        ConcaveEdges=MockComCollection([]),
    )


def build_mock_inventor(major: int = 25, tmp_templates: Path | None = None) -> tuple[Any, Any, dict[str, list[Any]]]:
    """Build a complete mocked Inventor Application + active Metric PartDocument."""
    calls: dict[str, list[Any]] = {
        "extrude": [],
        "revolve": [],
        "fillet": [],
        "chamfer": [],
        "shell": [],
        "hole": [],
        "tap_info": [],
        "rect_pattern": [],
        "circ_pattern": [],
        "mirror": [],
        "workplane": [],
    }
    all_features: list[MockPartFeature] = []
    sketches_list: list[MockPlanarSketch] = []

    work_planes = MockComCollection(
        [
            SimpleNamespace(Name="YZ Plane", Type=int(inv_enums.ObjectTypeEnum.kWorkPlaneObject)),
            SimpleNamespace(Name="XZ Plane", Type=int(inv_enums.ObjectTypeEnum.kWorkPlaneObject)),
            SimpleNamespace(Name="XY Plane", Type=int(inv_enums.ObjectTypeEnum.kWorkPlaneObject)),
        ]
    )

    def _add_wp_offset(base: Any, offset_cm: float, construction: bool = False) -> SimpleNamespace:
        wp = SimpleNamespace(
            Name=f"Work Plane{work_planes.Count - 2}",
            Base=base,
            OffsetCm=offset_cm,
            Construction=construction,
        )
        work_planes.Add(wp)
        calls["workplane"].append(("offset", base, offset_cm, construction))
        return wp

    def _add_wp_angle(axis: Any, plane: Any, angle_rad: float, construction: bool = False) -> SimpleNamespace:
        wp = SimpleNamespace(
            Name=f"Work Plane{work_planes.Count - 2}",
            Axis=axis,
            Plane=plane,
            AngleRad=angle_rad,
            Construction=construction,
        )
        work_planes.Add(wp)
        calls["workplane"].append(("angle", axis, plane, angle_rad, construction))
        return wp

    work_planes.AddByPlaneAndOffset = _add_wp_offset  # type: ignore[attr-defined]
    work_planes.AddByLinePlaneAndAngle = _add_wp_angle  # type: ignore[attr-defined]

    work_axes = MockComCollection(
        [
            SimpleNamespace(Name="X Axis", Type=int(inv_enums.ObjectTypeEnum.kWorkAxisObject)),
            SimpleNamespace(Name="Y Axis", Type=int(inv_enums.ObjectTypeEnum.kWorkAxisObject)),
            SimpleNamespace(Name="Z Axis", Type=int(inv_enums.ObjectTypeEnum.kWorkAxisObject)),
        ]
    )

    class SketchesCol:
        @property
        def Count(self) -> int:
            return len(sketches_list)

        def Item(self, idx: int) -> MockPlanarSketch:
            return sketches_list[idx - 1]

        def Add(self, planar_entity: Any, use_face_edges: bool = False) -> MockPlanarSketch:
            sk = MockPlanarSketch(f"Sketch{len(sketches_list) + 1}", planar_entity, use_face_edges)
            sketches_list.append(sk)
            return sk

    # ExtrudeFeatures
    class ExtrudeFeaturesAPI:
        def CreateExtrudeDefinition(self, profile: Any, operation: int) -> Any:
            defn = SimpleNamespace(
                Profile=profile,
                Operation=operation,
                ExtentType=None,
                DistanceCm=None,
                Direction=None,
                ToEntity=None,
                ExtendToFace=False,
                TaperAngle=0.0,
            )
            defn.SetDistanceExtent = lambda dist_cm, direction: (
                setattr(defn, "ExtentType", "distance"),
                setattr(defn, "DistanceCm", dist_cm),
                setattr(defn, "Direction", direction),
            )
            defn.SetThroughAllExtent = lambda direction: (
                setattr(defn, "ExtentType", "through_all"),
                setattr(defn, "Direction", direction),
            )
            defn.SetToExtent = lambda to_ent, extend: (
                setattr(defn, "ExtentType", "to_face"),
                setattr(defn, "ToEntity", to_ent),
                setattr(defn, "ExtendToFace", extend),
            )
            return defn

        def Add(self, defn: Any) -> MockPartFeature:
            feat = MockPartFeature(
                f"Extrusion{len(all_features) + 1}",
                int(inv_enums.ObjectTypeEnum.kExtrudeFeatureObject),
                {"defn": defn},
            )
            all_features.append(feat)
            calls["extrude"].append(defn)
            return feat

    # RevolveFeatures
    class RevolveFeaturesAPI:
        def AddFull(self, profile: Any, axis_entity: Any, operation: int) -> MockPartFeature:
            feat = MockPartFeature(
                f"Revolution{len(all_features) + 1}",
                int(inv_enums.ObjectTypeEnum.kRevolveFeatureObject),
            )
            all_features.append(feat)
            calls["revolve"].append(("full", profile, axis_entity, operation))
            return feat

        def AddByAngle(
            self, profile: Any, axis_entity: Any, angle_rad: float, direction: int, operation: int
        ) -> MockPartFeature:
            feat = MockPartFeature(
                f"Revolution{len(all_features) + 1}",
                int(inv_enums.ObjectTypeEnum.kRevolveFeatureObject),
            )
            all_features.append(feat)
            calls["revolve"].append(("angle", profile, axis_entity, angle_rad, direction, operation))
            return feat

    # FilletFeatures
    class FilletFeaturesAPI:
        def AddSimple(
            self,
            edge_col: MockComCollection,
            radius_cm: float,
            all_fillets: bool = False,
            all_rounds: bool = False,
            auto_chain: bool = False,
        ) -> MockPartFeature:
            feat = MockPartFeature(
                f"Fillet{len(all_features) + 1}",
                int(inv_enums.ObjectTypeEnum.kFilletFeatureObject),
            )
            all_features.append(feat)
            calls["fillet"].append((edge_col.Count, radius_cm, auto_chain))
            return feat

    # ChamferFeatures
    class ChamferFeaturesAPI:
        def AddUsingDistance(self, edge_col: MockComCollection, dist_cm: float, auto_chain: bool = False) -> MockPartFeature:
            feat = MockPartFeature(f"Chamfer{len(all_features) + 1}", int(inv_enums.ObjectTypeEnum.kChamferFeatureObject))
            all_features.append(feat)
            calls["chamfer"].append(("equal_distance", edge_col.Count, dist_cm, auto_chain))
            return feat

        def AddUsingDistanceAndAngle(
            self, edge_col: MockComCollection, face: Any, dist_cm: float, angle_rad: float, auto_chain: bool = False
        ) -> MockPartFeature:
            feat = MockPartFeature(f"Chamfer{len(all_features) + 1}", int(inv_enums.ObjectTypeEnum.kChamferFeatureObject))
            all_features.append(feat)
            calls["chamfer"].append(("distance_angle", edge_col.Count, face, dist_cm, angle_rad, auto_chain))
            return feat

        def AddUsingTwoDistances(
            self, edge_col: MockComCollection, face: Any, d1_cm: float, d2_cm: float, auto_chain: bool = False
        ) -> MockPartFeature:
            feat = MockPartFeature(f"Chamfer{len(all_features) + 1}", int(inv_enums.ObjectTypeEnum.kChamferFeatureObject))
            all_features.append(feat)
            calls["chamfer"].append(("two_distances", edge_col.Count, face, d1_cm, d2_cm, auto_chain))
            return feat

    # ShellFeatures
    class ShellFeaturesAPI:
        def CreateShellDefinition(self, face_col: MockComCollection, thickness_cm: float, direction: int) -> Any:
            return SimpleNamespace(InputFaces=face_col, Thickness=thickness_cm, Direction=direction)

        def Add(self, defn: Any) -> MockPartFeature:
            feat = MockPartFeature(f"Shell{len(all_features) + 1}", int(inv_enums.ObjectTypeEnum.kShellFeatureObject))
            all_features.append(feat)
            calls["shell"].append((defn.InputFaces.Count, defn.Thickness, defn.Direction))
            return feat

    # HoleFeatures
    class HoleFeaturesAPI:
        def CreateSketchPlacementDefinition(self, pts_col: MockComCollection) -> Any:
            return SimpleNamespace(Type=int(inv_enums.ObjectTypeEnum.kSketchHolePlacementDefinitionObject), Points=pts_col)

        def CreateTapInfo(self, *args: Any) -> Any:
            calls["tap_info"].append(args)
            return SimpleNamespace(Type=int(inv_enums.ObjectTypeEnum.kHoleTapInfoObject), Args=args)

        def _rec(self, kind: str, *args: Any) -> MockPartFeature:
            feat = MockPartFeature(f"Hole{len(all_features) + 1}", int(inv_enums.ObjectTypeEnum.kHoleFeatureObject))
            all_features.append(feat)
            calls["hole"].append((kind, args))
            return feat

        def AddDrilledByThroughAllExtent(self, *args: Any) -> MockPartFeature:
            return self._rec("drilled_through", *args)

        def AddDrilledByDistanceExtent(self, *args: Any) -> MockPartFeature:
            return self._rec("drilled_distance", *args)

        def AddCBoreByThroughAllExtent(self, *args: Any) -> MockPartFeature:
            return self._rec("cbore_through", *args)

        def AddCBoreByDistanceExtent(self, *args: Any) -> MockPartFeature:
            return self._rec("cbore_distance", *args)

        def AddCSinkByThroughAllExtent(self, *args: Any) -> MockPartFeature:
            return self._rec("csink_through", *args)

        def AddCSinkByDistanceExtent(self, *args: Any) -> MockPartFeature:
            return self._rec("csink_distance", *args)

        def AddSpotFaceByThroughAllExtent(self, *args: Any) -> MockPartFeature:
            return self._rec("spotface_through", *args)

        def AddSpotFaceByDistanceExtent(self, *args: Any) -> MockPartFeature:
            return self._rec("spotface_distance", *args)

    # Pattern & Mirror Features
    class RectPatternAPI:
        def CreateDefinition(self, parents: Any, x_ent: Any, x_nat: bool, x_cnt: int, x_sp: float, x_st: int) -> Any:
            return SimpleNamespace(
                ParentFeatures=parents,
                XDirectionEntity=x_ent,
                NaturalXDirection=x_nat,
                XCount=x_cnt,
                XSpacing=x_sp,
                XDirectionSpacingType=x_st,
                YDirectionEntity=None,
                NaturalYDirection=True,
                YCount=1,
                YSpacing=0.0,
                YDirectionSpacingType=None,
                ComputeType=None,
                PatternOfBody=False,
                XDirectionMidPlanePattern=False,
                YDirectionMidPlanePattern=False,
            )

        def AddByDefinition(self, defn: Any) -> MockPartFeature:
            feat = MockPartFeature(
                f"Rectangular Pattern{len(all_features) + 1}",
                int(inv_enums.ObjectTypeEnum.kRectangularPatternFeatureObject),
            )
            all_features.append(feat)
            calls["rect_pattern"].append(defn)
            return feat

    class CircPatternAPI:
        def CreateDefinition(self, parents: Any, axis: Any, nat: bool, cnt: int, ang_rad: float, fit: bool) -> Any:
            return SimpleNamespace(
                ParentFeatures=parents,
                RotationAxis=axis,
                NaturalRotationAxisDirection=nat,
                Count=cnt,
                Angle=ang_rad,
                FitWithinAngle=fit,
                ComputeType=None,
                PositioningMethod=None,
                PatternOfBody=False,
                MidPlanePattern=False,
            )

        def AddByDefinition(self, defn: Any) -> MockPartFeature:
            feat = MockPartFeature(
                f"Circular Pattern{len(all_features) + 1}",
                int(inv_enums.ObjectTypeEnum.kCircularPatternFeatureObject),
            )
            all_features.append(feat)
            calls["circ_pattern"].append(defn)
            return feat

    class MirrorAPI:
        def CreateDefinition(self, parents: Any, plane: Any, compute: int) -> Any:
            return SimpleNamespace(
                ParentFeatures=parents,
                MirrorPlaneEntity=plane,
                ComputeType=compute,
                MirrorOfBody=False,
                RemoveOriginal=False,
            )

        def AddByDefinition(self, defn: Any) -> MockPartFeature:
            feat = MockPartFeature(
                f"Mirror{len(all_features) + 1}",
                int(inv_enums.ObjectTypeEnum.kMirrorFeatureObject),
            )
            all_features.append(feat)
            calls["mirror"].append(defn)
            return feat

    class FeaturesContainer:
        def __init__(self) -> None:
            self.ExtrudeFeatures = ExtrudeFeaturesAPI()
            self.RevolveFeatures = RevolveFeaturesAPI()
            self.FilletFeatures = FilletFeaturesAPI()
            self.ChamferFeatures = ChamferFeaturesAPI()
            self.ShellFeatures = ShellFeaturesAPI()
            self.HoleFeatures = HoleFeaturesAPI()
            self.RectangularPatternFeatures = RectPatternAPI()
            self.CircularPatternFeatures = CircPatternAPI()
            self.MirrorFeatures = MirrorAPI()

        @property
        def Count(self) -> int:
            return len(all_features)

        def Item(self, idx: int) -> MockPartFeature:
            return all_features[idx - 1]

    comp_def = SimpleNamespace(
        WorkPlanes=work_planes,
        WorkAxes=work_axes,
        Sketches=SketchesCol(),
        Features=FeaturesContainer(),
        SurfaceBodies=MockComCollection([_make_mock_box_body()]),
    )

    update_calls: list[bool] = []
    doc = SimpleNamespace(
        DocumentType=int(inv_enums.DocumentTypeEnum.kPartDocumentObject),
        DisplayName="TestPart.ipt",
        FullFileName="",
        Dirty=True,
        UnitsOfMeasure=SimpleNamespace(
            LengthUnits=int(inv_enums.UnitsTypeEnum.kMillimeterLengthUnits),
            AngleUnits=int(inv_enums.UnitsTypeEnum.kDegreeAngleUnits),
            MassUnits=int(inv_enums.UnitsTypeEnum.kGramMassUnits),
        ),
        ComponentDefinition=comp_def,
        Update2=lambda accept=True: (update_calls.append(bool(accept)), True)[1],
        SaveAs=lambda path, copy=False: setattr(doc, "FullFileName", path),
    )
    doc.update_calls = update_calls

    docs_col = MockComCollection([doc])

    def _docs_add(doc_type: int, tpl: str, visible: bool = True) -> Any:
        docs_col._items.append(doc)
        doc.LastTemplate = tpl
        return doc

    docs_col.Add = _docs_add  # type: ignore[method-assign]

    txn_mgr = MockTransactionManager()
    app = SimpleNamespace(
        Visible=True,
        SilentOperation=False,
        SoftwareVersion=SimpleNamespace(Major=major, Minor=0, DisplayName=f"Inventor {1996 + major}"),
        TransactionManager=txn_mgr,
        TransientGeometry=MockTransientGeometry(),
        TransientObjects=MockTransientObjects(),
        FileOptions=SimpleNamespace(TemplatesPath=str(tmp_templates) if tmp_templates else ""),
        Documents=docs_col,
        ActiveDocument=doc,
        ActiveView=SimpleNamespace(
            Camera=SimpleNamespace(Fit=lambda: None, ApplyWithoutTransition=lambda: None)
        ),
    )
    return app, doc, calls


# ---------------------------------------------------------------------------
# 1. Verified TypeLib Enum Tests
# ---------------------------------------------------------------------------


def test_phase1b1b_verified_typelib_enums() -> None:
    assert int(inv_enums.PartFeatureOperationEnum.kJoinOperation) == 20481
    assert int(inv_enums.PartFeatureOperationEnum.kCutOperation) == 20482
    assert int(inv_enums.PartFeatureOperationEnum.kIntersectOperation) == 20483
    assert int(inv_enums.PartFeatureOperationEnum.kNewBodyOperation) == 20485
    assert int(inv_enums.PartFeatureExtentDirectionEnum.kPositiveExtentDirection) == 20993
    assert int(inv_enums.PartFeatureExtentDirectionEnum.kNegativeExtentDirection) == 20994
    assert int(inv_enums.PartFeatureExtentDirectionEnum.kSymmetricExtentDirection) == 20995
    assert int(inv_enums.HoleTypeEnum.kDrilledHole) == 21505
    assert int(inv_enums.HoleTypeEnum.kCounterSinkHole) == 21506
    assert int(inv_enums.HoleTypeEnum.kCounterBoreHole) == 21507
    assert int(inv_enums.HoleTypeEnum.kSpotFaceHole) == 21508
    assert int(inv_enums.ChamferDefinitionTypeEnum.kDistance) == 26881
    assert int(inv_enums.ChamferDefinitionTypeEnum.kDistanceAndAngle) == 26882
    assert int(inv_enums.ChamferDefinitionTypeEnum.kTwoDistances) == 26883
    assert int(inv_enums.FilletTypeEnum.kEdgeFillet) == 61697
    assert int(inv_enums.ShellDirectionEnum.kInsideShellDirection) == 41217
    assert int(inv_enums.ShellDirectionEnum.kOutsideShellDirection) == 41218
    assert int(inv_enums.ShellDirectionEnum.kBothSidesShellDirection) == 41219
    assert int(inv_enums.PatternSpacingTypeEnum.kDefault) == 33537
    assert int(inv_enums.PatternComputeTypeEnum.kIdenticalCompute) == 47361


# ---------------------------------------------------------------------------
# 2. inv_part Tests (Template Creation, WorkPlanes, Sketch, Features, Health)
# ---------------------------------------------------------------------------


def test_new_metric_part_resolves_template_and_confirms_mmgs(tmp_path: Path) -> None:
    metric_dir = tmp_path / "Metric"
    metric_dir.mkdir()
    tpl = metric_dir / "Standard (mm).ipt"
    tpl.write_text("mock", encoding="utf-8")

    app, doc, _calls = build_mock_inventor(tmp_templates=tmp_path)
    doc.UnitsOfMeasure.LengthUnits = int(inv_enums.UnitsTypeEnum.kCentimeterLengthUnits)

    created, meta = inv_part.new_metric_part(app)
    assert created is doc
    assert meta["ok"] is True
    assert Path(meta["template_path"]).name == "Standard (mm).ipt"
    assert meta["units"]["confirmed"] is True
    assert meta["units"]["length"] == "mm"
    assert meta["units"]["adjusted"] is True
    assert app.SilentOperation is False


def test_workplane_offset_and_angle_mm_deg_conversion() -> None:
    app, doc, calls = build_mock_inventor()
    wp1, info1 = inv_part.create_offset_work_plane(app, doc, base_plane="XY", offset_mm=25.0, name="WP_Top")
    assert wp1.Name == "WP_Top"
    assert info1["offset_mm"] == 25.0
    assert calls["workplane"][0][0] == "offset"
    assert math.isclose(calls["workplane"][0][2], 2.5, rel_tol=1e-9)  # 25 mm -> 2.5 cm

    wp2, info2 = inv_part.create_angled_work_plane(app, doc, axis="X", base_plane="XY", angle_deg=30.0, name="WP_30")
    assert wp2.Name == "WP_30"
    assert info2["angle_deg"] == 30.0
    assert math.isclose(calls["workplane"][1][3], math.radians(30.0), rel_tol=1e-9)
    assert all(t.ended and not t.aborted for t in app.TransactionManager.txns)


def test_sketch_primitives_constraints_dimensions_and_extrude_revolve() -> None:
    app, doc, calls = build_mock_inventor()

    with inv_part.sketch(app, doc, plane="XY", name="BaseSketch") as sk_ref:
        c = inv_part.sketch_circle(app, sk_ref, 10.0, 20.0, 15.0)
        cl = inv_part.sketch_centerline(app, sk_ref, 0.0, 0.0, 0.0, 50.0)
        inv_part.add_geometric_constraint(sk_ref, "vertical", cl)
        dim = inv_part.add_sketch_dimension(app, sk_ref, "diameter", c, value_mm_or_deg=30.0)
        assert math.isclose(dim.Parameter.Value, 3.0, rel_tol=1e-9)  # 30 mm -> 3.0 cm
        assert cl.Construction is True and cl.Centerline is True
        assert math.isclose(c.Radius, 1.5, rel_tol=1e-9)

    assert sk_ref.sketch.solved == 1
    assert sk_ref.quality is not None

    feat, ext_res = inv_part.extrude_profile(
        app,
        doc,
        sk_ref,
        operation="join",
        extent_type="distance",
        distance_mm=40.0,
        direction="symmetric",
        taper_angle_deg=2.0,
        feature_name="MainBoss",
    )
    assert feat.Name == "MainBoss"
    assert ext_res["ok"] is True
    assert ext_res["status"] == "pass"
    assert ext_res["solid_body_count"] == 1
    assert ext_res["bounding_box_mm"]["size_mm"] == [100.0, 60.0, 20.0]
    assert len(doc.update_calls) >= 1 and doc.update_calls[-1] is True
    defn = calls["extrude"][0]
    assert defn.Operation == int(inv_enums.PartFeatureOperationEnum.kJoinOperation)
    assert defn.Direction == int(inv_enums.PartFeatureExtentDirectionEnum.kSymmetricExtentDirection)
    assert math.isclose(defn.DistanceCm, 4.0, rel_tol=1e-9)
    assert math.isclose(defn.TaperAngle, math.radians(2.0), rel_tol=1e-9)

    # Revolve around sketch centerline (partial angle)
    rfeat, rres = inv_part.revolve_profile(
        app, doc, "BaseSketch", axis="centerline", angle_deg=180.0, operation="join", feature_name="HalfRev"
    )
    assert rfeat.Name == "HalfRev"
    assert rres["full_revolve"] is False
    assert calls["revolve"][0][0] == "angle"
    assert math.isclose(calls["revolve"][0][3], math.pi, rel_tol=1e-9)


def test_fillet_chamfer_shell_with_edge_select_and_zero_match_fail_loud() -> None:
    app, doc, calls = build_mock_inventor()

    # Zero-match fillet MUST fail loud and never call FilletFeatures
    f_none, res_zero = inv_part.add_fillet(app, doc, radius_mm=3.0, edge_spec={"axis": "x"})
    assert f_none is None
    assert res_zero["ok"] is False
    assert res_zero["selected_count"] == 0
    assert len(calls["fillet"]) == 0

    # Dry-run matches 4 vertical edges without mutating
    f_dry, res_dry = inv_part.add_fillet(app, doc, radius_mm=3.0, edge_spec={"axis": "z"}, dry_run=True)
    assert f_dry is None
    assert res_dry["ok"] is True and res_dry["dry_run"] is True
    assert res_dry["selected_count"] == 4
    assert len(calls["fillet"]) == 0

    # Actual fillet creates feature with 4 edges and 0.3 cm radius
    f_ok, res_ok = inv_part.add_fillet(app, doc, radius_mm=3.0, edge_spec={"axis": "z"}, feature_name="CornerFillet")
    assert f_ok.Name == "CornerFillet"
    assert res_ok["ok"] is True
    assert calls["fillet"][0][0] == 4
    assert math.isclose(calls["fillet"][0][1], 0.3, rel_tol=1e-9)

    # Chamfer: equal_distance, distance_angle, two_distances
    inv_part.add_chamfer(app, doc, distance_mm=2.0, chamfer_type="equal_distance", edge_spec={"axis": "z"})
    inv_part.add_chamfer(app, doc, distance_mm=2.0, chamfer_type="distance_angle", angle_deg=30.0, edge_spec={"axis": "z"})
    inv_part.add_chamfer(app, doc, distance_mm=2.0, chamfer_type="two_distances", distance_two_mm=4.0, edge_spec={"axis": "z"})
    assert calls["chamfer"][0][0] == "equal_distance" and math.isclose(calls["chamfer"][0][2], 0.2)
    assert calls["chamfer"][1][0] == "distance_angle" and math.isclose(calls["chamfer"][1][4], math.radians(30.0))
    assert calls["chamfer"][2][0] == "two_distances" and math.isclose(calls["chamfer"][2][4], 0.4)

    # Shell with removed top face (+Z normal)
    s_feat, s_res = inv_part.add_shell(
        app, doc, thickness_mm=2.5, direction="inside", face_spec={"normal": "+z"}, feature_name="BoxShell"
    )
    assert s_feat.Name == "BoxShell"
    assert s_res["ok"] is True and s_res["removed_face_count"] == 1
    assert calls["shell"][0] == (1, pytest.approx(0.25), int(inv_enums.ShellDirectionEnum.kInsideShellDirection))

    # Feature tree management: list, suppress, delete
    listing = inv_part.list_features(doc)
    assert listing["feature_count"] == 5
    sup = inv_part.set_feature_suppressed(app, doc, "BoxShell", suppressed=True)
    assert sup["suppressed"] is True
    deleted = inv_part.delete_feature(app, doc, "BoxShell", retain_consumed_sketches=True)
    assert deleted["deleted_feature"] == "BoxShell"
    assert s_feat.deleted is True and s_feat.delete_args == (True, False, False)


# ---------------------------------------------------------------------------
# 3. inv_hole_features Tests (Drilled, CBore, CSink, ISO Tap, Straight Slot)
# ---------------------------------------------------------------------------


def test_iso_metric_holes_batch_cbore_csink_and_tapped() -> None:
    app, doc, calls = build_mock_inventor()

    # Batch through drilled holes
    _f1, r1 = inv_hole_features.create_drilled_hole(
        app, doc, [[10.0, 10.0], [90.0, 10.0], [90.0, 50.0], [10.0, 50.0]], diameter_mm=6.6, through=True
    )
    assert r1["ok"] is True
    assert r1["feature_evidence"]["hole_count"] == 4
    assert calls["hole"][0][0] == "drilled_through"
    assert calls["hole"][0][1][0].Points.Count == 4
    assert math.isclose(calls["hole"][0][1][1], 0.66, rel_tol=1e-9)

    # Counterbore blind hole
    _f2, r2 = inv_hole_features.create_counterbore_hole(
        app, doc, [50.0, 30.0], hole_diameter_mm=6.6, counterbore_diameter_mm=11.0,
        counterbore_depth_mm=6.4, through=False, depth_mm=18.0, flat_bottom=True
    )
    assert r2["ok"] is True
    assert calls["hole"][1][0] == "cbore_distance"
    assert math.isclose(calls["hole"][1][1][4], 1.1, rel_tol=1e-9)  # 11 mm -> 1.1 cm
    assert math.isclose(calls["hole"][1][1][5], 0.64, rel_tol=1e-9)  # 6.4 mm -> 0.64 cm

    # Countersink through hole (default 90 deg ISO/TCVN)
    _f3, r3 = inv_hole_features.create_countersink_hole(
        app, doc, [25.0, 30.0], hole_diameter_mm=5.5, countersink_diameter_mm=10.4
    )
    assert r3["ok"] is True
    assert r3["feature_evidence"]["countersink_angle_deg"] == 90.0
    assert math.isclose(calls["hole"][2][1][4], math.radians(90.0), rel_tol=1e-9)

    # ISO Metric tapped hole (M8 -> M8x1.25, blind with thread_depth_mm=12, drill depth_mm=16)
    _f4, r4 = inv_hole_features.create_tapped_hole(
        app, doc, [75.0, 30.0], "M8", full_depth=False, thread_depth_mm=12.0, through=False, depth_mm=16.0
    )
    assert r4["ok"] is True
    ev4 = r4["feature_evidence"]
    assert ev4["tapped"] is True
    assert ev4["thread_type"] == "ISO Metric profile"
    assert ev4["thread_designation"] == "M8x1.25"
    assert ev4["thread_class"] == "6H"
    assert ev4["tap_drill_mm"] == 6.8
    # Verify CreateTapInfo args: (RightHanded=True, ThreadType, Designation, Class, FullTapDepth=False, ThreadDepth=1.2cm)
    tap_args = calls["tap_info"][0]
    assert tap_args[:5] == (True, "ISO Metric profile", "M8x1.25", "6H", False)
    assert math.isclose(tap_args[5], 1.2, rel_tol=1e-9)

    # Full-depth M10x1 fine pitch tapped hole omits optional 6th ThreadDepth arg
    _f5, r5 = inv_hole_features.create_tapped_hole(app, doc, [50.0, 15.0], "M10x1", full_depth=True, through=True)
    assert r5["feature_evidence"]["thread_designation"] == "M10x1"
    assert calls["tap_info"][1] == (True, "ISO Metric profile", "M10x1", "6H", True)


def test_straight_slot_tangent_geometry_and_major25_compatibility() -> None:
    # Verify pure 2-line + 2-semicircle tangent math (45-deg diagonal slot)
    geom = inv_part.compute_straight_slot_geometry(0.0, 0.0, 30.0, 40.0, width_mm=10.0)
    assert math.isclose(geom["center_to_center_mm"], 50.0, rel_tol=1e-9)
    assert math.isclose(geom["overall_length_mm"], 60.0, rel_tol=1e-9)
    assert math.isclose(geom["radius_mm"], 5.0, rel_tol=1e-9)
    # Check perpendicularity (tangent continuity at arc-line junctions): (p1_left - c1) . axis == 0
    v_rad = [geom["p1_left_mm"][i] - geom["start_center_mm"][i] for i in range(2)]
    dot = v_rad[0] * geom["axis_unit"][0] + v_rad[1] * geom["axis_unit"][1]
    assert abs(dot) < 1e-6
    assert math.isclose(math.hypot(*v_rad), 5.0, rel_tol=1e-6)
    # Side line lengths equal center-to-center distance
    top_len = math.dist(geom["p1_left_mm"], geom["p2_left_mm"])
    bot_len = math.dist(geom["p1_right_mm"], geom["p2_right_mm"])
    assert math.isclose(top_len, 50.0, rel_tol=1e-6)
    assert math.isclose(bot_len, 50.0, rel_tol=1e-6)

    # Run add_slot on Major 25 (Inventor 2021)
    app, doc, calls = build_mock_inventor(major=25)
    _feat, res = inv_hole_features.add_slot(
        app, doc, [20.0, 30.0], [60.0, 30.0], width_mm=12.0, through=True, name="MountSlot"
    )
    assert res["ok"] is True
    ev = res["feature_evidence"]
    assert ev["inventor_major"] == 25
    assert ev["slot_strategy_used"] == "PlanarSketch + ExtrudeFeatures"
    assert ev["recommended_slot_strategy"] == "PlanarSketch + ExtrudeCut"
    assert len(ev["constraints_added"]) == 6  # 4 tangent + parallel + equal_radius
    # Sketch must contain exactly 2 arcs and 2 lines
    slot_sketch = doc.ComponentDefinition.Sketches.Item(1)
    assert slot_sketch.SketchArcs.Count == 2
    assert slot_sketch.SketchLines.Count == 2
    assert calls["extrude"][0].Operation == int(inv_enums.PartFeatureOperationEnum.kCutOperation)
    assert calls["extrude"][0].ExtentType == "through_all"


# ---------------------------------------------------------------------------
# 4. inv_pattern Tests (Rectangular 1D/2D, Circular deg->rad, Mirror)
# ---------------------------------------------------------------------------


def test_rectangular_circular_and_mirror_patterns() -> None:
    app, doc, calls = build_mock_inventor()
    # Create a seed hole feature first
    _seed, _ = inv_hole_features.create_drilled_hole(app, doc, [10.0, 10.0], 6.0, feature_name="SeedHole")

    # 2D Rectangular Pattern (3x2, 20mm x 15mm, -Y flipped)
    p1, r1 = inv_pattern.rectangular_pattern(
        app,
        doc,
        "SeedHole",
        direction="X",
        spacing_mm=20.0,
        count=3,
        second_direction="-Y",
        second_spacing_mm=15.0,
        second_count=2,
        feature_name="HoleGrid",
    )
    assert p1.Name == "HoleGrid"
    assert r1["ok"] is True and r1["total_instances"] == 6
    rect_def = calls["rect_pattern"][0]
    assert rect_def.ParentFeatures.Count == 1
    assert rect_def.XCount == 3 and math.isclose(rect_def.XSpacing, 2.0, rel_tol=1e-9)
    assert rect_def.YCount == 2 and math.isclose(rect_def.YSpacing, 1.5, rel_tol=1e-9)
    assert rect_def.NaturalYDirection is False

    # Circular Pattern (6 instances around Z, 360 deg -> 2*pi rad)
    p2, r2 = inv_pattern.circular_pattern(
        app, doc, ["SeedHole"], axis="Z", count=6, angle_deg=360.0, equal_spacing=True, feature_name="BoltCircle"
    )
    assert p2.Name == "BoltCircle"
    assert r2["ok"] is True and r2["count"] == 6
    circ_def = calls["circ_pattern"][0]
    assert circ_def.ParentFeatures.Count == 1
    assert math.isclose(circ_def.Angle, 2.0 * math.pi, rel_tol=1e-9)
    assert circ_def.FitWithinAngle is True

    # Mirror Feature across YZ plane (solid body mirror test too)
    p3, r3 = inv_pattern.mirror_feature(
        app, doc, "SeedHole", mirror_plane="YZ", feature_name="MirrorHole"
    )
    assert p3.Name == "MirrorHole"
    assert r3["ok"] is True and r3["mirror_bodies"] is False
    assert calls["mirror"][0].MirrorPlaneEntity.Name == "YZ Plane"

    p4, r4 = inv_pattern.mirror_feature(
        app, doc, None, mirror_plane="XZ", mirror_bodies=True, feature_name="MirrorBody"
    )
    assert p4.Name == "MirrorBody"
    assert r4["mirror_bodies"] is True
    assert calls["mirror"][1].MirrorOfBody is True


# ---------------------------------------------------------------------------
# 5. Governance, Policy Classification & Discovery Wiring Tests
# ---------------------------------------------------------------------------


def test_mcp_policy_zero_unknown_and_discovery_wiring() -> None:
    reg = mcp_server.build_registry()
    all_names = reg.names()
    assert len(all_names) >= 29

    # ZERO UNKNOWN tools across the entire registry
    unknown_tools = [name for name in all_names if policy.classify(name)[0] is policy.Effect.UNKNOWN]
    assert unknown_tools == []

    # Verify explicit classification for every Phase 1B-1b tool
    assert policy.classify("inv_list_features")[0] is policy.Effect.READ
    for write_tool in (
        "inv_new_document",
        "inv_create_basic_part",
        "inv_create_work_plane",
        "inv_sketch_and_extrude",
        "inv_revolve",
        "inv_fillet",
        "inv_chamfer",
        "inv_shell",
        "inv_create_hole_feature",
        "inv_pattern",
        "inv_mirror_feature",
        "inv_set_feature_suppressed",
    ):
        assert policy.classify(write_tool)[0] is policy.Effect.WRITE, write_tool
    assert policy.classify("inv_delete_feature")[0] is policy.Effect.DESTRUCTIVE

    # Verify search discovery remains default (3 top-level tools)
    _srv, exposed = mcp_server.build_server(discovery_mode="search", tool_registry=reg)
    assert exposed == ["inv_search_tools", "inv_describe_tool", "inv_call_tool"]

    # Verify ToolGate enforces write gating & document_target binding in server approval mode
    strict_gate = gate.ToolGate(reg, mode="search", approval_mode="server")
    search_hits = strict_gate.search(query="fillet", limit=5)
    assert any(item["name"] == "inv_fillet" and item["approval_required"] is True for item in search_hits["tools"])

    desc = strict_gate.describe("inv_create_hole_feature")
    assert desc["ok"] is True
    assert desc["tool"]["effect"] == "write"
    assert desc["tool"]["document_target_required"] is True

    with pytest.raises(gate.ToolError, match="document_target"):
        strict_gate.call_tool("inv_fillet", {"radius_mm": 2.0})


def test_planar_face_sketch_and_mcp_dispatch(monkeypatch: pytest.MonkeyPatch) -> None:
    app, doc, _calls = build_mock_inventor()
    monkeypatch.setattr(mcp_server, "connect_inventor", lambda allow_launch=False: app)

    # Sketch + extrude on resolved planar top B-Rep face via face_spec
    feat, res = inv_part.sketch_and_extrude(
        app,
        doc,
        face_spec={"normal": "+z"},
        shape="rectangle",
        width_mm=40.0,
        height_mm=20.0,
        operation="cut",
        extent_type="through_all",
        direction="negative",
        feature_name="TopPocket",
    )
    assert feat.Name == "TopPocket"
    assert res["ok"] is True
    assert res["plane"].startswith("Face(")

    # Dispatch through ToolGate in default search/task mode
    reg = mcp_server.build_registry()
    task_gate = gate.ToolGate(reg, mode="search", approval_mode="task")
    hole_res = task_gate.call_tool(
        "inv_create_hole_feature",
        {
            "feature_kind": "tapped",
            "centers_mm": [[20.0, 20.0], [80.0, 20.0]],
            "thread_size": "M6",
            "through": True,
            "feature_name": "M6_Mount",
        },
    )
    assert hole_res["ok"] is True
    assert hole_res["feature_evidence"]["thread_designation"] == "M6x1"
    assert hole_res["feature_evidence"]["hole_count"] == 2

    feat_list = task_gate.call_tool("inv_list_features", {})
    assert feat_list["ok"] is True
    assert feat_list["feature_count"] == 2

