"""Unit tests for scripts/inv_drawing_helpers.py (promoted 3D/2D self-learning helpers)."""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import pytest

import inv_drawing_helpers as dh
import inv_enums


class _MockCollection:
    def __init__(self, items):
        self._items = list(items)

    @property
    def Count(self):
        return len(self._items)

    def Item(self, idx: int):
        assert 1 <= idx <= len(self._items), f"1-based COM index expected, got {idx}"
        return self._items[idx - 1]


class _Pt2:
    def __init__(self, x: float, y: float):
        self.X = x
        self.Y = y


class _Pt3:
    def __init__(self, x: float, y: float, z: float):
        self.X = x
        self.Y = y
        self.Z = z


class _MockTG:
    def CreatePoint2d(self, x: float, y: float):
        return _Pt2(x, y)

    def CreatePoint(self, x: float, y: float, z: float):
        return _Pt3(x, y, z)


def test_arc_endpoint_near_handles_ccw_swapped_endpoints() -> None:
    sp = SimpleNamespace(Geometry=_Pt2(5.9, -3.5))
    ep = SimpleNamespace(Geometry=_Pt2(19.8, -3.5))
    arc = SimpleNamespace(StartSketchPoint=sp, EndSketchPoint=ep)
    assert dh.arc_endpoint_near(arc, _Pt2(5.9, -3.5)) is sp
    assert dh.arc_endpoint_near(arc, _Pt2(19.8, -3.5)) is ep


def test_model_point_to_sketch_converts_mm_to_cm() -> None:
    captured = {}

    class _MockSketch:
        def ModelToSketchSpace(self, p3):
            captured["cm"] = (p3.X, p3.Y, p3.Z)
            return _Pt2(p3.X, -p3.Z)

    res = dh.model_point_to_sketch(_MockSketch(), _MockTG(), 250.0, -72.3, -25.0)
    assert captured["cm"] == pytest.approx((25.0, -7.23, -2.5))
    assert (res.X, res.Y) == pytest.approx((25.0, 2.5))


def test_ensure_part_mass_cached_sets_flag_updates_and_saves() -> None:
    calls = []
    mp = SimpleNamespace(CacheResultsOnCompute=False, Mass=1.828)

    class _Doc:
        ComponentDefinition = SimpleNamespace(MassProperties=mp)

        def Update2(self, force):
            calls.append(("update", force))

        def Save(self):
            calls.append(("save",))

    mass = dh.ensure_part_mass_cached(_Doc(), save=True)
    assert abs(mass - 1.828) < 1e-9
    assert mp.CacheResultsOnCompute is True
    assert calls == [("update", True), ("save",)]


def test_collect_and_find_drawing_curves_and_intents() -> None:
    line_h = SimpleNamespace(
        CurveType=int(inv_enums.CurveTypeEnum.kLineSegmentCurve),
        StartPoint=_Pt2(0.0, 10.0),  # 0..250 mm, y=100 mm
        EndPoint=_Pt2(25.0, 10.0),
    )
    line_v = SimpleNamespace(
        CurveType=int(inv_enums.CurveTypeEnum.kLineSegmentCurve),
        StartPoint=_Pt2(0.0, 10.0),
        EndPoint=_Pt2(0.0, 8.8),  # 12 mm vertical
    )
    circle = SimpleNamespace(
        CurveType=int(inv_enums.CurveTypeEnum.kCircleCurve),
        CenterPoint=_Pt2(18.5, 2.77),  # (185, 27.7) mm
        Segments=_MockCollection([SimpleNamespace(Geometry=SimpleNamespace(Radius=2.6))]),  # R=26 mm
    )
    view = SimpleNamespace(DrawingCurves=_MockCollection([line_h, line_v, circle]))

    curves = dh.collect_drawing_curves(view)
    assert len(curves) == 3

    found_h = dh.find_drawing_line(curves, (120.0, 100.5), orient="H")
    assert found_h is not None and found_h["curve"] is line_h

    found_v = dh.find_drawing_line(curves, (0.2, 94.0), orient="V")
    assert found_v is not None and found_v["curve"] is line_v

    found_c = dh.find_drawing_circle_or_arc(curves, (185.0, 27.7), 26.0, circle_only=True)
    assert found_c is not None and found_c["curve"] is circle

    intents = []

    class _Sheet:
        def CreateGeometryIntent(self, curve, intent_enum):
            intents.append((curve, intent_enum))
            return (curve, intent_enum)

    sheet = _Sheet()
    dh.endpoint_intent_near(sheet, found_h, (248.0, 100.0))
    dh.center_intent(sheet, found_c)
    assert intents[0] == (line_h, int(inv_enums.PointIntentEnum.kEndPointIntent))
    assert intents[1] == (circle, int(inv_enums.PointIntentEnum.kCenterPointIntent))
    assert int(inv_enums.PointIntentEnum.kCenterPointIntent) == 57860


def test_position_unaligned_section_view_and_formatting() -> None:
    label = SimpleNamespace(FormattedText="", Position=_Pt2(0.0, 0.0))
    sv = SimpleNamespace(Aligned=True, Position=_Pt2(0.0, 0.0), Label=label)
    dh.position_unaligned_section_view(sv, _MockTG(), (465.0, 310.0), label_letter="A", label_offset_y_mm=44.0)
    assert sv.Aligned is False
    assert abs(sv.Position.X - 46.5) < 1e-9
    assert abs(sv.Position.Y - 31.0) < 1e-9
    assert label.FormattedText == "A-A"
    assert abs(label.Position.Y - 35.4) < 1e-9

    assert (
        dh.format_aigdt_countersink_text("2xØ8H7 (+0,015/0)", "Ø10x90°")
        == "2xØ8H7 (+0,015/0)<Br/><StyleOverride Font='AIGDT'>w</StyleOverride> Ø10x90°"
    )
    assert dh.format_revolved_bore_dim_text("H7 (+0,025/0)") == "<DimensionValue/>H7 (+0,025/0)"


def test_configure_tcvn_comma_decimal_marker() -> None:
    lin_style = SimpleNamespace(DecimalMarkerType=0)
    dwg_doc = SimpleNamespace(
        StylesManager=SimpleNamespace(
            ActiveStandardStyle=SimpleNamespace(
                ActiveObjectDefaults=SimpleNamespace(LinearDimensionStyle=lin_style)
            )
        )
    )
    assert dh.configure_tcvn_comma_decimal_marker(dwg_doc) is True
    assert lin_style.DecimalMarkerType == int(inv_enums.DecimalMarkerTypeEnum.kCommaDecimalMarker) == 41474
