"""Regression tests for v1.1.0 manufacturing-readiness upgrades.

Covers:
(a) Automatic driving sketch dimensions and origin/symmetry constraints on rectangles,
    circles, sheet-metal base faces, and multi-hole bolt patterns (e.g. 120 x 80 plate
    and 90 x 50 4-hole pitch), over-constraint resilience, and native HoleFeatures
    preference in high-level part/spec builders.
(b) Live Inventor 2021 (Major 25) DrawingCurves() callable method vs CDispatch callable-
    collection vs property-style mock handling across Centermarks (kCircleCurve=5124,
    kCircularArcCurve=5125), HoleThreadNotes (visible hole edges via CreateGeometryIntent),
    AutoBalloons, and GD&T curve attachment.
(c) Safe default top-right KV border clearance for majority surface roughness symbols on
    A3 landscape, A4 portrait, A4 landscape, and explicit Border.RangeBox sheets (at least
    40 mm inward from border_right_mm, defaulting to 45 mm inward and 16 mm down).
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
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import inv_build_from_spec  # noqa: E402
import inv_drawing  # noqa: E402
import inv_drawing_package  # noqa: E402
import inv_enums  # noqa: E402
import inv_gdt_annotation  # noqa: E402
import inv_hole_features  # noqa: E402
import inv_part  # noqa: E402
import inv_sheet_metal  # noqa: E402


# ---------------------------------------------------------------------------
# Shared Strictly 1-Based COM Mocks (No Direct Python Iteration)
# ---------------------------------------------------------------------------


class _StrictComCollection:
    """Strictly 1-based COM collection mirroring late-bound Inventor COM."""

    def __init__(self, items: list[Any] | None = None) -> None:
        self._items: list[Any] = list(items or [])

    @property
    def Count(self) -> int:
        return len(self._items)

    def Item(self, idx: int) -> Any:
        if idx < 1 or idx > len(self._items):
            raise IndexError(f"1-based COM index {idx} out of range (Count={len(self._items)})")
        return self._items[idx - 1]

    def Add(self, item: Any) -> Any:
        self._items.append(item)
        return item

    def __iter__(self) -> Any:
        raise TypeError("Late-bound Inventor COM collection is not directly iterable; use Count + Item(i).")


class _CallableCDispatchCollection(_StrictComCollection):
    """Mirrors win32com.client.dynamic.CDispatch where collections expose __call__ (DISPID_VALUE)."""

    def __call__(self, *args: Any) -> Any:
        if not args:
            raise OSError(-2147352562, "DISP_E_BADPARAMCOUNT: CDispatch.__call__() requires Item index")
        return self.Item(int(args[0]))


class _Pt2d:
    def __init__(self, x: float, y: float) -> None:
        self.X = float(x)
        self.Y = float(y)


class _Pt3d:
    def __init__(self, x: float, y: float, z: float) -> None:
        self.X = float(x)
        self.Y = float(y)
        self.Z = float(z)


class _SketchPoint:
    def __init__(self, pt: _Pt2d, *, hole_center: bool = False, reference: bool = False) -> None:
        self.Type = int(inv_enums.ObjectTypeEnum.kSketchPointObject)
        self.Geometry = pt
        self.HoleCenter = bool(hole_center)
        self.Reference = bool(reference)


class _SketchLine:
    def __init__(self, p1: Any, p2: Any, *, construction: bool = False, reference: bool = False) -> None:
        self.Type = int(inv_enums.ObjectTypeEnum.kSketchLineObject)
        self.StartSketchPoint = p1 if isinstance(p1, _SketchPoint) else _SketchPoint(p1)
        self.EndSketchPoint = p2 if isinstance(p2, _SketchPoint) else _SketchPoint(p2)
        self.Construction = bool(construction)
        self.Centerline = False
        self.Reference = bool(reference)


class _SketchCircle:
    def __init__(self, center: _Pt2d, radius_cm: float) -> None:
        self.Type = int(inv_enums.ObjectTypeEnum.kSketchCircleObject)
        self.CenterSketchPoint = _SketchPoint(center)
        self.Radius = float(radius_cm)
        self.Construction = False
        self.Reference = False


class _RecordingPlanarSketch:
    """Rich PlanarSketch mock capturing projected origin/axes, GeometricConstraints, and DimensionConstraints."""

    def __init__(
        self,
        name: str,
        parent_comp_def: Any,
        *,
        fail_on_dim: bool = False,
        fail_on_gc: bool = False,
        with_centered_rect_api: bool = True,
    ) -> None:
        self.Name = name
        self.Parent = parent_comp_def
        self.Type = int(inv_enums.ObjectTypeEnum.kPlanarSketchObject)
        self.ConstraintStatus = int(inv_enums.ConstraintStatusEnum.kFullyConstrainedConstraintStatus)
        self.HealthStatus = int(inv_enums.HealthStatusEnum.kUpToDateHealth)
        self.fail_on_dim = fail_on_dim
        self.fail_on_gc = fail_on_gc

        self._lines: list[_SketchLine] = []
        self._circles: list[_SketchCircle] = []
        self._points: list[_SketchPoint] = []
        self.projected_entities: list[Any] = []
        self.gc_calls: list[tuple[str, tuple[Any, ...]]] = []
        self.dim_calls: list[dict[str, Any]] = []

        self.SketchLines = self._build_lines_api(with_centered_rect_api)
        self.SketchCircles = self._build_circles_api()
        self.SketchPoints = self._build_points_api()
        self.GeometricConstraints = self._build_gc_api()
        self.DimensionConstraints = self._build_dc_api()
        self.Profiles = SimpleNamespace(
            Count=0,
            AddForSolid=lambda: SimpleNamespace(Name=f"Profile_{self.Name}", Sketch=self),
        )

    def Solve(self) -> None:
        return None

    def ExitEdit(self) -> None:
        return None

    def ModelToSketchSpace(self, pt3d: _Pt3d) -> _Pt2d:
        return _Pt2d(pt3d.X, pt3d.Y)

    def AddByProjectingEntity(self, entity: Any) -> Any:
        self.projected_entities.append(entity)
        kind = getattr(entity, "kind", "")
        if kind == "origin_wp":
            sp = _SketchPoint(_Pt2d(0.0, 0.0), reference=True)
            self._points.append(sp)
            return sp
        if kind == "x_axis":
            ln = _SketchLine(_Pt2d(0.0, 0.0), _Pt2d(1.0, 0.0), reference=True)
            self._lines.append(ln)
            return ln
        if kind == "y_axis":
            ln = _SketchLine(_Pt2d(0.0, 0.0), _Pt2d(0.0, 1.0), reference=True)
            self._lines.append(ln)
            return ln
        raise RuntimeError(f"Cannot project {entity!r}")

    def _build_lines_api(self, with_centered: bool) -> Any:
        sk = self

        class _Lines:
            @property
            def Count(self) -> int:
                return len(sk._lines)

            def Item(self, idx: int) -> _SketchLine:
                return sk._lines[idx - 1]

            def AddByTwoPoints(self, p1: Any, p2: Any, *, construction: bool = False) -> _SketchLine:
                ln = _SketchLine(p1, p2, construction=construction)
                sk._lines.append(ln)
                return ln

            def AddAsTwoPointRectangle(self, p1: _Pt2d, p2: _Pt2d) -> _StrictComCollection:
                c1 = _SketchPoint(_Pt2d(p1.X, p1.Y))
                c2 = _SketchPoint(_Pt2d(p2.X, p1.Y))
                c3 = _SketchPoint(_Pt2d(p2.X, p2.Y))
                c4 = _SketchPoint(_Pt2d(p1.X, p2.Y))
                sk._points.extend([c1, c2, c3, c4])
                segs = [
                    self.AddByTwoPoints(c1, c2),
                    self.AddByTwoPoints(c2, c3),
                    self.AddByTwoPoints(c3, c4),
                    self.AddByTwoPoints(c4, c1),
                ]
                return _StrictComCollection(segs)

        api = _Lines()
        if with_centered:
            def _add_centered(center: _Pt2d, corner: _Pt2d) -> _StrictComCollection:
                dx = corner.X - center.X
                dy = corner.Y - center.Y
                c1 = _SketchPoint(_Pt2d(center.X - dx, center.Y - dy))
                c2 = _SketchPoint(_Pt2d(center.X + dx, center.Y - dy))
                c3 = _SketchPoint(_Pt2d(center.X + dx, center.Y + dy))
                c4 = _SketchPoint(_Pt2d(center.X - dx, center.Y + dy))
                center_sp = _SketchPoint(_Pt2d(center.X, center.Y))
                sk._points.extend([c1, c2, c3, c4, center_sp])
                segs = [
                    api.AddByTwoPoints(c1, c2),
                    api.AddByTwoPoints(c2, c3),
                    api.AddByTwoPoints(c3, c4),
                    api.AddByTwoPoints(c4, c1),
                    api.AddByTwoPoints(c1, c3, construction=True),
                    api.AddByTwoPoints(c2, c4, construction=True),
                ]
                return _StrictComCollection(segs)

            api.AddAsTwoPointCenteredRectangle = _add_centered  # type: ignore[attr-defined]
        return api

    def _build_circles_api(self) -> Any:
        sk = self

        class _Circles:
            @property
            def Count(self) -> int:
                return len(sk._circles)

            def Item(self, idx: int) -> _SketchCircle:
                return sk._circles[idx - 1]

            def AddByCenterRadius(self, center: _Pt2d, radius_cm: float) -> _SketchCircle:
                c = _SketchCircle(center, radius_cm)
                sk._circles.append(c)
                sk._points.append(c.CenterSketchPoint)
                return c

        return _Circles()

    def _build_points_api(self) -> Any:
        sk = self

        class _Points:
            @property
            def Count(self) -> int:
                return len(sk._points)

            def Item(self, idx: int) -> _SketchPoint:
                return sk._points[idx - 1]

            def Add(self, pt: _Pt2d, hole_center: bool = True) -> _SketchPoint:
                sp = _SketchPoint(pt, hole_center=hole_center)
                sk._points.append(sp)
                return sp

        return _Points()

    def _build_gc_api(self) -> Any:
        sk = self

        def _rec(name: str) -> Any:
            def _fn(*args: Any) -> Any:
                if sk.fail_on_gc:
                    raise OSError(-2147467259, "E_FAIL: Over-constrained sketch")
                sk.gc_calls.append((name, args))
                return SimpleNamespace(Name=name, Args=args)

            return _fn

        return SimpleNamespace(
            AddCoincident=_rec("AddCoincident"),
            AddHorizontalAlign=_rec("AddHorizontalAlign"),
            AddVerticalAlign=_rec("AddVerticalAlign"),
            AddSymmetry=_rec("AddSymmetry"),
            AddHorizontal=_rec("AddHorizontal"),
            AddVertical=_rec("AddVertical"),
        )

    def _build_dc_api(self) -> Any:
        sk = self

        def _add_two_pt(p1: _SketchPoint, p2: _SketchPoint, orient: int, text_pt: _Pt2d, driven: bool = False) -> Any:
            if sk.fail_on_dim:
                raise OSError(-2147467259, "E_FAIL: Over-constrained dimension")
            assert type(orient) is int, f"Orientation enum must be plain int, got {type(orient)}"
            dx_mm = abs(p2.Geometry.X - p1.Geometry.X) * 10.0
            dy_mm = abs(p2.Geometry.Y - p1.Geometry.Y) * 10.0
            if orient == int(inv_enums.DimensionOrientationEnum.kHorizontalDim):
                val_mm = dx_mm
            elif orient == int(inv_enums.DimensionOrientationEnum.kVerticalDim):
                val_mm = dy_mm
            else:
                val_mm = math.hypot(dx_mm, dy_mm)
            rec = {
                "kind": "two_point",
                "orientation": orient,
                "value_mm": round(val_mm, 4),
                "driven": bool(driven),
                "text_cm": (text_pt.X, text_pt.Y),
                "p1_mm": (round(p1.Geometry.X * 10.0, 4), round(p1.Geometry.Y * 10.0, 4)),
                "p2_mm": (round(p2.Geometry.X * 10.0, 4), round(p2.Geometry.Y * 10.0, 4)),
            }
            sk.dim_calls.append(rec)
            return SimpleNamespace(Driven=bool(driven), Parameter=SimpleNamespace(Value=val_mm / 10.0))

        def _add_dia(circle: _SketchCircle, text_pt: _Pt2d, driven: bool = False) -> Any:
            if sk.fail_on_dim:
                raise OSError(-2147467259, "E_FAIL: Over-constrained diameter")
            dia_mm = round(circle.Radius * 20.0, 4)
            rec = {
                "kind": "diameter",
                "value_mm": dia_mm,
                "driven": bool(driven),
                "text_cm": (text_pt.X, text_pt.Y),
            }
            sk.dim_calls.append(rec)
            return SimpleNamespace(Driven=bool(driven), Parameter=SimpleNamespace(Value=dia_mm / 10.0))

        return SimpleNamespace(AddTwoPointDistance=_add_two_pt, AddDiameter=_add_dia)


def _make_part_app(
    *,
    fail_on_dim: bool = False,
    fail_on_gc: bool = False,
    with_centered_rect_api: bool = True,
    sheet_metal: bool = False,
) -> tuple[Any, Any, dict[str, Any]]:
    log: dict[str, Any] = {
        "sketches": [],
        "hole_placements": [],
        "hole_calls": [],
        "extrude_calls": [],
        "face_calls": [],
    }
    comp_def = SimpleNamespace()
    comp_def.WorkPoints = _StrictComCollection([SimpleNamespace(Name="Center Point", kind="origin_wp")])
    comp_def.WorkAxes = _StrictComCollection(
        [
            SimpleNamespace(Name="X Axis", kind="x_axis"),
            SimpleNamespace(Name="Y Axis", kind="y_axis"),
            SimpleNamespace(Name="Z Axis", kind="z_axis"),
        ]
    )
    comp_def.WorkPlanes = _StrictComCollection(
        [
            SimpleNamespace(Name="YZ Plane"),
            SimpleNamespace(Name="XZ Plane"),
            SimpleNamespace(Name="XY Plane"),
        ]
    )

    class _SketchesCol(_StrictComCollection):
        def Add(self, _plane: Any, _use_edges: bool = False) -> _RecordingPlanarSketch:
            sk = _RecordingPlanarSketch(
                f"Sketch{self.Count + 1}",
                comp_def,
                fail_on_dim=fail_on_dim,
                fail_on_gc=fail_on_gc,
                with_centered_rect_api=with_centered_rect_api,
            )
            self._items.append(sk)
            log["sketches"].append(sk)
            return sk

    comp_def.Sketches = _SketchesCol()

    def _create_sketch_placement(pt_col: _StrictComCollection) -> Any:
        pts = [pt_col.Item(i) for i in range(1, pt_col.Count + 1)]
        log["hole_placements"].append(pts)
        return SimpleNamespace(Points=pts, Count=len(pts))

    def _add_drilled_thru(placement: Any, dia_cm: float, dir_code: int) -> Any:
        feat = SimpleNamespace(
            Name=f"Hole{len(log['hole_calls']) + 1}",
            HealthStatus=int(inv_enums.HealthStatusEnum.kUpToDateHealth),
            Type=int(inv_enums.ObjectTypeEnum.kHoleFeatureObject),
        )
        log["hole_calls"].append(
            {
                "kind": "drilled_through",
                "count": placement.Count,
                "dia_mm": round(dia_cm * 10.0, 4),
                "dir_code": dir_code,
            }
        )
        return feat

    def _add_drilled_dist(placement: Any, dia_cm: float, depth_cm: float, dir_code: int, flat_bottom: bool = True) -> Any:
        feat = SimpleNamespace(
            Name=f"Hole{len(log['hole_calls']) + 1}",
            HealthStatus=int(inv_enums.HealthStatusEnum.kUpToDateHealth),
            Type=int(inv_enums.ObjectTypeEnum.kHoleFeatureObject),
        )
        log["hole_calls"].append(
            {
                "kind": "drilled_blind",
                "count": placement.Count,
                "dia_mm": round(dia_cm * 10.0, 4),
                "depth_mm": round(depth_cm * 10.0, 4),
                "dir_code": dir_code,
                "flat_bottom": flat_bottom,
            }
        )
        return feat

    class _ExtrudeDef:
        def __init__(self, profile: Any, op: int) -> None:
            self.Profile = profile
            self.Operation = op
            self.DistanceCm: float | None = None
            self.ThroughAll = False

        def SetDistanceExtent(self, dist_cm: float, _dir: int) -> None:
            self.DistanceCm = dist_cm

        def SetThroughAllExtent(self, _dir: int) -> None:
            self.ThroughAll = True

    def _add_extrude(defn: _ExtrudeDef) -> Any:
        feat = SimpleNamespace(
            Name=f"Extrusion{len(log['extrude_calls']) + 1}",
            HealthStatus=int(inv_enums.HealthStatusEnum.kUpToDateHealth),
        )
        log["extrude_calls"].append(defn)
        return feat

    def _add_face(defn: Any) -> Any:
        feat = SimpleNamespace(
            Name=f"Face{len(log['face_calls']) + 1}",
            HealthStatus=int(inv_enums.HealthStatusEnum.kUpToDateHealth),
        )
        log["face_calls"].append(defn)
        return feat

    comp_def.Features = SimpleNamespace(
        HoleFeatures=SimpleNamespace(
            CreateSketchPlacementDefinition=_create_sketch_placement,
            AddDrilledByThroughAllExtent=_add_drilled_thru,
            AddDrilledByDistanceExtent=_add_drilled_dist,
        ),
        ExtrudeFeatures=SimpleNamespace(
            CreateExtrudeDefinition=lambda prof, op: _ExtrudeDef(prof, op),
            Add=_add_extrude,
        ),
        FaceFeatures=SimpleNamespace(
            CreateFaceFeatureDefinition=lambda prof: SimpleNamespace(Profile=prof, Direction=0),
            Add=_add_face,
        ),
    )
    comp_def.SurfaceBodies = _StrictComCollection(
        [
            SimpleNamespace(
                IsSolid=True,
                RangeBox=SimpleNamespace(MinPoint=_Pt3d(0.0, 0.0, 0.0), MaxPoint=_Pt3d(12.0, 8.0, 1.5)),
            )
        ]
    )
    if sheet_metal:
        comp_def.Thickness = SimpleNamespace(Value=0.2, Expression="2 mm")
        comp_def.BendRadius = SimpleNamespace(Value=0.2, Expression="2 mm")
        comp_def.ActiveSheetMetalStyle = SimpleNamespace(
            Name="Default_mm",
            Thickness="2 mm",
            BendRadius="2 mm",
            UnfoldMethod=SimpleNamespace(Name="Linear", kFactor="0.44"),
        )
        comp_def.SheetMetalStyles = _StrictComCollection([comp_def.ActiveSheetMetalStyle])

    doc = SimpleNamespace(
        DocumentType=int(inv_enums.DocumentTypeEnum.kPartDocumentObject),
        SubType=inv_enums.SHEET_METAL_SUBTYPE_GUID if sheet_metal else "{4D29B490-49B2-11D0-93C3-7E0706000000}",
        DisplayName="flange_c45.ipt",
        ComponentDefinition=comp_def,
        Update2=lambda _accept=True: True,
        PropertySets=_StrictComCollection([]),
    )
    app = SimpleNamespace(
        ActiveDocument=doc,
        SilentOperation=False,
        TransientGeometry=SimpleNamespace(
            CreatePoint2d=lambda x, y: _Pt2d(x, y),
            CreatePoint=lambda x, y, z: _Pt3d(x, y, z),
        ),
        TransientObjects=SimpleNamespace(CreateObjectCollection=_StrictComCollection),
        TransactionManager=SimpleNamespace(
            StartTransaction=lambda _d, _n: SimpleNamespace(End=lambda: None, Abort=lambda: None)
        ),
    )
    return app, doc, log


# ---------------------------------------------------------------------------
# (a) Driving Sketch Dimensions, Multi-Hole Pitch, & Native HoleFeatures
# ---------------------------------------------------------------------------


class TestDrivingSketchDimensionsAndNativeHoles:
    def test_rectangle_helpers_add_driving_width_height_and_origin_constraints(self) -> None:
        app, doc, log = _make_part_app(with_centered_rect_api=True)

        # 1. Centered rectangle (120 x 80 mm about origin) -> width=120, height=80, Coincident(center, origin)
        with inv_part.sketch(app, doc, plane="XY", name="BaseCentered", audit=False) as sk_ref:
            inv_part.sketch_rectangle(app, sk_ref, 0.0, 0.0, 120.0, 80.0)

        sk_centered = log["sketches"][0]
        dim_values = sorted((d["orientation"], d["value_mm"], d["driven"]) for d in sk_centered.dim_calls)
        assert dim_values == [
            (int(inv_enums.DimensionOrientationEnum.kHorizontalDim), 120.0, False),
            (int(inv_enums.DimensionOrientationEnum.kVerticalDim), 80.0, False),
        ]
        gc_names = [name for name, _args in sk_centered.gc_calls]
        assert "AddCoincident" in gc_names

        # 2. Corner rectangle (0, 0) -> (120, 80) -> width=120, height=80, Coincident(bl, origin)
        with inv_part.sketch(app, doc, plane="XY", name="BaseCorner", audit=False) as sk_ref2:
            inv_part.sketch_corner_rectangle(app, sk_ref2, 0.0, 0.0, 120.0, 80.0)

        sk_corner = log["sketches"][1]
        corner_dims = sorted((d["orientation"], d["value_mm"], d["driven"]) for d in sk_corner.dim_calls)
        assert corner_dims == [
            (int(inv_enums.DimensionOrientationEnum.kHorizontalDim), 120.0, False),
            (int(inv_enums.DimensionOrientationEnum.kVerticalDim), 80.0, False),
        ]
        assert any(name == "AddCoincident" for name, _ in sk_corner.gc_calls)

        # 3. Centered rectangle without AddAsTwoPointCenteredRectangle -> symmetry about X/Y axes
        app_sym, doc_sym, log_sym = _make_part_app(with_centered_rect_api=False)
        with inv_part.sketch(app_sym, doc_sym, plane="XY", name="BaseSym", audit=False) as sk_ref3:
            inv_part.sketch_rectangle(app_sym, sk_ref3, 0.0, 0.0, 120.0, 80.0)
        sk_sym = log_sym["sketches"][0]
        assert sorted(d["value_mm"] for d in sk_sym.dim_calls) == [80.0, 120.0]
        assert [name for name, _ in sk_sym.gc_calls].count("AddSymmetry") == 2

    def test_sheet_metal_create_base_face_adds_driving_rectangle_dimensions(self) -> None:
        app, doc, log = _make_part_app(sheet_metal=True)
        _feat, res = inv_sheet_metal.create_base_face(
            app,
            doc,
            plane="XY",
            shape="rectangle",
            width_mm=120.0,
            height_mm=80.0,
        )
        assert res["ok"] is True
        sk = log["sketches"][0]
        assert sorted(d["value_mm"] for d in sk.dim_calls) == [80.0, 120.0]
        assert all(d["driven"] is False for d in sk.dim_calls)

    def test_circle_and_symmetric_4_hole_pattern_add_driving_diameter_and_90x50_pitch(self) -> None:
        app, doc, log = _make_part_app()

        # 1. Centered circle (D = 40 mm) -> AddDiameter(40) + Coincident(center, origin)
        with inv_part.sketch(app, doc, plane="XY", name="BoreSketch", audit=False) as sk_ref:
            inv_part.sketch_circle(app, sk_ref, 0.0, 0.0, 20.0)

        sk_circle = log["sketches"][0]
        assert len(sk_circle.dim_calls) == 1
        assert sk_circle.dim_calls[0]["kind"] == "diameter"
        assert sk_circle.dim_calls[0]["value_mm"] == pytest.approx(40.0)
        assert sk_circle.dim_calls[0]["driven"] is False
        assert any(name == "AddCoincident" for name, _ in sk_circle.gc_calls)

        # 2. Symmetric 4-hole bolt pattern (±45, ±25) -> 90 x 50 pitch dims + alignment + symmetry
        centers = [(-45.0, -25.0), (45.0, -25.0), (45.0, 25.0), (-45.0, 25.0)]
        _feat, hole_res = inv_hole_features.create_through_hole(
            app, doc, centers, 9.0, direction="positive", name="BoltPattern_4x9"
        )
        assert hole_res["ok"] is True
        assert log["hole_calls"][0]["count"] == 4
        assert log["hole_calls"][0]["dia_mm"] == pytest.approx(9.0)

        hole_sk = log["sketches"][1]
        pitch_dims = sorted((d["orientation"], d["value_mm"], d["driven"]) for d in hole_sk.dim_calls)
        assert pitch_dims == [
            (int(inv_enums.DimensionOrientationEnum.kHorizontalDim), 90.0, False),
            (int(inv_enums.DimensionOrientationEnum.kVerticalDim), 50.0, False),
        ]
        gc_names = [name for name, _ in hole_sk.gc_calls]
        assert gc_names.count("AddHorizontalAlign") == 2
        assert gc_names.count("AddVerticalAlign") == 2
        assert gc_names.count("AddSymmetry") == 2

    def test_over_constraint_errors_never_abort_sketch_or_hole_build(self) -> None:
        app, doc, log = _make_part_app(fail_on_dim=True, fail_on_gc=True)
        with inv_part.sketch(app, doc, plane="XY", name="ResilientSketch", audit=False) as sk_ref:
            inv_part.sketch_rectangle(app, sk_ref, 0.0, 0.0, 120.0, 80.0)
            inv_part.sketch_circle(app, sk_ref, 20.0, 10.0, 5.0)
        _feat, res = inv_hole_features.create_through_hole(
            app, doc, [(-45.0, -25.0), (45.0, 25.0)], 9.0, direction="positive"
        )
        assert res["ok"] is True
        assert len(log["hole_calls"]) == 1

    def test_sketch_and_extrude_prefers_native_hole_feature_for_cylindrical_cuts(self) -> None:
        app, doc, log = _make_part_app()

        # Cylindrical through cut -> routed to native HoleFeatures (not ExtrudeCut)
        _feat, res_thru = inv_part.sketch_and_extrude(
            app,
            doc,
            shape="circle",
            center_x_mm=0.0,
            center_y_mm=0.0,
            radius_mm=20.0,
            operation="cut",
            extent_type="through_all",
            direction="negative",
            feature_name="CenterBore",
        )
        assert res_thru["ok"] is True
        assert res_thru["native_hole_feature"] is True
        assert res_thru["diameter_mm"] == pytest.approx(40.0)
        assert len(log["hole_calls"]) == 1
        assert log["hole_calls"][0]["kind"] == "drilled_through"
        assert log["hole_calls"][0]["dia_mm"] == pytest.approx(40.0)
        assert len(log["extrude_calls"]) == 0

        # Cylindrical blind cut -> native blind HoleFeature
        _feat_b, res_blind = inv_part.sketch_and_extrude(
            app,
            doc,
            shape="circle",
            center_x_mm=30.0,
            center_y_mm=0.0,
            radius_mm=4.5,
            operation="cut",
            extent_type="distance",
            distance_mm=10.0,
            direction="negative",
            feature_name="BlindPilot",
        )
        assert res_blind["native_hole_feature"] is True
        assert log["hole_calls"][1]["kind"] == "drilled_blind"
        assert log["hole_calls"][1]["dia_mm"] == pytest.approx(9.0)
        assert log["hole_calls"][1]["depth_mm"] == pytest.approx(10.0)

        # Tapered circular cut -> stays ExtrudeCut (non-standard hole)
        _feat_t, res_taper = inv_part.sketch_and_extrude(
            app,
            doc,
            shape="circle",
            radius_mm=10.0,
            operation="cut",
            extent_type="distance",
            distance_mm=8.0,
            taper_angle_deg=5.0,
            direction="negative",
        )
        assert res_taper.get("native_hole_feature") is not True
        assert len(log["extrude_calls"]) == 1

    def test_build_from_spec_batches_4_identical_bolt_holes_into_one_native_hole_feature(self) -> None:
        app, doc, log = _make_part_app()
        spec = {
            "part_name": "flange_c45",
            "base": {"type": "rect_plate", "width_mm": 120.0, "height_mm": 80.0, "thickness_mm": 15.0},
            "holes": [
                {"id": "MNT_1", "type": "through", "diameter_mm": 9.0, "position_mm": [15.0, 15.0, 0.0]},
                {"id": "MNT_2", "type": "through", "diameter_mm": 9.0, "position_mm": [105.0, 15.0, 0.0]},
                {"id": "MNT_3", "type": "through", "diameter_mm": 9.0, "position_mm": [105.0, 65.0, 0.0]},
                {"id": "MNT_4", "type": "through", "diameter_mm": 9.0, "position_mm": [15.0, 65.0, 0.0]},
                {"id": "BORE", "type": "through", "diameter_mm": 40.0, "position_mm": [60.0, 40.0, 0.0]},
            ],
            "fillets": [],
            "verify": {},
        }
        res = inv_build_from_spec.build_from_spec(
            app,
            spec,
            doc=doc,
            verify_geometry=False,
            apply_metadata=False,
            apply_material=False,
        )
        assert res["ok"] is True
        assert res["hole_count_created"] == 5
        # 4 identical Ø9 mounting holes batched into ONE native HoleFeature + 1 central Ø40 bore
        assert len(log["hole_calls"]) == 2
        assert log["hole_calls"][0]["count"] == 4
        assert log["hole_calls"][0]["dia_mm"] == pytest.approx(9.0)
        assert log["hole_calls"][1]["count"] == 1
        assert log["hole_calls"][1]["dia_mm"] == pytest.approx(40.0)
        # Base plate sketch got 120 x 80 driving dims; 4-hole sketch got 90 x 50 pitch dims
        base_sk = log["sketches"][0]
        assert sorted(d["value_mm"] for d in base_sk.dim_calls) == [80.0, 120.0]
        bolt_sk = log["sketches"][1]
        bolt_dim_vals = [d["value_mm"] for d in bolt_sk.dim_calls]
        assert 90.0 in bolt_dim_vals and 50.0 in bolt_dim_vals


# ---------------------------------------------------------------------------
# (b) Major 25 DrawingCurves() Resolution for Centermarks, HoleNotes & Balloons
# ---------------------------------------------------------------------------


class TestMajor25DrawingCurvesResolution:
    def _make_live_major25_curves(self) -> list[Any]:
        """Curves using live Inventor 2021 CurveTypeEnum values (5122-5125)."""
        hole_feat_4x = SimpleNamespace(
            Name="BoltPattern",
            Type=int(inv_enums.ObjectTypeEnum.kHoleFeatureObject),
            HoleCenterPoints=_StrictComCollection([object(), object(), object(), object()]),
        )
        hole_model_edge = SimpleNamespace(
            Faces=_StrictComCollection([SimpleNamespace(CreatedByFeature=hole_feat_4x)])
        )
        # Concentric non-hole chamfer curve BEFORE valid hole curve at same center (10, 20) cm
        chamfer_circle = SimpleNamespace(
            curve_id="chamfer_circle",
            CurveType=int(inv_enums.CurveTypeEnum.kCircleCurve),  # 5124
            EdgeType=int(inv_enums.DrawingEdgeTypeEnum.kUnknownEdge),
            CenterPoint=_Pt2d(10.0, 20.0),
            Segments=_StrictComCollection([SimpleNamespace(Visible=True, HiddenLine=False)]),
            is_valid_hole=False,
        )
        # Hidden duplicate hole edge -> must be ignored by HoleThreadNotes
        hidden_hole = SimpleNamespace(
            curve_id="hidden_hole",
            CurveType=int(inv_enums.CurveTypeEnum.kCircleCurve),  # 5124
            EdgeType=int(inv_enums.DrawingEdgeTypeEnum.kUnknownEdge),
            CenterPoint=_Pt2d(10.0, 20.0),
            Segments=_StrictComCollection([SimpleNamespace(Visible=True, HiddenLine=True)]),
            is_valid_hole=True,
        )
        # Valid visible circular hole edge (kCircleCurve = 5124)
        visible_hole_1 = SimpleNamespace(
            curve_id="visible_hole_1",
            CurveType=int(inv_enums.CurveTypeEnum.kCircleCurve),  # 5124
            EdgeType=int(inv_enums.DrawingEdgeTypeEnum.kUnknownEdge),
            CenterPoint=_Pt2d(10.0, 20.0),
            Segments=_StrictComCollection([SimpleNamespace(Visible=True, HiddenLine=False)]),
            ModelGeometry=hole_model_edge,
            is_valid_hole=True,
        )
        # Second hole of SAME 4-hole HoleFeature at (19, 20) cm -> gets Centermark, deduplicated in HoleThreadNote
        visible_hole_2 = SimpleNamespace(
            curve_id="visible_hole_2",
            CurveType=int(inv_enums.CurveTypeEnum.kCircularArcCurve),  # 5125
            EdgeType=int(inv_enums.DrawingEdgeTypeEnum.kUnknownEdge),
            CenterPoint=_Pt2d(19.0, 20.0),
            Segments=_StrictComCollection([SimpleNamespace(Visible=True, HiddenLine=False)]),
            ModelGeometry=hole_model_edge,
            is_valid_hole=True,
        )
        # Parallel line pair (kLineSegmentCurve = 5123) for bisector centerline
        line_left = SimpleNamespace(
            curve_id="line_left",
            CurveType=int(inv_enums.CurveTypeEnum.kLineSegmentCurve),  # 5123
            StartPoint=_Pt2d(8.0, 18.0),
            EndPoint=_Pt2d(8.0, 22.0),
        )
        line_right = SimpleNamespace(
            curve_id="line_right",
            CurveType=int(inv_enums.CurveTypeEnum.kLineSegmentCurve),  # 5123
            StartPoint=_Pt2d(12.0, 18.0),
            EndPoint=_Pt2d(12.0, 22.0),
        )
        return [chamfer_circle, hidden_hole, visible_hole_1, visible_hole_2, line_left, line_right]

    @pytest.mark.parametrize("curves_mode", ["callable_method", "cdispatch_collection", "property_collection"])
    def test_centermarks_and_hole_notes_work_across_all_drawing_curves_modes_on_major25(
        self, curves_mode: str
    ) -> None:
        curves = self._make_live_major25_curves()
        if curves_mode == "callable_method":
            drawing_curves_attr: Any = lambda model_obj=None: _StrictComCollection(curves)
        elif curves_mode == "cdispatch_collection":
            drawing_curves_attr = _CallableCDispatchCollection(curves)
        else:
            drawing_curves_attr = _StrictComCollection(curves)

        view = SimpleNamespace(
            Name="VIEW1",
            ViewStyle=int(inv_enums.DrawingViewStyleEnum.kHiddenLineDrawingViewStyle),
            DrawingCurves=drawing_curves_attr,
        )

        # Verify _iter_view_drawing_curves resolves identically across all 3 modes
        resolved = inv_drawing._iter_view_drawing_curves(view)
        assert len(resolved) == len(curves)

        centermark_calls: list[Any] = []
        bisector_calls: list[tuple[Any, Any]] = []
        hole_note_calls: list[dict[str, Any]] = []

        def _add_centermark(intent: Any) -> Any:
            # Strict 1-argument signature verifying Centermarks.Add(intent) on Major 25
            assert getattr(intent, "_is_intent", False) is True
            centermark_calls.append(intent)
            return SimpleNamespace(Intent=intent)

        def _add_hole_note(pos_cm: _Pt2d, edge_or_intent: Any) -> Any:
            # Reject chamfer/non-hole edge just like live Inventor 2021
            assert getattr(edge_or_intent, "_is_intent", False) is True
            raw_curve = edge_or_intent.Geometry
            if not getattr(raw_curve, "is_valid_hole", False):
                raise OSError(-2147024809, "E_INVALIDARG: Curve is not a hole edge")
            hole_note_calls.append({"pos_cm": (pos_cm.X, pos_cm.Y), "curve_id": raw_curve.curve_id})
            return SimpleNamespace(Text="4x Ø9 THRU")

        sheet = SimpleNamespace(
            Name="BVCT:1",
            DrawingViews=_StrictComCollection([view]),
            CreateGeometryIntent=lambda curve, intent=None: SimpleNamespace(
                _is_intent=True, Geometry=curve, Intent=intent
            ),
            Centermarks=SimpleNamespace(Add=_add_centermark),
            Centerlines=SimpleNamespace(AddBisector=lambda i1, i2: bisector_calls.append((i1, i2))),
            DrawingNotes=SimpleNamespace(HoleThreadNotes=SimpleNamespace(Add=_add_hole_note)),
        )
        app = SimpleNamespace(
            TransientGeometry=SimpleNamespace(CreatePoint2d=lambda x, y: _Pt2d(x, y)),
            TransactionManager=None,
        )

        # Centermarks + Bisector Centerlines (kCircleCurve=5124, kCircularArcCurve=5125, kLineSegmentCurve=5123)
        cm_res = inv_drawing.add_centermarks_and_centerlines(app, sheet)
        assert cm_res["ok"] is True
        assert cm_res["centermarks_added"] == 2  # 2 unique hole centers (10,20) & (19,20)
        assert cm_res["centerlines_added"] == 1  # parallel kLineSegmentCurve pair
        assert len(centermark_calls) == 2

        # HoleThreadNotes: chamfer_circle fails without poisoning (10,20), hidden_hole skipped,
        # visible_hole_1 succeeds via CreateGeometryIntent, visible_hole_2 deduplicated as same 4x feature
        hn_res = inv_drawing.add_hole_and_thread_notes(app, sheet, offset_mm=(12.0, 12.0))
        assert hn_res["ok"] is True
        assert hn_res["notes_added_count"] == 1
        assert hole_note_calls == [{"pos_cm": (11.2, 21.2), "curve_id": "visible_hole_1"}]
        assert hn_res["notes"][0]["text"] == "4x Ø9 THRU"

    @pytest.mark.parametrize("curves_mode", ["callable_method", "cdispatch_collection", "property_collection"])
    def test_drawing_package_auto_balloons_handles_callable_cdispatch_and_property_curves(
        self, curves_mode: str
    ) -> None:
        occ_a = SimpleNamespace(Name="Flange:1")
        occ_b = SimpleNamespace(Name="Bolt:1")
        c1 = SimpleNamespace(
            ModelGeometry=SimpleNamespace(ContainingOccurrence=occ_a),
            Segments=_StrictComCollection([SimpleNamespace(Visible=True, HiddenLine=False)]),
            MidPoint=_Pt2d(6.0, 15.0),
        )
        c2 = SimpleNamespace(
            ModelGeometry=SimpleNamespace(ContainingOccurrence=occ_b),
            Segments=_StrictComCollection([SimpleNamespace(Visible=True, HiddenLine=False)]),
            MidPoint=_Pt2d(8.0, 12.0),
        )
        curves = [c1, c2]
        if curves_mode == "callable_method":
            dc_attr: Any = lambda model_obj=None: _StrictComCollection(curves)
        elif curves_mode == "cdispatch_collection":
            dc_attr = _CallableCDispatchCollection(curves)
        else:
            dc_attr = _StrictComCollection(curves)

        view = SimpleNamespace(
            Name="Front",
            Left=4.0,
            Top=18.0,
            Width=8.0,
            Height=10.0,
            DrawingCurves=dc_attr,
        )
        assert len(inv_drawing_package._iter_view_drawing_curves(view)) == 2

        balloons_added: list[Any] = []

        def _add_balloon(pts_col: _StrictComCollection) -> Any:
            first = pts_col.Item(1)
            assert getattr(first, "_is_intent", False) is True
            balloons_added.append(first.Geometry)
            return SimpleNamespace(
                SetBalloonType=lambda _bt: None,
                BalloonValueSets=_StrictComCollection([SimpleNamespace(ItemNumber=str(len(balloons_added)))]),
            )

        sheet = SimpleNamespace(
            Name="BL:1",
            DrawingViews=_StrictComCollection([view]),
            CreateGeometryIntent=lambda curve, pt=None: SimpleNamespace(_is_intent=True, Geometry=curve, Point=pt),
            Balloons=SimpleNamespace(Add=_add_balloon),
        )
        dwg_doc = SimpleNamespace(
            DocumentType=int(inv_enums.DocumentTypeEnum.kDrawingDocumentObject),
            ActiveSheet=sheet,
            Sheets=_StrictComCollection([sheet]),
        )
        app = SimpleNamespace(
            ActiveDocument=dwg_doc,
            TransientObjects=SimpleNamespace(CreateObjectCollection=_StrictComCollection),
            TransientGeometry=SimpleNamespace(CreatePoint2d=lambda x, y: _Pt2d(x, y)),
            TransactionManager=None,
        )
        res = inv_drawing_package.add_auto_balloons(app, dwg_doc, "Front")
        assert res["ok"] is True
        assert res["balloon_count"] == 2
        assert res["warnings"] == []

        # Also verify inv_gdt_annotation curve resolver works with callable DrawingCurves()
        intent = inv_gdt_annotation._resolve_nearest_curve_intent(sheet, view, 6.1, 15.1)
        assert intent is not None and intent.Geometry is c1


# ---------------------------------------------------------------------------
# (c) Majority Surface Roughness Top-Right KV Border Clearance (A3 / A4)
# ---------------------------------------------------------------------------


class TestMajorityRoughnessBorderClearance:
    def _make_roughness_env(
        self,
        *,
        sheet_width_mm: float,
        sheet_height_mm: float,
        border_box_mm: tuple[float, float, float, float] | None = None,
    ) -> tuple[Any, Any, list[list[tuple[float, float]]]]:
        recorded_pts_cm: list[list[tuple[float, float]]] = []

        def _add_surf(leader_col: _StrictComCollection, *args: Any) -> Any:
            pts = [(leader_col.Item(i).X, leader_col.Item(i).Y) for i in range(1, leader_col.Count + 1)]
            recorded_pts_cm.append(pts)
            return SimpleNamespace(MaximumRoughness=args[4] if len(args) > 4 else "")

        border = None
        if border_box_mm is not None:
            x0, y0, x1, y1 = border_box_mm
            border = SimpleNamespace(
                Name="KV",
                RangeBox=SimpleNamespace(
                    MinPoint=_Pt2d(x0 / 10.0, y0 / 10.0),
                    MaxPoint=_Pt2d(x1 / 10.0, y1 / 10.0),
                ),
            )

        sheet = SimpleNamespace(
            Name="BVCT:1",
            Width=sheet_width_mm / 10.0,
            Height=sheet_height_mm / 10.0,
            Border=border,
            DrawingViews=_StrictComCollection([]),
            SurfaceTextureSymbols=SimpleNamespace(Add=_add_surf),
        )
        dwg_doc = SimpleNamespace(
            DocumentType=int(inv_enums.DocumentTypeEnum.kDrawingDocumentObject),
            ActiveSheet=sheet,
            Sheets=_StrictComCollection([sheet]),
            StylesManager=SimpleNamespace(SurfaceTextureStyles=_StrictComCollection([])),
        )
        app = SimpleNamespace(
            ActiveDocument=dwg_doc,
            TransientObjects=SimpleNamespace(CreateObjectCollection=_StrictComCollection),
            TransientGeometry=SimpleNamespace(CreatePoint2d=lambda x, y: _Pt2d(x, y)),
            TransactionManager=None,
        )
        return app, dwg_doc, recorded_pts_cm

    def test_majority_roughness_defaults_inside_kv_border_on_a3_landscape(self) -> None:
        # A3 landscape: 420 x 297 mm -> KV border (20, 5) to (415, 292) mm
        app, dwg_doc, recorded = self._make_roughness_env(
            sheet_width_mm=420.0,
            sheet_height_mm=297.0,
            border_box_mm=(20.0, 5.0, 415.0, 292.0),
        )
        res = inv_gdt_annotation.add_surface_texture_symbol(
            app,
            dwg_doc,
            ra_um=3.2,
            majority=True,
        )
        assert res["ok"] is True
        assert res["majority"] is True
        assert res["default_majority_anchor"] is True
        assert res["leader_points_mm"] == [[370.0, 276.0]]
        assert res["leader_points_cm"] == [[37.0, 27.6]]
        assert recorded[0] == [(37.0, 27.6)]
        # Verify at least 40 mm inward from right KV border (actual 45 mm) and 16 mm below top
        assert 415.0 - res["leader_points_mm"][0][0] >= 40.0
        assert 292.0 - res["leader_points_mm"][0][1] >= 16.0

    def test_majority_roughness_defaults_inside_kv_border_on_a4_portrait_and_landscape(self) -> None:
        # A4 portrait (210 x 297 mm, no Border.RangeBox -> STV C01 margins 20/5 -> KV right=205, top=292)
        app_p, doc_p, _ = self._make_roughness_env(sheet_width_mm=210.0, sheet_height_mm=297.0)
        res_p = inv_gdt_annotation.add_surface_texture_symbol(app_p, doc_p, ra_um=6.3, majority=True)
        assert res_p["ok"] is True
        assert res_p["leader_points_mm"] == [[160.0, 276.0]]
        assert 205.0 - res_p["leader_points_mm"][0][0] >= 40.0
        assert res_p["leader_points_mm"][0][0] > 20.0  # stays inside left binding margin

        # A4 landscape (297 x 210 mm -> KV right=292, top=205)
        app_l, doc_l, _ = self._make_roughness_env(sheet_width_mm=297.0, sheet_height_mm=210.0)
        res_l = inv_gdt_annotation.add_surface_texture_symbol(app_l, doc_l, ra_um=3.2, majority=True)
        assert res_l["ok"] is True
        assert res_l["leader_points_mm"] == [[247.0, 189.0]]
        assert 292.0 - res_l["leader_points_mm"][0][0] >= 40.0
        assert 205.0 - res_l["leader_points_mm"][0][1] >= 16.0

    def test_majority_roughness_honors_explicit_position_and_non_majority_still_requires_coords(self) -> None:
        app, dwg_doc, _ = self._make_roughness_env(sheet_width_mm=420.0, sheet_height_mm=297.0)

        # Explicit leader_points_mm overrides default anchor
        res_explicit = inv_gdt_annotation.add_surface_texture_symbol(
            app,
            dwg_doc,
            ra_um=1.6,
            majority=True,
            leader_points_mm=[[355.0, 270.0]],
        )
        assert res_explicit["default_majority_anchor"] is False
        assert res_explicit["leader_points_mm"] == [[355.0, 270.0]]

        # Non-majority symbol without coordinates must still raise ValueError
        with pytest.raises(ValueError, match="Specify at least one coordinate"):
            inv_gdt_annotation.add_surface_texture_symbol(app, dwg_doc, ra_um=1.6, majority=False)
