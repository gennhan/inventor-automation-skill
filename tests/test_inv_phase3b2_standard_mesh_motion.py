"""Mocked unit tests for Phase 3B-2 (Final Parity Milestone):
Standard Mechanical Parts (Gear / Spring / Sprocket), Mesh Reference Import,
Kinematic Motion Study, and Final 118-Tool MCP Policy Completeness.
"""

from __future__ import annotations

import csv
import json
import math
import struct
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "scripts"
MCP_DIR = REPO_ROOT / "mcp-server"
for _path in (SCRIPTS_DIR, MCP_DIR):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

import inv_enums  # noqa: E402
import inv_import_mesh_reference as mesh_mod  # noqa: E402
import inv_motion as motion_mod  # noqa: E402
import inv_standard_parts as std_mod  # noqa: E402
import policy  # noqa: E402
import server  # noqa: E402


# ---------------------------------------------------------------------------
# Reusable 1-Based Mock Inventor COM Primitives
# ---------------------------------------------------------------------------


class MockCollection:
    """Strictly 1-based Autodesk Inventor COM collection mock."""

    def __init__(self, items: list[Any] | None = None) -> None:
        self._items: list[Any] = list(items or [])

    @property
    def Count(self) -> int:
        return len(self._items)

    def Item(self, index: int) -> Any:
        if isinstance(index, str):
            for item in self._items:
                if str(getattr(item, "Name", "")).lower() == index.lower():
                    return item
            raise KeyError(index)
        if index < 1 or index > len(self._items):
            raise IndexError(f"1-based COM index out of range: {index}")
        return self._items[index - 1]

    def Add(self, item: Any) -> Any:
        self._items.append(item)
        return item


class MockNameValueMap:
    def __init__(self) -> None:
        self.data: dict[str, Any] = {}

    @property
    def Count(self) -> int:
        return len(self.data)

    def Name(self, idx: int) -> str:
        return list(self.data.keys())[idx - 1]

    def Add(self, key: str, value: Any) -> None:
        self.data[str(key)] = value

    def set_Value(self, key: str, value: Any) -> None:
        self.data[str(key)] = value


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


class MockPoint2d:
    def __init__(self, x: float, y: float) -> None:
        self.X = float(x)
        self.Y = float(y)


class MockPoint3d:
    def __init__(self, x: float, y: float, z: float) -> None:
        self.X = float(x)
        self.Y = float(y)
        self.Z = float(z)


class MockBox:
    def __init__(self, mn: tuple[float, float, float], mx: tuple[float, float, float]) -> None:
        self.MinPoint = MockPoint3d(*mn)
        self.MaxPoint = MockPoint3d(*mx)


class MockTransientGeometry:
    def CreatePoint2d(self, x: float, y: float) -> MockPoint2d:
        return MockPoint2d(x, y)

    def CreatePoint(self, x: float, y: float, z: float) -> MockPoint3d:
        return MockPoint3d(x, y, z)

    def CreateUnitVector(self, x: float, y: float, z: float) -> SimpleNamespace:
        return SimpleNamespace(X=float(x), Y=float(y), Z=float(z))


class MockTransientObjects:
    def CreateObjectCollection(self) -> MockCollection:
        return MockCollection()

    def CreateTranslationContext(self) -> SimpleNamespace:
        return SimpleNamespace(Type=0)

    def CreateNameValueMap(self) -> MockNameValueMap:
        return MockNameValueMap()

    def CreateDataMedium(self) -> SimpleNamespace:
        return SimpleNamespace(FileName="")


class MockSketch:
    def __init__(self, plane: Any, name: str) -> None:
        self.Plane = plane
        self.Name = name
        self.circles_added: list[tuple[MockPoint2d, float]] = []
        self.lines_added: list[tuple[Any, Any]] = []
        self.rects_added: list[tuple[MockPoint2d, MockPoint2d]] = []
        self.splines_added: list[list[MockPoint2d]] = []
        self.arcs_added: list[tuple[Any, Any, Any]] = []
        self.SketchCircles = SimpleNamespace(AddByCenterRadius=self._add_circle)
        self.SketchLines = SimpleNamespace(
            AddByTwoPoints=self._add_line,
            AddAsTwoPointRectangle=self._add_rect,
        )
        self.SketchSplines = SimpleNamespace(Add=self._add_spline)
        self.SketchArcs = SimpleNamespace(AddByThreePoints=self._add_arc)
        self.Profiles = SimpleNamespace(AddForSolid=lambda: SimpleNamespace(sketch_name=self.Name))

    def _add_circle(self, center: MockPoint2d, radius_cm: float) -> SimpleNamespace:
        self.circles_added.append((center, radius_cm))
        return SimpleNamespace(Center=center, Radius=radius_cm)

    def _add_line(self, p1: Any, p2: Any) -> SimpleNamespace:
        self.lines_added.append((p1, p2))
        return SimpleNamespace(StartSketchPoint=p1, EndSketchPoint=p2, Centerline=False, Construction=False)

    def _add_rect(self, p1: MockPoint2d, p2: MockPoint2d) -> SimpleNamespace:
        self.rects_added.append((p1, p2))
        return SimpleNamespace(p1=p1, p2=p2)

    def _add_spline(self, fit_pts: MockCollection, fit_method: int) -> SimpleNamespace:
        pts = [fit_pts.Item(i) for i in range(1, fit_pts.Count + 1)]
        self.splines_added.append(pts)
        return SimpleNamespace(
            StartSketchPoint=pts[0],
            EndSketchPoint=pts[-1],
            FitMethod=fit_method,
        )

    def _add_arc(self, p1: Any, p2: Any, p3: Any) -> SimpleNamespace:
        self.arcs_added.append((p1, p2, p3))
        return SimpleNamespace(StartSketchPoint=p1, EndSketchPoint=p3)


class MockPartFeature:
    def __init__(self, name: str, obj_type: int, extra: dict[str, Any] | None = None) -> None:
        self.Name = name
        self.Type = obj_type
        self.HealthStatus = int(inv_enums.HealthStatusEnum.kUpToDateHealth)
        self.Suppressed = False
        for k, v in (extra or {}).items():
            setattr(self, k, v)


def _make_mock_part_app(
    *,
    volume_cm3: float = 10.0,
    bbox_cm: tuple[tuple[float, float, float], tuple[float, float, float]] = ((-2.5, -2.5, 0.0), (2.5, 2.5, 1.5)),
) -> tuple[Any, Any, dict[str, Any]]:
    """Build a self-contained mocked Inventor Application + PartDocument recording COM calls."""
    recorded: dict[str, Any] = {
        "sketches": [],
        "extrudes": [],
        "patterns": [],
        "coils": [],
        "work_points": [],
        "work_planes": [],
        "work_axes": [],
        "updates": 0,
        "saved_paths": [],
    }

    origin_planes = [
        SimpleNamespace(Name="YZ Plane"),
        SimpleNamespace(Name="XZ Plane"),
        SimpleNamespace(Name="XY Plane"),
    ]
    origin_axes = [
        SimpleNamespace(Name="X Axis"),
        SimpleNamespace(Name="Y Axis"),
        SimpleNamespace(Name="Z Axis"),
    ]
    work_planes = MockCollection(origin_planes)
    work_axes = MockCollection(origin_axes)
    work_points = MockCollection([])

    def _add_wp_offset(base_plane: Any, offset_cm: float, construction: bool = False) -> SimpleNamespace:
        wp = SimpleNamespace(Name="OffsetPlane", Base=base_plane, Offset_cm=offset_cm, Construction=construction)
        work_planes.Add(wp)
        recorded["work_planes"].append(wp)
        return wp

    def _add_wpt_fixed(pt: MockPoint3d, construction: bool = False) -> SimpleNamespace:
        wpt = SimpleNamespace(Name="WorkPoint", Point=pt, Construction=construction)
        work_points.Add(wpt)
        recorded["work_points"].append(wpt)
        return wpt

    def _add_wax_fixed(pt: MockPoint3d, uvec: Any, construction: bool = False) -> SimpleNamespace:
        wax = SimpleNamespace(Name="WorkAxis", Point=pt, Direction=uvec, Construction=construction)
        work_axes.Add(wax)
        recorded["work_axes"].append(wax)
        return wax

    work_planes.AddByPlaneAndOffset = _add_wp_offset
    work_points.AddFixed = _add_wpt_fixed
    work_axes.AddFixed = _add_wax_fixed

    sketches = MockCollection()

    def _add_sketch(plane: Any) -> MockSketch:
        sk = MockSketch(plane, f"Sketch{sketches.Count + 1}")
        sketches._items.append(sk)
        recorded["sketches"].append(sk)
        return sk

    sketches.Add = _add_sketch

    all_features = MockCollection()

    class _ExtrudeDef:
        def __init__(self, profile: Any, operation: int) -> None:
            self.profile = profile
            self.operation = operation
            self.extent_kind = None
            self.distance_cm = None
            self.direction = None

        def SetDistanceExtent(self, dist_cm: float, direction: int) -> None:
            self.extent_kind = "distance"
            self.distance_cm = float(dist_cm)
            self.direction = int(direction)

        def SetThroughAllExtent(self, direction: int) -> None:
            self.extent_kind = "through_all"
            self.direction = int(direction)

    def _add_extrude(ext_def: _ExtrudeDef) -> MockPartFeature:
        feat = MockPartFeature(
            f"Extrusion{len(recorded['extrudes']) + 1}",
            int(inv_enums.ObjectTypeEnum.kExtrudeFeatureObject),
            {"definition": ext_def},
        )
        recorded["extrudes"].append(ext_def)
        all_features.Add(feat)
        return feat

    extrude_feats = SimpleNamespace(
        CreateExtrudeDefinition=lambda profile, op: _ExtrudeDef(profile, op),
        Add=_add_extrude,
    )

    def _create_circ_def(parents: Any, axis: Any, nat_dir: bool, count: int, angle_rad: float, fit: bool) -> SimpleNamespace:
        return SimpleNamespace(
            ParentFeatures=parents,
            AxisEntity=axis,
            NaturalAxisDirection=nat_dir,
            Count=count,
            Angle_rad=angle_rad,
            FitWithinAngle=fit,
            ComputeType=None,
            PositioningMethod=None,
        )

    def _add_circ_pat(pdef: Any) -> MockPartFeature:
        feat = MockPartFeature(
            f"CircularPattern{len(recorded['patterns']) + 1}",
            int(inv_enums.ObjectTypeEnum.kCircularPatternFeatureObject),
            {"definition": pdef},
        )
        recorded["patterns"].append(pdef)
        all_features.Add(feat)
        return feat

    circ_feats = SimpleNamespace(
        CreateDefinition=_create_circ_def,
        AddByDefinition=_add_circ_pat,
    )

    def _make_coil(mode: str, profile: Any, axis: Any, arg1: float, arg2: float, op: int, rev: bool, cw: bool, taper: float, fstart: bool, st_tr: float, st_fl: float, fend: bool, en_tr: float, en_fl: float) -> MockPartFeature:
        call = {
            "mode": mode,
            "profile": profile,
            "axis": axis,
            "arg1": arg1,
            "arg2": arg2,
            "operation": op,
            "axis_reversed": rev,
            "clockwise": cw,
            "taper_rad": taper,
            "flat_start": fstart,
            "start_transition_rad": st_tr,
            "start_flat_rad": st_fl,
            "flat_end": fend,
            "end_transition_rad": en_tr,
            "end_flat_rad": en_fl,
        }
        recorded["coils"].append(call)
        extent = SimpleNamespace()
        if mode == "revolution_and_height":
            extent.Revolution = SimpleNamespace(Value=float(arg1))
            extent.Height = SimpleNamespace(Value=float(arg2))
        elif mode == "pitch_and_height":
            extent.Pitch = SimpleNamespace(Value=float(arg1))
            extent.Height = SimpleNamespace(Value=float(arg2))
        else:
            extent.Pitch = SimpleNamespace(Value=float(arg1))
            extent.Revolution = SimpleNamespace(Value=float(arg2))
        feat = MockPartFeature(
            f"Coil{len(recorded['coils'])}",
            int(inv_enums.ObjectTypeEnum.kCoilFeatureObject),
            {
                "ClockwiseRotation": cw,
                "FlatStartType": fstart,
                "FlatEndType": fend,
                "Extent": extent,
            },
        )
        all_features.Add(feat)
        return feat

    coil_feats = SimpleNamespace(
        AddByRevolutionAndHeight=lambda *a: _make_coil("revolution_and_height", *a),
        AddByPitchAndHeight=lambda *a: _make_coil("pitch_and_height", *a),
        AddByPitchAndRevolution=lambda *a: _make_coil("pitch_and_revolution", *a),
    )

    body = SimpleNamespace(
        Name="Solid1",
        IsSolid=True,
        RangeBox=MockBox(*bbox_cm),
    )
    bodies = MockCollection([body])

    mass_props = SimpleNamespace(
        Accuracy=int(inv_enums.MassPropertiesAccuracyEnum.k_High),
        Mass=0.125,
        Volume=volume_cm3,
        Area=25.0,
        CenterOfMass=MockPoint3d(0.0, 0.0, 0.75),
    )

    all_features.ExtrudeFeatures = extrude_feats
    all_features.CircularPatternFeatures = circ_feats
    all_features.CoilFeatures = coil_feats

    comp_def = SimpleNamespace(
        WorkPlanes=work_planes,
        WorkAxes=work_axes,
        WorkPoints=work_points,
        Sketches=sketches,
        Features=all_features,
        SurfaceBodies=bodies,
        MassProperties=mass_props,
        RangeBox=MockBox(*bbox_cm),
        MeshFeatureSets=MockCollection(),
        ReferenceComponents=SimpleNamespace(ImportedComponents=MockCollection()),
    )

    units_of_measure = SimpleNamespace(
        LengthUnits=int(inv_enums.UnitsTypeEnum.kMillimeterLengthUnits),
        AngleUnits=int(inv_enums.UnitsTypeEnum.kDegreeAngleUnits),
        MassUnits=int(inv_enums.UnitsTypeEnum.kGramMassUnits),
    )

    def _update2(_accept: bool = True) -> bool:
        recorded["updates"] += 1
        return True

    def _save_as(path_str: str, _copy: bool = False) -> None:
        p = Path(path_str)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"MOCK_IPT_BINARY_CONTENT")
        recorded["saved_paths"].append(str(p))

    doc = SimpleNamespace(
        DocumentType=int(inv_enums.DocumentTypeEnum.kPartDocumentObject),
        DisplayName="StandardPart.ipt",
        FullFileName="",
        ComponentDefinition=comp_def,
        UnitsOfMeasure=units_of_measure,
        Update2=_update2,
        SaveAs=_save_as,
    )

    camera = SimpleNamespace(Fit=lambda: None, ApplyWithoutTransition=lambda: None)
    app = SimpleNamespace(
        SoftwareVersion=SimpleNamespace(Major=25, Minor=0),
        SilentOperation=False,
        TransactionManager=MockTransactionManager(),
        TransientGeometry=MockTransientGeometry(),
        TransientObjects=MockTransientObjects(),
        ActiveDocument=doc,
        ActiveView=SimpleNamespace(Camera=camera, Fit=lambda: None),
        ApplicationAddIns=MockCollection(),
    )
    return app, doc, recorded


# ---------------------------------------------------------------------------
# 1. TypeLib-Verified Enums & Manifest CLSIDs Tests
# ---------------------------------------------------------------------------


def test_phase3b2_typelib_enums_and_clsid_constants() -> None:
    assert int(inv_enums.HelixEndTypeEnum.kNaturalEndType) == 115969
    assert int(inv_enums.HelixEndTypeEnum.kFlatEndType) == 115970
    assert int(inv_enums.ImportUnitsTypeEnum.kMillimeterUnitsType) == 110085
    assert int(inv_enums.ImportUnitsTypeEnum.kMeterUnitsType) == 110086
    assert int(inv_enums.ImportedModelGeometryTypeEnum.kMeshesModelGeometryType) == 4
    assert int(inv_enums.DriveTypeEnum.kDriveAngleType) == 100865
    assert int(inv_enums.DriveTypeEnum.kDriveOffsetType) == 100867
    assert int(inv_enums.IncrementTypeEnum.kAmountOfValueIncrement) == 102913
    assert int(inv_enums.ObjectTypeEnum.kCoilFeatureObject) == 83910144
    assert int(inv_enums.ObjectTypeEnum.kMeshFeatureSetObject) == 84052736
    assert int(inv_enums.ObjectTypeEnum.kDriveSettingsObject) == 100706816
    assert int(inv_enums.ObjectTypeEnum.kConstraintLimitsObject) == 100699904
    assert int(inv_enums.ObjectTypeEnum.kDynamicSimulationObject) == 100700416

    assert inv_enums.STL_IMPORT_TRANSLATOR_CLSID == "{81CA7D27-2DBE-4058-8188-9136F85FC859}"
    assert inv_enums.OBJ_IMPORT_TRANSLATOR_CLSID == "{C420F7E4-98FD-4A57-BC1E-04D1D683EFDF}"
    assert inv_enums.DYNAMIC_SIMULATION_ADDIN_CLSID == "{24307C2D-2E7F-486F-94A0-0B45E11CB3F6}"
    assert inv_enums.INVENTOR_STUDIO_ADDIN_CLSID == "{F3D38928-74D1-4814-8C24-A74CE8F3B2E3}"
    assert inv_enums.import_units_type_name(inv_enums.ImportUnitsTypeEnum.kMillimeterUnitsType) == "mm"
    assert inv_enums.drive_type_name(inv_enums.DriveTypeEnum.kDriveAngleType) == "angle"


# ---------------------------------------------------------------------------
# 2. Standard Mechanical Parts (Gear / Spring / Sprocket) Tests
# ---------------------------------------------------------------------------


def test_spur_gear_formulas_stv_lookups_and_center_distance() -> None:
    spec = std_mod.SpurGearSpec(
        module_mm=2.5,
        teeth=20,
        face_width_mm=20.0,
        pressure_angle_deg=20.0,
        bore_diameter_mm=20.0,
        keyway=True,
    )
    geom = std_mod.calculate_external_spur_gear(spec)
    assert math.isclose(geom.pitch_diameter_mm, 50.0, abs_tol=1e-9)
    assert math.isclose(geom.tip_diameter_mm, 55.0, abs_tol=1e-9)
    assert math.isclose(geom.outside_diameter_mm, 55.0, abs_tol=1e-9)
    assert math.isclose(geom.root_diameter_mm, 43.75, abs_tol=1e-9)
    assert math.isclose(geom.base_diameter_mm, 50.0 * math.cos(math.radians(20.0)), abs_tol=1e-9)
    assert math.isclose(geom.circular_pitch_mm, 2.5 * math.pi, abs_tol=1e-9)
    assert math.isclose(geom.tooth_thickness_at_pitch_mm, 1.25 * math.pi, abs_tol=1e-9)
    assert geom.undercut_risk is False
    assert std_mod.polygon_is_closed_ccw(geom.outline_points_mm) is True

    # Read-only STV keyway lookup (20 mm bore -> 17 < d <= 22 => b=6.0, t2_bac=2.8)
    assert geom.keyway_info is not None
    assert geom.keyway_info["width_mm"] == 6.0
    assert geom.keyway_info["depth_mm"] == 2.8
    assert "TCVN 4216-86" in str(geom.keyway_info["source"])

    # Read-only STV gear_w.py span measurement
    assert geom.stv_span is not None
    assert geom.stv_span["available"] is True
    assert geom.stv_span["teeth_spanned_zn"] >= 2
    assert geom.stv_span["span_measurement_w_mm"] > 0.0

    # Undercut detection for z=12 at 20 deg (minimum=18)
    small_gear = std_mod.calculate_external_spur_gear(
        std_mod.SpurGearSpec(module_mm=2.0, teeth=12, face_width_mm=10.0)
    )
    assert small_gear.undercut_risk is True
    assert small_gear.minimum_teeth_without_undercut == 18

    # Center distance helper (standard & shifted)
    cd_std = std_mod.calculate_gear_center_distance(2.5, 20, 40)
    assert cd_std["standard_center_distance_mm"] == 75.0
    assert cd_std["working_center_distance_mm"] == 75.0
    assert cd_std["gear_ratio"] == 2.0

    cd_shift = std_mod.calculate_gear_center_distance(2.5, 20, 40, profile_shift_1=0.2, profile_shift_2=0.3)
    assert cd_shift["working_center_distance_mm"] > cd_shift["standard_center_distance_mm"]

    # Validation errors
    with pytest.raises(ValueError, match="smaller than root"):
        std_mod.calculate_external_spur_gear(
            std_mod.SpurGearSpec(module_mm=2.0, teeth=20, face_width_mm=10.0, bore_diameter_mm=40.0)
        )


def test_create_spur_gear_com_mm_to_cm_circular_pattern_and_keyway(tmp_path: Path) -> None:
    app, doc, rec = _make_mock_part_app()
    spec = std_mod.SpurGearSpec(
        module_mm=3.0,
        teeth=24,
        face_width_mm=25.0,
        bore_diameter_mm=25.0,
        hub_diameter_mm=42.0,
        hub_length_mm=35.0,
        keyway=True,
        build_strategy="circular_pattern",
    )
    out_ipt = tmp_path / "spur_m3_z24.ipt"
    res = std_mod.create_spur_gear(app, spec, doc=doc, output_path=out_ipt, workspace_root=tmp_path)

    assert res["ok"] is True
    assert res["status"] == "review_required"
    assert res["pitch_diameter_mm"] == 72.0
    assert res["tip_diameter_mm"] == 78.0
    assert res["root_diameter_mm"] == 64.5
    assert res["save_result"]["ok"] is True
    assert out_ipt.is_file()

    # Verify mm -> cm conversions on root blank circle & extrude distance
    root_sketch = rec["sketches"][0]
    _center, root_r_cm = root_sketch.circles_added[0]
    assert math.isclose(root_r_cm, (64.5 / 2.0) / 10.0, abs_tol=1e-9)
    assert math.isclose(rec["extrudes"][0].distance_cm, 2.5, abs_tol=1e-9)

    # Verify single-tooth spline + tip arc + CircularPatternFeatures (24 teeth, 2*pi rad)
    tooth_sketch = rec["sketches"][1]
    assert len(tooth_sketch.splines_added) == 2
    assert len(tooth_sketch.arcs_added) == 1
    assert len(rec["patterns"]) == 1
    pat = rec["patterns"][0]
    assert pat.Count == 24
    assert math.isclose(pat.Angle_rad, 2.0 * math.pi, abs_tol=1e-9)
    assert pat.FitWithinAngle is True

    # Verify hub (35 mm -> 3.5 cm), bore (25 mm -> r=1.25 cm), and STV keyway (25 mm -> b=8, t2=3.3)
    kinds = [f["kind"] for f in res["created_features"]]
    assert kinds == ["root_blank", "seed_tooth", "circular_pattern", "hub", "bore", "keyway"]
    assert res["keyway"]["width_mm"] == 8.0
    assert res["keyway"]["depth_mm"] == 3.3
    assert rec["updates"] >= 1
    assert app.TransactionManager.transactions[-1].ended is True


def test_helical_spring_formulas_and_coil_features_com_calls() -> None:
    spec = std_mod.HelicalSpringSpec(
        wire_diameter_mm=2.5,
        mean_diameter_mm=20.0,
        free_length_mm=60.0,
        total_coils=8.0,
        end_type="closed_ground",
        clockwise=False,
        shear_modulus_mpa=79300.0,
    )
    geom = std_mod.calculate_helical_spring(spec)
    assert math.isclose(geom.pitch_mm, 7.5, abs_tol=1e-9)
    assert math.isclose(geom.outer_diameter_mm, 22.5, abs_tol=1e-9)
    assert math.isclose(geom.inner_diameter_mm, 17.5, abs_tol=1e-9)
    assert math.isclose(geom.active_coils, 6.0, abs_tol=1e-9)
    assert math.isclose(geom.solid_height_mm, 20.0, abs_tol=1e-9)
    assert math.isclose(geom.spring_index, 8.0, abs_tol=1e-9)
    expected_rate = 79300.0 * (2.5 ** 4) / (8.0 * (20.0 ** 3) * 6.0)
    assert math.isclose(geom.spring_rate_n_per_mm or 0.0, expected_rate, rel_tol=1e-9)

    app, doc, rec = _make_mock_part_app(volume_cm3=geom.ideal_volume_mm3 / 1000.0)
    res = std_mod.create_helical_spring(app, spec, doc=doc, plane_name="XZ Plane")
    assert res["ok"] is True
    assert res["status"] == "review_required"
    assert res["volume_matches_ideal"] is True

    # Verify wire cross-section SketchCircle (R_offset = 10mm = 1.0cm, r_wire = 1.25mm = 0.125cm)
    coil_sketch = rec["sketches"][0]
    w_center, w_radius_cm = coil_sketch.circles_added[0]
    assert math.isclose(w_center.X, 1.0, abs_tol=1e-9)
    assert math.isclose(w_radius_cm, 0.125, abs_tol=1e-9)

    # Verify CoilFeatures.AddByRevolutionAndHeight call (height = 60mm -> 6.0cm, deg -> rad flat angles)
    assert len(rec["coils"]) == 1
    coil = rec["coils"][0]
    assert coil["mode"] == "revolution_and_height"
    assert math.isclose(coil["arg1"], 8.0, abs_tol=1e-9)
    assert math.isclose(coil["arg2"], 6.0, abs_tol=1e-9)
    assert coil["flat_start"] is True and coil["flat_end"] is True
    assert math.isclose(coil["start_transition_rad"], math.radians(90.0), abs_tol=1e-9)
    assert math.isclose(coil["start_flat_rad"], math.radians(270.0), abs_tol=1e-9)
    assert math.isclose(res["coil_readback"]["height_mm"], 60.0, abs_tol=1e-6)
    assert math.isclose(res["coil_readback"]["revolutions"], 8.0, abs_tol=1e-6)

    # Verify PitchAndHeight coil_mode and outer_diameter_mm derivation
    spec_ph = std_mod.HelicalSpringSpec(
        wire_diameter_mm=2.0,
        outer_diameter_mm=22.0,
        helix_height_mm=40.0,
        turns=5.0,
        end_type="open",
        coil_mode="pitch_and_height",
    )
    res_ph = std_mod.create_helical_spring(app, spec_ph, doc=doc)
    assert res_ph["ok"] is True
    assert rec["coils"][-1]["mode"] == "pitch_and_height"
    assert math.isclose(rec["coils"][-1]["arg1"], 0.8, abs_tol=1e-9)  # pitch 8mm -> 0.8cm
    assert math.isclose(rec["coils"][-1]["arg2"], 4.0, abs_tol=1e-9)  # height 40mm -> 4.0cm
    assert rec["coils"][-1]["flat_start"] is False


def test_roller_sprocket_formulas_and_circular_pattern_com() -> None:
    spec = std_mod.SprocketSpec(
        chain_pitch_mm=12.7,
        roller_diameter_mm=7.95,
        teeth=18,
        thickness_mm=7.2,
        bore_diameter_mm=20.0,
        keyway=True,
        build_strategy="circular_pattern",
    )
    geom = std_mod.calculate_roller_sprocket(spec)
    expected_pd = 12.7 / math.sin(math.pi / 18)
    expected_od = 12.7 * (0.6 + 1.0 / math.tan(math.pi / 18))
    assert math.isclose(geom.pitch_diameter_mm, expected_pd, abs_tol=1e-9)
    assert math.isclose(geom.outside_diameter_mm, expected_od, abs_tol=1e-9)
    assert math.isclose(geom.root_diameter_mm, expected_pd - 7.95, abs_tol=1e-9)
    assert math.isclose(geom.seating_radius_mm, 0.505 * 7.95, abs_tol=1e-9)
    assert std_mod.polygon_is_closed_ccw(geom.profile_xy_mm) is True
    assert geom.keyway_info is not None and geom.keyway_info["width_mm"] == 6.0

    app, doc, rec = _make_mock_part_app()
    res = std_mod.create_roller_sprocket(app, spec, doc=doc)
    assert res["ok"] is True
    assert res["status"] == "review_required"

    # Outer blank circle OD/2 in cm, thickness 7.2mm -> 0.72cm, circular pattern 18 pockets
    _c, blank_r_cm = rec["sketches"][0].circles_added[0]
    assert math.isclose(blank_r_cm, (expected_od / 2.0) / 10.0, abs_tol=1e-9)
    assert math.isclose(rec["extrudes"][0].distance_cm, 0.72, abs_tol=1e-9)
    assert rec["patterns"][0].Count == 18
    assert math.isclose(rec["patterns"][0].Angle_rad, 2.0 * math.pi, abs_tol=1e-9)

    # Validation: bore >= root diameter rejected
    with pytest.raises(ValueError, match="less than root diameter"):
        std_mod.calculate_roller_sprocket(
            std_mod.SprocketSpec(chain_pitch_mm=12.7, roller_diameter_mm=7.95, teeth=10, thickness_mm=7.2, bore_diameter_mm=40.0)
        )


# ---------------------------------------------------------------------------
# 3. Mesh Reference Import (.stl / .obj / .3mf) Tests
# ---------------------------------------------------------------------------


def _write_minimal_binary_stl(path: Path, triangle_count: int = 4) -> Path:
    header = b"Binary STL test fixture".ljust(80, b"\x00")
    body = struct.pack("<I", triangle_count) + (b"\x00" * 50 * triangle_count)
    path.write_bytes(header + body)
    return path


def _write_minimal_obj(path: Path) -> Path:
    path.write_text(
        "# Minimal OBJ cube corner\n"
        "v 0.0 0.0 0.0\n"
        "v 10.0 0.0 0.0\n"
        "v 0.0 10.0 0.0\n"
        "v 0.0 0.0 10.0\n"
        "f 1 2 3\n"
        "f 1 2 4\n",
        encoding="utf-8",
    )
    return path


def test_mesh_reference_stl_translator_import_datums_and_save(tmp_path: Path) -> None:
    stl_file = _write_minimal_binary_stl(tmp_path / "scan_part.stl", triangle_count=12)
    stats = mesh_mod.probe_source_mesh_stats(stl_file)
    assert stats["estimated_facets"] == 12
    assert stats["format_detail"] == "STL (binary)"

    # Build mocked PartDocument containing a MeshFeatureSet with RangeBox in cm: (-5, -2, 0) .. (5, 4, 3) cm
    # -> in mm: min=(-50, -20, 0), max=(50, 40, 30), size=(100, 60, 30), center=(0, 10, 15) mm
    app, doc, rec = _make_mock_part_app(bbox_cm=((-5.0, -2.0, 0.0), (5.0, 4.0, 3.0)))
    mesh_entity = SimpleNamespace(
        CoordinateIndexSet=SimpleNamespace(Count=36),  # 12 triangles
        CoordinateSet=SimpleNamespace(Count=18),
    )
    mesh_feat = SimpleNamespace(
        Name="MeshFeature1",
        Visible=True,
        Suppressed=False,
        RangeBox=MockBox((-5.0, -2.0, 0.0), (5.0, 4.0, 3.0)),
        Entities=MockCollection([mesh_entity]),
    )
    mesh_set = MockCollection([mesh_feat])
    mesh_set.Name = "MeshFeatureSet1"
    mesh_set.Visible = True
    mesh_set.Suppressed = False
    mesh_set.RangeBox = MockBox((-5.0, -2.0, 0.0), (5.0, 4.0, 3.0))
    doc.ComponentDefinition.MeshFeatureSets = MockCollection([mesh_set])

    captured_options: dict[str, Any] = {}

    class _MockSTLImportAddIn:
        ClassIdString = inv_enums.STL_IMPORT_TRANSLATOR_CLSID
        DisplayName = "Translator: STL Import"
        Activated = True

        def HasOpenOptions(self, _dm: Any, _ctx: Any, _opts: Any) -> bool:
            return True

        def Open(self, dm: Any, _ctx: Any, opts: MockNameValueMap, _target: Any) -> Any:
            captured_options["file"] = dm.FileName
            captured_options["opts"] = dict(opts.data)
            return doc

    addins = MockCollection([_MockSTLImportAddIn()])
    addins.ItemById = lambda cid: addins.Item(1) if cid.lower() == inv_enums.STL_IMPORT_TRANSLATOR_CLSID.lower() else None
    app.ApplicationAddIns = addins

    out_ipt = tmp_path / "imported_scan.ipt"
    res = mesh_mod.import_mesh_reference(
        stl_file,
        output_ipt=out_ipt,
        app=app,
        units="mm",
        model_type="graphics",
        import_strategy="auto",
        create_reference_datums=True,
        workspace_root=tmp_path,
    )

    assert res["ok"] is True
    assert res["import_strategy_used"] == "translator_addin"
    assert captured_options["opts"]["ImportUnits"] == int(inv_enums.STLExportUnitsEnum.kSTLUnitsMillimeter)
    assert res["facet_count"] == 12
    assert res["bounding_box_mm"]["min_mm"] == [-50.0, -20.0, 0.0]
    assert res["bounding_box_mm"]["max_mm"] == [50.0, 40.0, 30.0]
    assert res["size_mm"] == [100.0, 60.0, 30.0]
    assert res["center_mm"] == [0.0, 10.0, 15.0]
    assert res["saved"] is True and out_ipt.is_file()

    # Verify reference datums created in cm: center=(0, 1.0, 1.5) cm
    assert res["reference_datums"]["ok"] is True
    assert res["reference_datums"]["created_count"] == 7  # 1 point + 3 planes + 3 axes
    assert math.isclose(rec["work_points"][0].Point.Y, 1.0, abs_tol=1e-9)
    assert math.isclose(rec["work_points"][0].Point.Z, 1.5, abs_tol=1e-9)
    assert math.isclose(rec["work_planes"][1].Offset_cm, 1.0, abs_tol=1e-9)
    assert math.isclose(rec["work_planes"][2].Offset_cm, 1.5, abs_tol=1e-9)


def test_mesh_reference_obj_imported_components_and_3mf_capability_gap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    obj_file = _write_minimal_obj(tmp_path / "shell.obj")
    obj_stats = mesh_mod.probe_source_mesh_stats(obj_file)
    assert obj_stats["estimated_vertices"] == 4
    assert obj_stats["estimated_facets"] == 2

    app, doc, _rec = _make_mock_part_app(bbox_cm=((0.0, 0.0, 0.0), (1.0, 1.0, 1.0)))
    created_defs: list[Any] = []

    def _create_imp_def(path_str: str) -> SimpleNamespace:
        d = SimpleNamespace(
            FullFileName=path_str,
            ImportUnitsType=None,
            ImportedModelGeometryTypes=None,
            ImportedAssemblyOrganizationType=None,
            ReferenceModel=False,
        )
        created_defs.append(d)
        return d

    def _add_imp_comp(imp_def: Any) -> SimpleNamespace:
        comp = SimpleNamespace(Name="ImportedObj1", LinkedToFile=imp_def.ReferenceModel, IsEmbedded=not imp_def.ReferenceModel)
        doc.ComponentDefinition.ReferenceComponents.ImportedComponents._items.append(comp)
        return comp

    doc.ComponentDefinition.ReferenceComponents.ImportedComponents.CreateDefinition = _create_imp_def
    doc.ComponentDefinition.ReferenceComponents.ImportedComponents.Add = _add_imp_comp
    monkeypatch.setattr(mesh_mod, "new_metric_part", lambda _app, create_visible=True: (doc, {"ok": True}))

    res = mesh_mod.import_mesh_reference(
        obj_file,
        app=app,
        units="m",
        model_type="surface",
        import_strategy="imported_component",
        reference_model=True,
        workspace_root=tmp_path,
    )
    assert res["ok"] is True
    assert res["import_strategy_used"] == "imported_components"
    assert created_defs[0].ImportUnitsType == int(inv_enums.ImportUnitsTypeEnum.kMeterUnitsType)
    assert created_defs[0].ReferenceModel is True
    assert res["body_counts"]["imported_components"] == 1

    # .3mf graceful capability_gap when neither ImportedComponents nor MeshFeatureSets supports it
    threemf = tmp_path / "model.3mf"
    threemf.write_bytes(b"PK\x03\x04FAKE_3MF")
    app2, doc2, _ = _make_mock_part_app()
    doc2.ComponentDefinition.ReferenceComponents.ImportedComponents = None
    doc2.ComponentDefinition.MeshFeatureSets = None
    monkeypatch.setattr(mesh_mod, "new_metric_part", lambda _app, create_visible=True: (doc2, {"ok": True}))

    res_3mf = mesh_mod.import_mesh_reference(threemf, app=app2, workspace_root=tmp_path)
    assert res_3mf["ok"] is False
    assert res_3mf["status"] == "unsupported"
    assert res_3mf["capability_gap"]["capability_id"] == "mesh_import_3mf"

    # Unsupported format rejected loudly
    bad_file = tmp_path / "mesh.glb"
    bad_file.write_bytes(b"glTF")
    with pytest.raises(ValueError, match="Unsupported mesh format"):
        mesh_mod.import_mesh_reference(bad_file, app=app, workspace_root=tmp_path)


# ---------------------------------------------------------------------------
# 4. Kinematic Motion Study & Per-Step Interference Tests
# ---------------------------------------------------------------------------


def _make_mock_assembly_app(
    *,
    initial_offset_cm: float = 0.0,
    initial_angle_rad: float = 0.0,
    collide_above_cm: float | None = None,
    fail_update_at_step: int | None = None,
) -> tuple[Any, Any, dict[str, Any]]:
    """Build a mocked Inventor AssemblyDocument with drivable Mate & Angle constraints."""
    state: dict[str, Any] = {
        "mate_param": SimpleNamespace(Name="d0", Expression="0 mm", Value=float(initial_offset_cm), Units="mm"),
        "angle_param": SimpleNamespace(Name="d1", Expression="0 deg", Value=float(initial_angle_rad), Units="deg"),
        "updates": 0,
        "offset_history_cm": [],
        "angle_history_rad": [],
        "drive_settings_calls": [],
    }

    class _MockMatrix:
        def __init__(self, tx_cm: float = 0.0, angle_rad: float = 0.0) -> None:
            c = math.cos(angle_rad)
            s = math.sin(angle_rad)
            self._m = [
                [c, -s, 0.0, tx_cm],
                [s, c, 0.0, 0.0],
                [0.0, 0.0, 1.0, 0.0],
                [0.0, 0.0, 0.0, 1.0],
            ]

        def Cell(self, r: int, col: int) -> float:
            return self._m[r - 1][col - 1]

    class _DynamicOcc:
        def __init__(self, name: str, grounded: bool = False) -> None:
            self.Name = name
            self.Grounded = grounded
            self.Suppressed = False

        @property
        def Transformation(self) -> _MockMatrix:
            if self.Grounded:
                return _MockMatrix(0.0, 0.0)
            return _MockMatrix(tx_cm=float(state["mate_param"].Value), angle_rad=float(state["angle_param"].Value))

    occ_base = _DynamicOcc("Base:1", grounded=True)
    occ_slider = _DynamicOcc("Slider:1", grounded=False)

    class _MockDriveSettings:
        def __init__(self, drive_type: int) -> None:
            self.IsInitialized = True
            self.DriveType = drive_type
            self.StartValue = "0 mm"
            self.EndValue = "100 mm"
            self.CollisionDetection = False
            self.DriveAdaptivity = False
            self.FrameRate = 15
            self.RepetitionCount = 1

        def SetIncrement(self, inc_type: int, expr: str) -> None:
            state["drive_settings_calls"].append((inc_type, expr))

    mate_con = SimpleNamespace(
        Name="Mate:1",
        Type=int(inv_enums.ObjectTypeEnum.kMateConstraintObject),
        Suppressed=False,
        HealthStatus=int(inv_enums.HealthStatusEnum.kUpToDateHealth),
        OccurrenceOne=occ_base,
        OccurrenceTwo=occ_slider,
        Offset=state["mate_param"],
        ConstraintLimits=SimpleNamespace(
            MinimumEnabled=True,
            Minimum=SimpleNamespace(Value=0.0),
            MaximumEnabled=True,
            Maximum=SimpleNamespace(Value=10.0),  # 100 mm
            RestingPositionEnabled=False,
        ),
        DriveSettings=_MockDriveSettings(int(inv_enums.DriveTypeEnum.kDriveOffsetType)),
    )

    angle_con = SimpleNamespace(
        Name="Angle:1",
        Type=int(inv_enums.ObjectTypeEnum.kAngleConstraintObject),
        Suppressed=False,
        HealthStatus=int(inv_enums.HealthStatusEnum.kUpToDateHealth),
        OccurrenceOne=occ_base,
        OccurrenceTwo=occ_slider,
        Angle=state["angle_param"],
        ConstraintLimits=SimpleNamespace(
            MinimumEnabled=False,
            MaximumEnabled=False,
            RestingPositionEnabled=False,
        ),
        DriveSettings=_MockDriveSettings(int(inv_enums.DriveTypeEnum.kDriveAngleType)),
    )

    suppressed_con = SimpleNamespace(
        Name="Flush:Suppressed",
        Type=int(inv_enums.ObjectTypeEnum.kFlushConstraintObject),
        Suppressed=True,
        HealthStatus=int(inv_enums.HealthStatusEnum.kSuppressedHealth),
        OccurrenceOne=occ_base,
        OccurrenceTwo=occ_slider,
        Offset=SimpleNamespace(Name="d2", Expression="0 mm", Value=0.0),
    )

    def _analyze_interference(_set1: Any, _set2: Any = None) -> MockCollection:
        if collide_above_cm is not None and float(state["mate_param"].Value) > collide_above_cm:
            hit = SimpleNamespace(
                OccurrenceOne=occ_base,
                OccurrenceTwo=occ_slider,
                Volume=0.25,  # 250 mm^3
                Centroid=MockPoint3d(1.0, 2.0, 3.0),
                InterferenceBody=SimpleNamespace(RangeBox=MockBox((0.5, 1.5, 2.5), (1.5, 2.5, 3.5))),
            )
            return MockCollection([hit])
        return MockCollection([])

    pos_rep = SimpleNamespace(Name="Master")
    comp_def = SimpleNamespace(
        Constraints=MockCollection([mate_con, angle_con, suppressed_con]),
        Occurrences=MockCollection([occ_base, occ_slider]),
        Parameters=MockCollection([state["mate_param"], state["angle_param"]]),
        AnalyzeInterference=_analyze_interference,
        RepresentationsManager=SimpleNamespace(
            ActivePositionalRepresentation=pos_rep,
            PositionalRepresentations=MockCollection([pos_rep]),
        ),
        SimulationManager=SimpleNamespace(DynamicSimulations=MockCollection([])),
    )

    def _update2(_accept: bool = True) -> bool:
        state["updates"] += 1
        state["offset_history_cm"].append(float(state["mate_param"].Value))
        state["angle_history_rad"].append(float(state["angle_param"].Value))
        if fail_update_at_step is not None and state["updates"] == fail_update_at_step:
            return False
        return True

    asm_doc = SimpleNamespace(
        DocumentType=int(inv_enums.DocumentTypeEnum.kAssemblyDocumentObject),
        DisplayName="SliderMechanism.iam",
        FullFileName="",
        ComponentDefinition=comp_def,
        Update2=_update2,
    )

    dyn_addin = SimpleNamespace(
        ClassIdString=inv_enums.DYNAMIC_SIMULATION_ADDIN_CLSID,
        DisplayName="Simulation: Dynamic Simulation",
        Activated=False,
    )
    addins = MockCollection([dyn_addin])
    addins.ItemById = lambda cid: dyn_addin if cid.lower() == inv_enums.DYNAMIC_SIMULATION_ADDIN_CLSID.lower() else None

    app = SimpleNamespace(
        SoftwareVersion=SimpleNamespace(Major=25, Minor=0),
        SilentOperation=False,
        TransactionManager=MockTransactionManager(),
        TransientObjects=MockTransientObjects(),
        ActiveDocument=asm_doc,
        ApplicationAddIns=addins,
    )
    return app, asm_doc, state


def test_motion_inspect_constraints_and_dynamic_simulation_disclosure() -> None:
    app, asm_doc, _state = _make_mock_assembly_app(initial_offset_cm=1.5, initial_angle_rad=math.radians(30.0))
    info = motion_mod.inspect_motion_constraints(app, asm_doc)

    assert info["ok"] is True
    assert info["total_constraints"] == 3
    assert info["drivable_constraint_count"] == 2
    assert info["drivable_constraints"] == ["Mate:1", "Angle:1"]

    mate_info = info["constraints"][0]
    assert mate_info["current_value"] == 15.0  # 1.5 cm -> 15.0 mm
    assert mate_info["units"] == "mm"
    assert mate_info["limits"]["maximum_value"] == 100.0  # 10.0 cm -> 100.0 mm

    angle_info = info["constraints"][1]
    assert math.isclose(angle_info["current_value"], 30.0, abs_tol=1e-6)
    assert angle_info["units"] == "deg"

    assert info["dynamic_simulation"]["addin"]["installed"] is True
    assert info["dynamic_simulation"]["headless_physics_supported"] is False
    assert "Dynamic Simulation" in info["dynamic_simulation"]["limitation_notice"]


def test_motion_stepped_linear_sweep_interference_trace_export_and_restore(tmp_path: Path) -> None:
    # Initial offset 5 mm (0.5 cm), sweep 0 -> 40 mm step 10 mm, collide when offset > 25 mm (2.5 cm)
    app, asm_doc, state = _make_mock_assembly_app(initial_offset_cm=0.5, collide_above_cm=2.5)
    trace_json = tmp_path / "trace.json"
    trace_csv = tmp_path / "trace.csv"

    res = motion_mod.run_kinematic_motion_study(
        app,
        asm_doc=asm_doc,
        constraint_name="Mate:1",
        start_value=0.0,
        end_value=40.0,
        step_size=10.0,
        check_interference=True,
        update_drive_settings=True,
        restore_initial=True,
        export_trace_json=trace_json,
        export_trace_csv=trace_csv,
        workspace_root=tmp_path,
    )

    assert res["ok"] is True
    assert res["status"] == "collision_detected"
    assert res["planned_steps"] == 5
    assert res["executed_steps"] == 5
    assert res["collision_step_count"] == 2  # 30 mm and 40 mm steps collide
    assert res["collision_steps"][0]["drive_value"] == 30.0
    assert res["collision_steps"][0]["total_interference_volume_mm3"] == 250.0

    # Verify mm -> cm written on steps (0, 1, 2, 3, 4 cm) + restored back to 0.5 cm (5 mm)!
    assert state["offset_history_cm"][:5] == [0.0, 1.0, 2.0, 3.0, 4.0]
    assert math.isclose(state["mate_param"].Value, 0.5, abs_tol=1e-9)
    assert res["restored_ok"] is True
    assert res["restored_value"] == 5.0

    # Verify occurrence position readback in mm at step 4 (40 mm)
    slider_step4 = [o for o in res["steps"][4]["occurrences"] if o["name"] == "Slider:1"][0]
    assert slider_step4["position_mm"] == [40.0, 0.0, 0.0]

    # Verify JSON & CSV trace exports inside workspace
    assert trace_json.is_file() and trace_csv.is_file()
    parsed = json.loads(trace_json.read_text(encoding="utf-8"))
    assert parsed["executed_steps"] == 5
    with trace_csv.open("r", encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert len(rows) == 10  # 5 steps x 2 occurrences

    # Verify validation gate fails when require_zero_interference=True
    val_fail = motion_mod.validate_motion_study_summary(res, require_zero_interference=True, require_restored=True)
    assert val_fail["status"] == "fail"
    assert any("Interference detected" in msg for msg in val_fail["issues"])


def test_motion_rotary_rpm_sweep_deg_to_rad_and_early_stop_restore(tmp_path: Path) -> None:
    app, asm_doc, state = _make_mock_assembly_app(initial_angle_rad=0.0)
    # 10 RPM for 1.5 s => 10 * 6 * 1.5 = 90 deg over 3 intervals (0, 30, 60, 90 deg)
    res = motion_mod.run_kinematic_motion_study(
        app,
        asm_doc=asm_doc,
        shaft_component="Base",
        rotor_component="Slider",
        rpm=10.0,
        duration_seconds=1.5,
        step_count=3,
        check_interference=True,
        restore_initial=True,
        workspace_root=tmp_path,
    )
    assert res["ok"] is True
    assert res["status"] == "ok"
    assert res["units"] == "deg"
    assert res["end_value"] == 90.0
    assert math.isclose(state["angle_history_rad"][3], math.radians(90.0), abs_tol=1e-9)
    assert math.isclose(state["angle_param"].Value, 0.0, abs_tol=1e-9)
    assert res["restored_ok"] is True

    slider_90 = [o for o in res["steps"][3]["occurrences"] if o["name"] == "Slider:1"][0]
    assert math.isclose(slider_90["euler_xyz_deg"][2], 90.0, abs_tol=1e-4)

    val_pass = motion_mod.validate_motion_study_summary(
        res,
        target_name="Angle:1",
        minimum_steps=4,
        require_zero_interference=True,
        require_restored=True,
    )
    assert val_pass["status"] == "pass"


# ---------------------------------------------------------------------------
# 5. Final MCP Registry Completeness (118 Tools) & Zero UNKNOWN Policy Check
# ---------------------------------------------------------------------------


def test_phase3b2_final_mcp_registry_and_zero_unknown_policy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reg = server.build_registry()
    registered = set(reg.names())

    expected_phase3b2 = {
        "inv_calculate_standard_part",
        "inv_create_spur_gear",
        "inv_create_helical_spring",
        "inv_create_roller_sprocket",
        "inv_import_mesh_reference",
        "inv_inspect_mesh_reference",
        "inv_inspect_motion_constraints",
        "inv_run_kinematic_motion",
        "inv_validate_motion_study",
    }
    assert expected_phase3b2 <= registered
    assert len(registered) == 118

    # Assert ZERO Effect.UNKNOWN across the ENTIRE 118-tool MCP registry
    unknown_tools = [
        name for name in sorted(registered) if policy.classify(name)[0] is policy.Effect.UNKNOWN
    ]
    assert unknown_tools == [], f"Unclassified tools found in policy.py: {unknown_tools}"

    # Verify static & conditional policy effects for Phase 3B-2 tools
    assert policy.classify("inv_calculate_standard_part", {})[0] is policy.Effect.READ
    assert policy.classify("inv_create_spur_gear", {"dry_run": True})[0] is policy.Effect.READ
    assert policy.classify("inv_create_spur_gear", {"dry_run": False})[0] is policy.Effect.WRITE
    assert policy.classify("inv_create_helical_spring", {"dry_run": True})[0] is policy.Effect.READ
    assert policy.classify("inv_create_helical_spring", {"dry_run": False})[0] is policy.Effect.WRITE
    assert policy.classify("inv_create_roller_sprocket", {"dry_run": True})[0] is policy.Effect.READ
    assert policy.classify("inv_create_roller_sprocket", {"dry_run": False})[0] is policy.Effect.WRITE
    assert policy.classify("inv_import_mesh_reference", {})[0] is policy.Effect.WRITE
    assert policy.classify("inv_inspect_mesh_reference", {})[0] is policy.Effect.READ
    assert policy.classify("inv_inspect_motion_constraints", {})[0] is policy.Effect.READ
    assert policy.classify("inv_run_kinematic_motion", {})[0] is policy.Effect.WRITE
    assert policy.classify("inv_validate_motion_study", {})[0] is policy.Effect.READ

    # Handler smoke tests (offline + mocked COM)
    monkeypatch.setattr(server, "default_workspace_root", lambda: tmp_path)

    calc = server.inv_calculate_standard_part(
        "spur_gear",
        {"module_mm": 2.0, "teeth": 20, "face_width_mm": 15.0},
        mate_teeth=40,
    )
    assert calc["ok"] is True
    assert calc["pitch_diameter_mm"] == 40.0
    assert calc["center_distance"]["standard_center_distance_mm"] == 60.0

    gear_dry = server.inv_create_spur_gear(module_mm=2.0, teeth=20, face_width_mm=15.0, dry_run=True)
    assert gear_dry["ok"] is True and gear_dry["dry_run"] is True

    spring_dry = server.inv_create_helical_spring(
        wire_diameter_mm=2.0,
        mean_diameter_mm=16.0,
        free_length_mm=40.0,
        total_coils=6.0,
        dry_run=True,
    )
    assert spring_dry["ok"] is True and spring_dry["dry_run"] is True

    sprocket_dry = server.inv_create_roller_sprocket(
        chain_pitch_mm=12.7,
        roller_diameter_mm=7.95,
        teeth=16,
        thickness_mm=7.2,
        dry_run=True,
    )
    assert sprocket_dry["ok"] is True and sprocket_dry["dry_run"] is True

    asm_app, _asm_doc, _st = _make_mock_assembly_app()
    monkeypatch.setattr(server, "connect_inventor", lambda allow_launch=False: asm_app)

    insp = server.inv_inspect_motion_constraints()
    assert insp["ok"] is True and insp["drivable_constraint_count"] == 2

    sweep = server.inv_run_kinematic_motion(
        constraint_name="Mate:1",
        start_value=0.0,
        end_value=20.0,
        step_size=10.0,
        check_interference=True,
    )
    assert sweep["ok"] is True and sweep["executed_steps"] == 3

    val = server.inv_validate_motion_study(study_result=sweep, require_zero_interference=True)
    assert val["ok"] is True and val["validation"]["status"] == "pass"


def test_full_profile_gear_and_sprocket_and_mesh_feature_sets_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Full-profile spur gear (sw_gear.py exact polyline strategy)
    app_g, doc_g, rec_g = _make_mock_part_app()
    gear_res = std_mod.create_spur_gear(
        app_g,
        std_mod.SpurGearSpec(
            module_mm=2.0,
            teeth=16,
            face_width_mm=12.0,
            bore_diameter_mm=10.0,
            build_strategy="full_profile",
        ),
        doc=doc_g,
    )
    assert gear_res["ok"] is True
    assert gear_res["inventor_flank_entity"] == "polyline_chord_approximation"
    assert len(rec_g["patterns"]) == 0
    assert len(rec_g["sketches"][0].circles_added) == 1  # bore circle inside same sketch
    assert math.isclose(rec_g["extrudes"][0].distance_cm, 1.2, abs_tol=1e-9)

    # Full-profile roller sprocket (sw_sprocket.py exact polyline strategy)
    app_s, doc_s, rec_s = _make_mock_part_app()
    sp_res = std_mod.create_roller_sprocket(
        app_s,
        std_mod.SprocketSpec(
            chain_pitch_mm=12.7,
            roller_diameter_mm=7.95,
            teeth=12,
            thickness_mm=6.0,
            bore_diameter_mm=12.0,
            build_strategy="full_profile",
        ),
        doc=doc_s,
    )
    assert sp_res["ok"] is True
    assert len(rec_s["patterns"]) == 0
    assert math.isclose(rec_s["extrudes"][0].distance_cm, 0.6, abs_tol=1e-9)

    # MeshFeatureSets.Add fallback strategy & out-of-workspace rejection
    stl_file = _write_minimal_binary_stl(tmp_path / "fallback.stl", triangle_count=6)
    app_m, doc_m, _rec_m = _make_mock_part_app(bbox_cm=((0.0, 0.0, 0.0), (2.0, 3.0, 4.0)))
    msets = MockCollection()

    def _add_mset(full_name: str) -> SimpleNamespace:
        ms = MockCollection([])
        ms.Name = Path(full_name).stem
        ms.Visible = True
        ms.Suppressed = False
        ms.RangeBox = MockBox((0.0, 0.0, 0.0), (2.0, 3.0, 4.0))
        msets._items.append(ms)
        return ms

    msets.Add = _add_mset
    doc_m.ComponentDefinition.MeshFeatureSets = msets
    monkeypatch.setattr(mesh_mod, "new_metric_part", lambda _app, create_visible=True: (doc_m, {"ok": True}))

    m_res = mesh_mod.import_mesh_reference(
        stl_file,
        app=app_m,
        import_strategy="mesh_feature_set",
        workspace_root=tmp_path,
    )
    assert m_res["ok"] is True
    assert m_res["import_strategy_used"] == "mesh_feature_sets"
    assert m_res["size_mm"] == [20.0, 30.0, 40.0]

    with pytest.raises(ValueError, match="outside the allowed CAD workspace"):
        mesh_mod.import_mesh_reference(
            stl_file,
            output_ipt=tmp_path.parent / "escaped.ipt",
            app=app_m,
            import_strategy="mesh_feature_set",
            workspace_root=tmp_path,
        )


def test_motion_stop_on_interference_keyframes_and_exception_restore(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 1. stop_on_interference=True + keyframe capture inside workspace
    app, asm_doc, state = _make_mock_assembly_app(initial_offset_cm=0.2, collide_above_cm=1.5)
    kf_dir = tmp_path / "keyframes"

    def _fake_capture(_app: Any, path: Path, **_kwargs: Any) -> dict[str, Any]:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_bytes(b"\x89PNG\r\n\x1a\nFAKE_KEYFRAME")
        return {"ok": True, "output_path": str(path)}

    monkeypatch.setattr(motion_mod, "capture_view_png", _fake_capture)

    res = motion_mod.run_kinematic_motion_study(
        app,
        asm_doc=asm_doc,
        constraint_name="Mate:1",
        start_value=0.0,
        end_value=40.0,
        step_size=10.0,
        check_interference=True,
        stop_on_interference=True,
        capture_keyframes=True,
        keyframe_dir=kf_dir,
        restore_initial=True,
        workspace_root=tmp_path,
    )
    assert res["status"] == "collision_detected"
    assert res["executed_steps"] == 3  # stopped at step 2 (20 mm > 15 mm)
    assert res["stopped_early_reason"] is not None
    assert len(res["keyframes"]) == 3
    assert all(Path(k["path"]).is_file() for k in res["keyframes"])
    assert math.isclose(state["mate_param"].Value, 0.2, abs_tol=1e-9)
    assert res["restored_ok"] is True

    # 2. Exception mid-sweep MUST still restore initial driving value in finally!
    app2, asm_doc2, state2 = _make_mock_assembly_app(initial_offset_cm=1.25)
    orig_update = asm_doc2.Update2
    call_counter = {"n": 0}

    def _boom_update(accept: bool = True) -> bool:
        call_counter["n"] += 1
        if call_counter["n"] == 2:
            raise RuntimeError("Simulated COM rebuild failure")
        return orig_update(accept)

    asm_doc2.Update2 = _boom_update
    with pytest.raises(RuntimeError, match="Simulated COM rebuild failure"):
        motion_mod.run_kinematic_motion_study(
            app2,
            asm_doc=asm_doc2,
            constraint_name="Mate:1",
            start_value=0.0,
            end_value=30.0,
            step_size=10.0,
            restore_initial=True,
            workspace_root=tmp_path,
        )
    assert math.isclose(state2["mate_param"].Value, 1.25, abs_tol=1e-9)

