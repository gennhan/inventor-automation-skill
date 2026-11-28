"""Phase 1B-2a unit tests for inv_measure, inv_document_data, inv_appearance,
extended inv_enums, and MCP governance/discovery wiring.

All Autodesk Inventor COM interactions are strictly mocked (1-based indexing,
internal cm / cm^2 / cm^3 / rad / kg / kg*cm^2 database units) so tests run
deterministically offline without live Inventor.
"""

from __future__ import annotations

import datetime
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
import inv_appearance  # noqa: E402
import inv_document_data  # noqa: E402
import inv_enums  # noqa: E402
import inv_measure  # noqa: E402
import policy  # noqa: E402
import server as mcp_server  # noqa: E402


# ---------------------------------------------------------------------------
# Strict 1-Based Mock Inventor COM Harness
# ---------------------------------------------------------------------------


class MockComCollection:
    """Strict 1-based COM collection supporting integer index or string key lookup."""

    def __init__(self, items: list[Any] | None = None) -> None:
        self._items: list[Any] = list(items or [])

    @property
    def Count(self) -> int:
        return len(self._items)

    def Item(self, index: int | str) -> Any:
        if isinstance(index, str):
            for item in self._items:
                if getattr(item, "Name", None) == index or getattr(item, "DisplayName", None) == index or getattr(item, "InternalName", None) == index:
                    return item
            raise KeyError(f"Item '{index}' not found in MockComCollection")
        if index < 1 or index > len(self._items):
            raise IndexError(f"1-based COM index out of range: {index}")
        return self._items[index - 1]

    def Add(self, item: Any) -> Any:
        self._items.append(item)
        return item


class MockPoint3d:
    def __init__(self, x_cm: float, y_cm: float, z_cm: float) -> None:
        self.X = float(x_cm)
        self.Y = float(y_cm)
        self.Z = float(z_cm)


class MockVector3d:
    def __init__(self, x: float, y: float, z: float) -> None:
        self.X = float(x)
        self.Y = float(y)
        self.Z = float(z)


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


class MockColor:
    def __init__(self, r: int, g: int, b: int, opacity: float = 1.0) -> None:
        self.Red = int(r)
        self.Green = int(g)
        self.Blue = int(b)
        self.Opacity = float(opacity)


class MockAssetValue:
    def __init__(self, name: str, value: Any, value_type: int, units: str = "") -> None:
        self.Name = name
        self.DisplayName = name
        self.Value = value
        self.ValueType = int(value_type)
        self.Units = units


class MockAsset(MockComCollection):
    def __init__(
        self,
        name: str,
        display_name: str,
        asset_type: int,
        values: list[MockAssetValue] | None = None,
        physical_asset: Any = None,
    ) -> None:
        super().__init__(values or [])
        self.Name = name
        self.DisplayName = display_name
        self.AssetType = int(asset_type)
        self.PhysicalPropertiesAsset = physical_asset
        self.copied_targets: list[Any] = []

    def CopyTo(self, target_doc: Any, replace_existing: bool = False) -> MockAsset:
        self.copied_targets.append((target_doc, replace_existing))
        cloned = MockAsset(
            self.Name,
            self.DisplayName,
            self.AssetType,
            values=[
                MockAssetValue(v.Name, v.Value, v.ValueType, v.Units)
                for v in self._items
            ],
            physical_asset=self.PhysicalPropertiesAsset,
        )
        if self.AssetType == int(inv_enums.AssetTypeEnum.kAssetTypeMaterial):
            target_doc.MaterialAssets.Add(cloned)
        elif self.AssetType == int(inv_enums.AssetTypeEnum.kAssetTypeAppearance):
            target_doc.AppearanceAssets.Add(cloned)
        target_doc.Assets.Add(cloned)
        return cloned


class MockDocAssets(MockComCollection):
    def __init__(self, doc: Any, items: list[Any] | None = None) -> None:
        super().__init__(items)
        self._doc = doc

    def Add(self, asset_type_or_item: Any, local_type: str | None = None, reserved: Any = None, display_name: str | None = None) -> Any:
        if local_type is None:
            return super().Add(asset_type_or_item)
        dname = str(display_name or "CustomAppearance")
        asset = MockAsset(
            name=dname,
            display_name=dname,
            asset_type=int(asset_type_or_item),
            values=[
                MockAssetValue("generic_diffuse", MockColor(128, 128, 128, 1.0), int(inv_enums.AssetValueTypeEnum.kAssetValueTypeColor)),
                MockAssetValue("generic_transparency", 0.0, int(inv_enums.AssetValueTypeEnum.kAssetValueTypeFloat)),
                MockAssetValue("generic_glossiness", 0.5, int(inv_enums.AssetValueTypeEnum.kAssetValueTypeFloat)),
                MockAssetValue("generic_reflectivity_at_0deg", 0.2, int(inv_enums.AssetValueTypeEnum.kAssetValueTypeFloat)),
            ],
        )
        super().Add(asset)
        if int(asset_type_or_item) == int(inv_enums.AssetTypeEnum.kAssetTypeAppearance):
            self._doc.AppearanceAssets.Add(asset)
        return asset


class MockTransientObjects:
    def CreateObjectCollection(self) -> MockComCollection:
        return MockComCollection()

    def CreateFaceCollection(self) -> MockComCollection:
        return MockComCollection()

    def CreateEdgeCollection(self) -> MockComCollection:
        return MockComCollection()

    def CreateColor(self, r: int, g: int, b: int, opacity: float = 1.0) -> MockColor:
        return MockColor(r, g, b, opacity)


class MockTransientGeometry:
    def CreatePoint(self, x_cm: float, y_cm: float, z_cm: float) -> MockPoint3d:
        return MockPoint3d(x_cm, y_cm, z_cm)


class MockProperty:
    def __init__(self, prop_set: Any, name: str, value: Any) -> None:
        self._set = prop_set
        self.Name = name
        self.DisplayName = name
        self.Value = value
        self.Expression = str(value)

    def Delete(self) -> None:
        self._set._items.remove(self)


class MockPropertySet(MockComCollection):
    def __init__(self, name: str, internal_name: str, initial: dict[str, Any] | None = None) -> None:
        super().__init__()
        self.Name = name
        self.DisplayName = name
        self.InternalName = internal_name
        self.add_calls: list[tuple[Any, Any]] = []
        for k, v in (initial or {}).items():
            super().Add(MockProperty(self, k, v))

    def Add(self, prop_value: Any, name: Any = None, prop_id: Any = None) -> MockProperty:
        # Strict TypeLib signature check: PropValue FIRST, Name SECOND
        self.add_calls.append((prop_value, name))
        prop = MockProperty(self, str(name), prop_value)
        super().Add(prop)
        return prop


class MockTolerance:
    def __init__(self, tol_type: int = int(inv_enums.ToleranceTypeEnum.kDefaultTolerance), upper_cm: float = 0.0, lower_cm: float = 0.0, hole: str = "", shaft: str = "") -> None:
        self.ToleranceType = tol_type
        self.Upper = upper_cm
        self.Lower = lower_cm
        self.HoleTolerance = hole
        self.ShaftTolerance = shaft


class MockParameter:
    def __init__(
        self,
        parent_params: Any,
        name: str,
        value_db: Any,
        expression: str,
        units: str = "mm",
        param_type: int = int(inv_enums.ParameterTypeEnum.kUserParameter),
        tolerance: MockTolerance | None = None,
    ) -> None:
        self._parent = parent_params
        self.Name = name
        self._value = value_db
        self._expression = expression
        self.Units = units
        self.ParameterType = int(param_type)
        self.Comment = ""
        self.IsKey = False
        self.ExposedAsProperty = False
        self.InUse = True
        self.HealthStatus = int(inv_enums.HealthStatusEnum.kUpToDateHealth)
        self.Tolerance = tolerance or MockTolerance()

    @property
    def Expression(self) -> str:
        return self._expression

    @Expression.setter
    def Expression(self, expr: str) -> None:
        self._expression = str(expr)
        # Parse simple numeric expressions like "45.0 mm" or "30 deg" for readback
        tokens = self._expression.strip().split()
        if tokens:
            try:
                num = float(tokens[0])
                u = (tokens[1].lower() if len(tokens) > 1 else self.Units.lower())
                if u == "mm":
                    self._value = num / 10.0
                elif u == "cm":
                    self._value = num
                elif u == "deg":
                    self._value = math.radians(num)
                else:
                    self._value = num
            except ValueError:
                pass

    @property
    def Value(self) -> Any:
        return self._value

    @Value.setter
    def Value(self, val: Any) -> None:
        self._value = val

    def Delete(self) -> None:
        self._parent._remove(self)


class MockUserParameters(MockComCollection):
    def __init__(self, all_params: Any) -> None:
        super().__init__()
        self._all = all_params
        self.add_by_expression_calls: list[tuple[str, str, Any]] = []
        self.add_by_value_calls: list[tuple[str, Any, Any]] = []

    def AddByExpression(self, name: str, expression: str, units_spec: Any) -> MockParameter:
        # Strict TypeLib order: Name FIRST, Expression SECOND, UnitsSpecifier THIRD
        self.add_by_expression_calls.append((name, expression, units_spec))
        u_str = inv_enums.units_type_name(int(units_spec)) if isinstance(units_spec, int) else str(units_spec)
        p = MockParameter(self._all, name, 0.0, expression, units=u_str, param_type=int(inv_enums.ParameterTypeEnum.kUserParameter))
        p.Expression = expression
        super().Add(p)
        self._all.Add(p)
        return p

    def AddByValue(self, name: str, value: Any, units_spec: Any) -> MockParameter:
        self.add_by_value_calls.append((name, value, units_spec))
        u_str = inv_enums.units_type_name(int(units_spec)) if isinstance(units_spec, int) else str(units_spec)
        p = MockParameter(self._all, name, value, str(value), units=u_str, param_type=int(inv_enums.ParameterTypeEnum.kUserParameter))
        super().Add(p)
        self._all.Add(p)
        return p


class MockParameters(MockComCollection):
    def __init__(self) -> None:
        super().__init__()
        self.UserParameters = MockUserParameters(self)
        self.ModelParameters = MockComCollection()
        self.ReferenceParameters = MockComCollection()

    def add_model_param(self, name: str, value_db: float, expression: str, units: str = "mm", tolerance: MockTolerance | None = None) -> MockParameter:
        p = MockParameter(self, name, value_db, expression, units=units, param_type=int(inv_enums.ParameterTypeEnum.kModelParameter), tolerance=tolerance)
        self.ModelParameters.Add(p)
        self.Add(p)
        return p

    def _remove(self, param: MockParameter) -> None:
        if param in self._items:
            self._items.remove(param)
        if param in self.UserParameters._items:
            self.UserParameters._items.remove(param)


class MockNamedRep:
    def __init__(self, manager: Any, name: str, attr_active: str) -> None:
        self._mgr = manager
        self.Name = name
        self._attr_active = attr_active

    def Activate(self, skip_save: bool = True) -> None:
        setattr(self._mgr, self._attr_active, self)


class MockRepCollection(MockComCollection):
    def __init__(self, manager: Any, attr_active: str, initial_names: list[str]) -> None:
        super().__init__([MockNamedRep(manager, n, attr_active) for n in initial_names])
        self._mgr = manager
        self._attr_active = attr_active
        if self._items:
            setattr(self._mgr, attr_active, self._items[0])

    def Add(self, name: str, reserved: Any = None) -> MockNamedRep:
        rep = MockNamedRep(self._mgr, name, self._attr_active)
        super().Add(rep)
        return rep


class MockCylFace:
    """Mock cylindrical Face with configurable internal-hole vs external-boss normal."""

    def __init__(
        self,
        *,
        radius_cm: float,
        base_cm: tuple[float, float, float],
        axis: tuple[float, float, float],
        depth_cm: float,
        internal: bool,
        edge_count: int = 2,
        feature_name: str = "Hole1",
        transient_key: int = 101,
        use_normal_evaluator: bool = True,
    ) -> None:
        self.SurfaceType = int(inv_enums.SurfaceTypeEnum.kCylinderSurface)
        self.IsParamReversed = bool(internal)
        self.TransientKey = transient_key
        self.CreatedByFeature = SimpleNamespace(Name=feature_name)
        self.Edges = MockComCollection([SimpleNamespace() for _ in range(edge_count)])
        self.Appearance = None
        self.AppearanceSourceType = int(inv_enums.AppearanceSourceTypeEnum.kPartAppearance)

        # Pick a point on the cylinder wall at radius_cm along +X (or +Y if axis is X)
        ax = axis
        radial_dir = (0.0, 1.0, 0.0) if abs(ax[0]) > 0.9 else (1.0, 0.0, 0.0)
        mid_z = base_cm[2] + depth_cm / 2.0 if abs(ax[2]) > 0.9 else base_cm[2]
        pt = (
            base_cm[0] + radial_dir[0] * radius_cm,
            base_cm[1] + radial_dir[1] * radius_cm,
            mid_z,
        )
        self.PointOnFace = MockPoint3d(*pt)
        self.Geometry = SimpleNamespace(
            BasePoint=MockPoint3d(*base_cm),
            AxisVector=MockVector3d(*axis),
            Radius=float(radius_cm),
        )
        area_cm2 = 2.0 * math.pi * radius_cm * depth_cm
        lo = (base_cm[0] - radius_cm, base_cm[1] - radius_cm, base_cm[2])
        hi = (base_cm[0] + radius_cm, base_cm[1] + radius_cm, base_cm[2] + depth_cm)

        if use_normal_evaluator:
            sign = -1.0 if internal else 1.0
            outward = [sign * c for c in radial_dir]
            self.Evaluator = SimpleNamespace(
                Area=area_cm2,
                RangeBox=MockBox(lo, hi),
                GetNormalAtPoint=lambda _pt, n=outward: n,
            )
        else:
            self.Evaluator = SimpleNamespace(
                Area=area_cm2,
                RangeBox=MockBox(lo, hi),
            )


class MockPlanarFace:
    def __init__(self, normal: tuple[float, float, float], centroid_cm: tuple[float, float, float], area_cm2: float = 10.0, transient_key: int = 201) -> None:
        self.SurfaceType = int(inv_enums.SurfaceTypeEnum.kPlaneSurface)
        self.IsParamReversed = False
        self.TransientKey = transient_key
        self.CreatedByFeature = SimpleNamespace(Name="Extrusion1")
        self.Edges = MockComCollection([SimpleNamespace() for _ in range(4)])
        self.PointOnFace = MockPoint3d(*centroid_cm)
        self.Geometry = SimpleNamespace(
            Normal=MockVector3d(*normal),
            RootPoint=MockPoint3d(*centroid_cm),
        )
        self.Evaluator = SimpleNamespace(
            Area=area_cm2,
            RangeBox=MockBox(centroid_cm, centroid_cm),
            GetNormalAtPoint=lambda _pt, n=list(normal): n,
        )
        self.Appearance = None
        self.AppearanceSourceType = int(inv_enums.AppearanceSourceTypeEnum.kPartAppearance)


class MockMassProperties:
    def __init__(
        self,
        *,
        mass_kg: float = 0.785,
        volume_cm3: float = 100.0,
        area_cm2: float = 150.0,
        com_cm: tuple[float, float, float] = (5.0, 2.5, 1.0),
        xyz_kg_cm2: tuple[float, float, float, float, float, float] = (10.0, 20.0, 30.0, 0.5, 0.0, -0.25),
        principal_kg_cm2: tuple[float, float, float] = (9.5, 20.5, 30.0),
        rog_cm: tuple[float, float, float] = (1.2, 1.8, 2.1),
    ) -> None:
        self.Mass = mass_kg
        self.Volume = volume_cm3
        self.Area = area_cm2
        self.CenterOfMass = MockPoint3d(*com_cm)
        self.Accuracy = int(inv_enums.MassPropertiesAccuracyEnum.k_High)
        self.MassOverridden = False
        self.VolumeOverridden = False
        self.IncludeCosmeticWelds = False
        self._xyz = xyz_kg_cm2
        self._principal = principal_kg_cm2
        self._rog = rog_cm

    def XYZMomentsOfInertia(self) -> tuple[float, ...]:
        return self._xyz

    def PrincipalMomentsOfInertia(self) -> tuple[float, ...]:
        return self._principal

    def RadiusOfGyration(self) -> tuple[float, ...]:
        return self._rog


def _make_part_harness(*, major: int = 25) -> tuple[Any, Any]:
    """Build a complete mocked Inventor Application + PartDocument for Phase 1B-2a tests."""
    # Physical & Material assets
    steel_phys = MockAsset(
        "phys_steel",
        "Steel Physical",
        int(inv_enums.AssetTypeEnum.kAssetTypePhysicalProperties),
        values=[
            MockAssetValue("structural_Density", 7.85, int(inv_enums.AssetValueTypeEnum.kAssetValueTypeFloat), units="g/cm^3")
        ],
    )
    steel_mat = MockAsset(
        "mat_steel_carbon",
        "Steel, Carbon",
        int(inv_enums.AssetTypeEnum.kAssetTypeMaterial),
        physical_asset=steel_phys,
    )
    al_phys = MockAsset(
        "phys_al6061",
        "Al 6061 Physical",
        int(inv_enums.AssetTypeEnum.kAssetTypePhysicalProperties),
        values=[
            MockAssetValue("structural_Density", 2700.0, int(inv_enums.AssetValueTypeEnum.kAssetValueTypeFloat), units="kg/m^3")
        ],
    )
    al_mat = MockAsset(
        "mat_al6061",
        "Aluminum 6061",
        int(inv_enums.AssetTypeEnum.kAssetTypeMaterial),
        physical_asset=al_phys,
    )
    generic_mat = MockAsset(
        "mat_generic",
        "Generic",
        int(inv_enums.AssetTypeEnum.kAssetTypeMaterial),
        physical_asset=MockAsset(
            "phys_generic",
            "Generic Physical",
            int(inv_enums.AssetTypeEnum.kAssetTypePhysicalProperties),
            values=[
                MockAssetValue("structural_Density", 1.0, int(inv_enums.AssetValueTypeEnum.kAssetValueTypeFloat), units="g/cm^3")
            ],
        ),
    )

    chrome_app = MockAsset(
        "app_chrome",
        "Chrome - Polished",
        int(inv_enums.AssetTypeEnum.kAssetTypeAppearance),
        values=[
            MockAssetValue("generic_diffuse", MockColor(215, 220, 225, 1.0), int(inv_enums.AssetValueTypeEnum.kAssetValueTypeColor)),
            MockAssetValue("generic_glossiness", 0.95, int(inv_enums.AssetValueTypeEnum.kAssetValueTypeFloat)),
        ],
    )
    default_app = MockAsset(
        "app_default",
        "Default",
        int(inv_enums.AssetTypeEnum.kAssetTypeAppearance),
        values=[
            MockAssetValue("generic_diffuse", MockColor(190, 190, 190, 1.0), int(inv_enums.AssetValueTypeEnum.kAssetValueTypeColor)),
        ],
    )

    inv_lib = SimpleNamespace(
        DisplayName="Inventor Material Library",
        InternalName="INV_MAT_LIB",
        FullFileName=r"C:\Users\Public\Documents\Autodesk\Inventor 2021\Design Data\Materials\InventorMaterialLibrary.adsklib",
        IsReadOnly=True,
        MaterialAssets=MockComCollection([steel_mat, al_mat]),
        AppearanceAssets=MockComCollection([chrome_app]),
    )

    # B-Rep faces & bodies
    hole_face = MockCylFace(
        radius_cm=0.5,  # D = 10 mm
        base_cm=(2.0, 3.0, 0.0),  # (20, 30, 0) mm
        axis=(0.0, 0.0, 1.0),
        depth_cm=2.0,  # 20 mm deep
        internal=True,
        edge_count=2,
        feature_name="Hole1",
        transient_key=101,
    )
    boss_face = MockCylFace(
        radius_cm=1.5,  # D = 30 mm
        base_cm=(8.0, 3.0, 0.0),  # (80, 30, 0) mm
        axis=(0.0, 0.0, 1.0),
        depth_cm=1.0,
        internal=False,
        edge_count=2,
        feature_name="Boss1",
        transient_key=102,
        use_normal_evaluator=False,  # Exercise IsParamReversed fallback too!
    )
    slot_face = MockCylFace(
        radius_cm=0.4,  # D = 8 mm
        base_cm=(5.0, 1.0, 0.0),
        axis=(0.0, 0.0, 1.0),
        depth_cm=2.0,
        internal=True,
        edge_count=4,  # >2 edges -> slot arc candidate
        feature_name="Slot1",
        transient_key=103,
    )
    top_face = MockPlanarFace((0.0, 0.0, 1.0), (5.0, 2.5, 2.0), area_cm2=50.0, transient_key=201)
    bottom_face = MockPlanarFace((0.0, 0.0, -1.0), (5.0, 2.5, 0.0), area_cm2=50.0, transient_key=202)

    solid_body = SimpleNamespace(
        Name="Solid1",
        IsSolid=True,
        Visible=True,
        RangeBox=MockBox((0.0, 0.0, 0.0), (10.0, 5.0, 2.0)),  # 100 x 50 x 20 mm
        Faces=MockComCollection([hole_face, boss_face, slot_face, top_face, bottom_face]),
        Edges=MockComCollection([]),
        Volume=100.0,
        Appearance=default_app,
        AppearanceSourceType=int(inv_enums.AppearanceSourceTypeEnum.kPartAppearance),
    )
    surface_body = SimpleNamespace(
        Name="Srf1",
        IsSolid=False,
        Visible=True,
        RangeBox=MockBox((0.0, 0.0, 0.0), (12.0, 6.0, 3.0)),
        Faces=MockComCollection([]),
        Edges=MockComCollection([]),
        Volume=0.0,
    )

    # PropertySets
    summary_ps = MockPropertySet(
        inv_enums.PROPERTY_SET_SUMMARY_NAME,
        inv_enums.PROPERTY_SET_SUMMARY_FMTID,
        {"Title": "", "Author": "", "Revision Number": "0"},
    )
    doc_summary_ps = MockPropertySet(
        inv_enums.PROPERTY_SET_DOC_SUMMARY_NAME,
        inv_enums.PROPERTY_SET_DOC_SUMMARY_FMTID,
        {"Company": "", "Manager": ""},
    )
    design_tracking_ps = MockPropertySet(
        inv_enums.PROPERTY_SET_DESIGN_TRACKING_NAME,
        inv_enums.PROPERTY_SET_DESIGN_TRACKING_FMTID,
        {
            "Part Number": "OLD-001",
            "Description": "",
            "Designer": "",
            "Material": "Generic",
            "Standard": "",
            "Project": "",
            "Checked By": "",
            "Engr Approved By": "",
        },
    )
    user_defined_ps = MockPropertySet(
        inv_enums.PROPERTY_SET_USER_DEFINED_NAME,
        inv_enums.PROPERTY_SET_USER_DEFINED_FMTID,
        {},
    )
    prop_sets = MockComCollection([summary_ps, doc_summary_ps, design_tracking_ps, user_defined_ps])

    # Parameters
    params = MockParameters()
    params.add_model_param(
        "d0",
        10.0,  # 10 cm = 100 mm
        "100 mm",
        units="mm",
        tolerance=MockTolerance(
            tol_type=int(inv_enums.ToleranceTypeEnum.kSymmetricTolerance),
            upper_cm=0.005,  # +0.05 mm
            lower_cm=-0.005,  # -0.05 mm
        ),
    )
    params.UserParameters.AddByExpression("WallThick", "6 mm", int(inv_enums.UnitsTypeEnum.kMillimeterLengthUnits))

    # RepresentationsManager (Major 25) and optional ModelStates (Major >= 26)
    rep_mgr = SimpleNamespace()
    rep_mgr.DesignViewRepresentations = MockRepCollection(rep_mgr, "ActiveDesignViewRepresentation", ["Master", "Default"])
    rep_mgr.LevelOfDetailRepresentations = MockRepCollection(rep_mgr, "ActiveLevelOfDetailRepresentation", ["Master"])

    feat1 = SimpleNamespace(
        Name="Extrusion1",
        Appearance=default_app,
        AppearanceSourceType=int(inv_enums.AppearanceSourceTypeEnum.kPartAppearance),
    )

    comp_def = SimpleNamespace(
        SurfaceBodies=MockComCollection([solid_body, surface_body]),
        MassProperties=MockMassProperties(),
        Parameters=params,
        RepresentationsManager=rep_mgr,
        Features=MockComCollection([feat1]),
        WorkPlanes=MockComCollection([
            SimpleNamespace(Name="YZ Plane"),
            SimpleNamespace(Name="XZ Plane"),
            SimpleNamespace(Name="XY Plane"),
        ]),
    )
    if major >= 26:
        comp_def.ModelStates = MockRepCollection(comp_def, "ActiveModelState", ["Primary"])

    doc = SimpleNamespace(
        DocumentType=int(inv_enums.DocumentTypeEnum.kPartDocumentObject),
        DisplayName="Bracket_Test.ipt",
        FullFileName=r"D:\Antigravity\CAD-CAM-CAE\CAD-Workspace\Inventor\Bracket_Test.ipt",
        ComponentDefinition=comp_def,
        PropertySets=prop_sets,
        ActiveMaterial=generic_mat,
        ActiveAppearance=default_app,
        AppearanceSourceType=int(inv_enums.AppearanceSourceTypeEnum.kPartAppearance),
        MaterialAssets=MockComCollection([generic_mat]),
        AppearanceAssets=MockComCollection([default_app]),
        saved_count=0,
        update_calls=0,
    )
    doc.Assets = MockDocAssets(doc, [generic_mat, default_app])

    def _update2(accept_errors: bool = True) -> bool:
        doc.update_calls += 1
        return True

    def _save() -> None:
        doc.saved_count += 1

    doc.Update2 = _update2
    doc.Save = _save

    measure_tools = SimpleNamespace(
        GetMinimumDistance=lambda e1, e2, inf1=24833, inf2=24833: 2.0,  # 2.0 cm = 20.0 mm
        GetAngle=lambda e1, e2: math.pi / 2.0,  # 90 deg
    )

    app = SimpleNamespace(
        SoftwareVersion=SimpleNamespace(Major=major, Minor=0, DisplayName=f"Inventor {1996 + major}"),
        SilentOperation=False,
        TransactionManager=MockTransactionManager(),
        TransientObjects=MockTransientObjects(),
        TransientGeometry=MockTransientGeometry(),
        MeasureTools=measure_tools,
        AssetLibraries=MockComCollection([inv_lib]),
        ActiveMaterialLibrary=inv_lib,
        ActiveAppearanceLibrary=inv_lib,
        ActiveDocument=doc,
    )
    doc.Parent = app
    return app, doc


# ---------------------------------------------------------------------------
# 1. Extended inv_enums TypeLib Verification Tests
# ---------------------------------------------------------------------------


def test_inv_enums_phase1b2a_constants():
    assert int(inv_enums.MassPropertiesAccuracyEnum.k_High) == 24579
    assert int(inv_enums.MassPropertiesAccuracyEnum.k_VeryHigh) == 24580
    assert int(inv_enums.InferredTypeEnum.kNoInference) == 24833
    assert int(inv_enums.ParameterTypeEnum.kModelParameter) == 11521
    assert int(inv_enums.ParameterTypeEnum.kUserParameter) == 11524
    assert int(inv_enums.ToleranceTypeEnum.kSymmetricTolerance) == 31235
    assert int(inv_enums.AssetTypeEnum.kAssetTypeAppearance) == 99073
    assert int(inv_enums.AssetTypeEnum.kAssetTypeMaterial) == 99074
    assert int(inv_enums.AssetValueTypeEnum.kAssetValueTypeColor) == 99335
    assert int(inv_enums.AppearanceSourceTypeEnum.kOverrideAppearance) == 100609
    assert int(inv_enums.UnitsTypeEnum.kTextUnits) == 11346
    assert int(inv_enums.UnitsTypeEnum.kBooleanUnits) == 11347
    assert inv_enums.PROPERTY_SET_FORMAT_IDS["Design Tracking Properties"] == "{32853F0F-3444-11D1-9E93-0060B03C1CA6}"
    assert inv_enums.PROPERTY_SET_FORMAT_IDS["Inventor User Defined Properties"] == "{D5CDD505-2E9C-101B-9397-08002B2CF9AE}"


# ---------------------------------------------------------------------------
# 2. inv_measure Tests (BoundingBox, MassProperties, Holes, Distance/Angle, Interference)
# ---------------------------------------------------------------------------


def test_measure_bounding_box_cm_to_mm_and_body_counts():
    _app, doc = _make_part_harness()
    bbox = inv_measure.collect_bounding_box(doc)
    assert bbox["errors"] == []
    assert bbox["units"] == "mm"
    assert bbox["solid_body_count"] == 1
    assert bbox["surface_body_count"] == 1
    assert bbox["total_body_count"] == 2
    # Solid1 is 10x5x2 cm -> 100x50x20 mm (surface body excluded from overall solid bbox by default)
    assert bbox["min_mm"] == [0.0, 0.0, 0.0]
    assert bbox["max_mm"] == [100.0, 50.0, 20.0]
    assert bbox["size_x_mm"] == 100.0
    assert bbox["size_y_mm"] == 50.0
    assert bbox["size_z_mm"] == 20.0
    assert bbox["diagonal_mm"] == pytest.approx(math.sqrt(100**2 + 50**2 + 20**2), rel=1e-5)


def test_measure_mass_properties_conversions_and_density_override():
    _app, doc = _make_part_harness()
    mp = inv_measure.collect_mass_properties(doc)
    assert mp["errors"] == []
    assert mp["material"] == "Generic"
    assert mp["material_assigned"] is False
    assert mp["warnings"]  # Generic material must trigger engineering warning

    # Verify Inventor DB units -> MMGS
    assert mp["mass_kg"] == pytest.approx(0.785)
    assert mp["mass_g"] == pytest.approx(785.0)
    assert mp["volume_cm3"] == pytest.approx(100.0)
    assert mp["volume_mm3"] == pytest.approx(100_000.0)
    assert mp["surface_area_cm2"] == pytest.approx(150.0)
    assert mp["surface_area_mm2"] == pytest.approx(15_000.0)
    assert mp["center_of_mass_mm"] == [50.0, 25.0, 10.0]
    assert mp["xyz_moments_of_inertia_kg_cm2"]["Ixx"] == pytest.approx(10.0)
    assert mp["xyz_moments_of_inertia_kg_mm2"]["Ixx"] == pytest.approx(1000.0)
    assert mp["moment_of_inertia_kg_mm2"][0][0] == pytest.approx(1000.0)
    assert mp["principal_moments_of_inertia_kg_mm2"] == [950.0, 2050.0, 3000.0]
    assert mp["radius_of_gyration_mm"] == [12.0, 18.0, 21.0]

    # Non-destructive density override (Aluminum 2700 kg/m^3 on 100 cm^3 = 0.27 kg = 270 g)
    mp_al = inv_measure.collect_mass_properties(doc, density_kg_m3=2700.0)
    assert mp_al["density_overridden"] is True
    assert mp_al["mass_kg"] == pytest.approx(0.27)
    assert mp_al["mass_g"] == pytest.approx(270.0)
    assert mp_al["document_mass_kg"] == pytest.approx(0.785)
    assert doc.ActiveMaterial.DisplayName == "Generic"  # Did not mutate document


def test_inspect_cylindrical_features_holes_vs_bosses_and_validation():
    _app, doc = _make_part_harness()
    info = inv_measure.inspect_cylindrical_features(
        doc,
        expected_holes=[{"id": "H1", "diameter_mm": 10.0, "position_mm": [20.0, 30.0, 10.0]}],
    )
    assert info["ok"] is True
    assert info["hole_count"] == 1
    assert info["boss_count"] == 1
    assert info["slot_arc_count"] == 1

    hole = info["holes"][0]
    assert hole["classification"] == "internal_hole"
    assert hole["classification_method"] == "outward_normal_vs_radial"
    assert hole["diameter_mm"] == pytest.approx(10.0)
    assert hole["radius_mm"] == pytest.approx(5.0)
    assert hole["depth_mm"] == pytest.approx(20.0)
    assert hole["center_mm"] == [20.0, 30.0, 10.0]

    boss = info["bosses"][0]
    assert boss["classification"] == "external_boss"
    assert boss["classification_method"] == "is_param_reversed"
    assert boss["diameter_mm"] == pytest.approx(30.0)

    assert info["position_checks"]["status"] == "pass"
    assert info["position_checks"]["checks"][0]["passed"] is True

    # Out-of-tolerance hole check fails cleanly
    info_fail = inv_measure.inspect_cylindrical_features(
        doc,
        expected_holes=[{"id": "H_MISS", "diameter_mm": 12.0, "position_mm": [20.0, 30.0, 10.0]}],
    )
    assert info_fail["ok"] is False
    assert info_fail["position_checks"]["status"] == "fail"


def test_measure_distance_angle_interference_and_fit():
    app, doc = _make_part_harness()

    # Analytical point-to-point
    d_pt = inv_measure.measure_distance(point_a_mm=[0, 0, 0], point_b_mm=[30, 40, 0])
    assert d_pt["ok"] is True
    assert d_pt["distance_mm"] == pytest.approx(50.0)
    assert d_pt["delta_mm"] == [30.0, 40.0, 0.0]

    # MeasureTools face-to-face (2.0 cm -> 20.0 mm)
    d_mt = inv_measure.measure_distance(
        app,
        doc,
        face_spec_a={"surface_type": "plane", "normal": [0, 0, 1], "signed_normal": True},
        face_spec_b={"surface_type": "plane", "normal": [0, 0, -1], "signed_normal": True},
    )
    assert d_mt["distance_mm"] == pytest.approx(20.0)
    assert d_mt["measurement_source"] == "MeasureTools.GetMinimumDistance"

    # Analytical angle & MeasureTools angle
    a_vec = inv_measure.measure_angle(vector_a=[1, 0, 0], vector_b=[0, 1, 0])
    assert a_vec["angle_deg"] == pytest.approx(90.0)
    a_mt = inv_measure.measure_angle(app, doc, plane_a="XY", plane_b="YZ")
    assert a_mt["angle_deg"] == pytest.approx(90.0)

    # Assembly interference
    occ1 = SimpleNamespace(Name="Plate:1", Suppressed=False)
    occ2 = SimpleNamespace(Name="Pin:1", Suppressed=False)
    clash = SimpleNamespace(
        Volume=0.05,  # 0.05 cm^3 = 50 mm^3 -> minor
        Centroid=MockPoint3d(1.0, 2.0, 3.0),
        OccurrenceOne=occ1,
        OccurrenceTwo=occ2,
    )
    asm_doc = SimpleNamespace(
        DocumentType=int(inv_enums.DocumentTypeEnum.kAssemblyDocumentObject),
        DisplayName="TestAsm.iam",
        Parent=app,
        ComponentDefinition=SimpleNamespace(
            Occurrences=MockComCollection([occ1, occ2]),
            AnalyzeInterference=lambda col: MockComCollection([clash]),
        ),
    )
    interf = inv_measure.inspect_interference(asm_doc, app=app)
    assert interf["status"] == "warn"
    assert interf["interference_count"] == 1
    assert interf["severity"] == "minor"
    assert interf["items"][0]["volume_mm3"] == pytest.approx(50.0)
    assert interf["items"][0]["centroid_mm"] == [10.0, 20.0, 30.0]
    assert interf["manual_review_required"] is True

    # Tolerance fit screening
    fit = inv_measure.check_tolerance_fit(shaft_mm=19.98, hole_mm=20.02, fit="clearance")
    assert fit["fit_satisfied"] is True
    assert fit["clearance_mm"] == pytest.approx(0.04)


# ---------------------------------------------------------------------------
# 3. inv_document_data Tests (iProperties, TCVN, Parameters, Major 25 vs 26 ModelStates)
# ---------------------------------------------------------------------------


def test_iproperties_tcvn_read_write_delete_and_arg_order():
    app, doc = _make_part_harness()

    res = inv_document_data.set_tcvn_metadata(
        doc,
        app=app,
        part_number="STV-2026-001",
        drawing_no="BV-01.02",
        title="Mounting Bracket",
        description="CNC Machined Bracket",
        designer="Nguyen Van A",
        author="Nguyen Van A",
        material="Steel, Carbon",
        general_tolerance="TCVN 2263-1-mK",
        surface_roughness="Ra 3.2",
        standard="TCVN 2263-1",
        revision_number="A",
        project="PRJ-TTCN",
        company="ST-Viet",
        save=True,
    )
    assert res["ok"] is True
    assert res["save_success"] is True
    assert doc.saved_count == 1

    # Verify TypeLib value-first argument order on User Defined Properties Add(PropValue, Name)
    user_ps = doc.PropertySets.Item(inv_enums.PROPERTY_SET_USER_DEFINED_NAME)
    assert ("TCVN 2263-1-mK", "GeneralTolerance") in user_ps.add_calls
    assert ("Ra 3.2", "SurfaceRoughness") in user_ps.add_calls
    assert ("BV-01.02", "DrawingNo") in user_ps.add_calls

    all_props = inv_document_data.read_all_properties(doc)
    assert all_props["ok"] is True
    assert all_props["tcvn_summary"]["Part Number"] == "STV-2026-001"
    assert all_props["tcvn_summary"]["GeneralTolerance"] == "TCVN 2263-1-mK"
    assert all_props["tcvn_summary"]["SurfaceRoughness"] == "Ra 3.2"

    # Typed custom properties (number, double, yes_no, date)
    typed = inv_document_data.set_properties(
        doc,
        {"BatchQty": "50"},
        app=app,
        property_set="custom",
        property_type="number",
    )
    assert typed["ok"] is True
    assert typed["properties"][0]["readback"]["value"] == 50

    dated = inv_document_data.set_properties(
        doc,
        {"ReleaseDate": "2026-11-28"},
        app=app,
        property_set="custom",
        property_type="date",
    )
    assert dated["ok"] is True
    assert dated["properties"][0]["readback"]["value"].startswith("2026-11-28")

    # Delete custom property
    deleted = inv_document_data.delete_property(doc, "BatchQty", app=app)
    assert deleted["ok"] is True
    assert deleted["deleted"] is True
    assert inv_document_data.read_property(doc, "BatchQty")["exists"] is False


def test_parameters_list_create_update_delete_and_units():
    app, doc = _make_part_harness()

    listed = inv_document_data.list_parameters(doc)
    assert listed["ok"] is True
    assert listed["count"] == 2
    by_name = {p["name"]: p for p in listed["parameters"]}
    assert by_name["d0"]["value"] == pytest.approx(100.0)
    assert by_name["d0"]["value_units"] == "mm"
    assert by_name["d0"]["tolerance"]["tolerance_type"] == "symmetric"
    assert by_name["d0"]["tolerance"]["upper"] == pytest.approx(0.05)

    # Create new UserParameter (verifying Name, Expression, UnitsSpecifier order)
    created = inv_document_data.set_parameter(
        doc,
        "HolePitch",
        value=45.0,
        units="mm",
        app=app,
        comment="ISO bolt pitch",
        is_key=True,
        exposed_as_property=True,
    )
    assert created["ok"] is True
    assert created["action"] == "created"
    assert created["after"]["value"] == pytest.approx(45.0)
    assert created["after"]["is_key"] is True
    assert doc.update_calls >= 1
    assert doc.ComponentDefinition.Parameters.UserParameters.add_by_expression_calls[-1] == (
        "HolePitch",
        "45.0 mm",
        int(inv_enums.UnitsTypeEnum.kMillimeterLengthUnits),
    )

    # Update existing ModelParameter via update_dimension_mm parity helper
    upd = inv_document_data.update_dimension_mm(doc, "d0", 125.0, app=app)
    assert upd["ok"] is True
    assert upd["before_mm"] == pytest.approx(100.0)
    assert upd["after_mm"] == pytest.approx(125.0)

    # Refuses deleting a ModelParameter
    with pytest.raises(ValueError, match="Refusing to delete non-user parameter"):
        inv_document_data.delete_parameter(doc, "d0", app=app)

    # Deletes a UserParameter cleanly
    del_res = inv_document_data.delete_parameter(doc, "HolePitch", app=app)
    assert del_res["ok"] is True
    assert del_res["deleted"] is True


def test_configurations_major25_vs_major26_gating():
    # Inventor 2021 (Major 25): no ModelStates API -> safe RepresentationsManager fallback
    app25, doc25 = _make_part_harness(major=25)
    assert not hasattr(doc25.ComponentDefinition, "ModelStates")

    info25 = inv_document_data.inspect_configurations(doc25, app=app25)
    assert info25["ok"] is True
    assert info25["backend"] == "representations_manager"
    assert info25["model_states_supported"] is False
    assert info25["capability_gap"]["status"] == "capability_gap"
    assert info25["capability_gap"]["requested_capability"] == "model_states"
    assert "Master" in info25["design_views"]

    # Explicit model_state request on Major 25 returns structured capability_gap (NEVER crashes)
    gap_create = inv_document_data.create_configuration(doc25, "Machined", app=app25, scope="model_state")
    assert gap_create["ok"] is False
    assert gap_create["status"] == "capability_gap"
    assert gap_create["requested_capability"] == "model_states"

    gap_act = inv_document_data.activate_configuration(doc25, "Primary", app=app25, scope="model_state")
    assert gap_act["ok"] is False
    assert gap_act["status"] == "capability_gap"

    # DesignView fallback creation & activation works on Major 25
    dv_create = inv_document_data.create_configuration(doc25, "InspectionView", app=app25, scope="design_view")
    assert dv_create["ok"] is True
    assert dv_create["backend"] == "design_view"
    assert dv_create["created"] is True
    assert dv_create["activation"]["readback_verified"] is True

    # Inventor 2022+ (Major 26): ModelStates supported natively
    app26, doc26 = _make_part_harness(major=26)
    info26 = inv_document_data.inspect_configurations(doc26, app=app26)
    assert info26["ok"] is True
    assert info26["backend"] == "model_states"
    assert info26["model_states_supported"] is True
    assert info26["capability_gap"] is None

    ms_create = inv_document_data.create_configuration(doc26, "AsCast", app=app26, scope="model_state")
    assert ms_create["ok"] is True
    assert ms_create["backend"] == "model_states"
    assert ms_create["activation"]["after"] == "AsCast"


# ---------------------------------------------------------------------------
# 4. inv_appearance Tests (Libraries, Material Copy + Fallback, Custom RGB + Readback)
# ---------------------------------------------------------------------------


def test_appearance_libraries_and_material_assignment_with_fallback():
    app, doc = _make_part_harness()

    libs = inv_appearance.list_asset_libraries(app, doc=doc, filter_keyword="steel")
    assert libs["ok"] is True
    assert libs["library_count"] == 1
    assert "Steel, Carbon" in libs["libraries"][0]["materials"]

    # Assign material from AssetLibrary (case-insensitive) -> copies to doc + reads density
    mat_res = inv_appearance.set_material(app, doc, "steel, carbon")
    assert mat_res["ok"] is True
    assert mat_res["copied_to_document"] is True
    assert mat_res["assigned_material"] == "Steel, Carbon"
    assert mat_res["density_kg_m3"] == pytest.approx(7850.0)
    assert mat_res["density_g_cm3"] == pytest.approx(7.85)
    assert mat_res["verified"] is True

    # Missing material: graceful warning with suggestions (strict=False), raises when strict=True
    missing = inv_appearance.set_material(app, doc, "Unobtainium 9000", strict=False)
    assert missing["ok"] is False
    assert missing["status"] == "warn"
    assert missing["material_found"] is False
    assert isinstance(missing["suggested_materials"], list)

    with pytest.raises(LookupError):
        inv_appearance.set_material(app, doc, "Unobtainium 9000", strict=True)


def test_appearance_custom_rgb_preset_and_face_assignment_readback():
    app, doc = _make_part_harness()

    # Color normalization checks
    assert inv_appearance.rgb255("#2AA8FF") == (42, 168, 255)
    assert inv_appearance.rgb255("iron_red") == (138, 14, 14)
    assert inv_appearance.rgb255([1.0, 0.5, 0.0]) == (255, 128, 0)

    # Part-level custom RGB (0..255) with transparency and glossiness
    part_res = inv_appearance.set_appearance(
        app,
        doc,
        color=[30, 144, 255],
        target="part",
        transparency=0.2,
        glossiness=0.8,
        display_name="AnodizedCustom",
    )
    assert part_res["ok"] is True
    assert part_res["verified"] is True
    assert part_res["rgb_255"] == [30, 144, 255]
    assert part_res["hex"] == "#1E90FF"
    assert part_res["opacity"] == pytest.approx(0.8)
    assert part_res["glossiness"] == pytest.approx(0.8)

    # Readback via get_appearance
    got = inv_appearance.get_appearance(doc, target="part")
    assert got["ok"] is True
    assert got["rgb_255"] == [30, 144, 255]

    # Face-level assignment via inv_edge_select face_spec
    face_res = inv_appearance.set_face_appearance(
        app,
        doc,
        {"surface_type": "plane", "normal": [0, 0, 1], "signed_normal": True},
        "signal_red",
    )
    assert face_res["ok"] is True
    assert face_res["target"] == "faces"
    assert face_res["target_count"] == 1
    assert face_res["rgb_255"] == [227, 27, 53]

    # Library preset appearance assignment (copies from library)
    preset_res = inv_appearance.set_appearance(
        app,
        doc,
        appearance_name="Chrome - Polished",
        target="body",
        body_index=1,
    )
    assert preset_res["ok"] is True
    assert preset_res["copied_to_document"] is True
    assert preset_res["appearance_name"] == "Chrome - Polished"
    assert preset_res["rgb_255"] == [215, 220, 225]


# ---------------------------------------------------------------------------
# 5. Governance, Policy Classification & MCP Discovery Tests
# ---------------------------------------------------------------------------


PHASE_1B2A_READ_TOOLS = {
    "inv_measure_part",
    "inv_bounding_box",
    "inv_mass_properties",
    "inv_inspect_holes",
    "inv_measure_distance",
    "inv_interference_check",
    "inv_get_properties",
    "inv_list_parameters",
    "inv_list_configurations",
    "inv_get_appearance",
}

PHASE_1B2A_WRITE_TOOLS = {
    "inv_set_properties",
    "inv_set_parameter",
    "inv_manage_configuration",
    "inv_set_material",
    "inv_set_appearance",
}

PHASE_1B2A_DESTRUCTIVE_TOOLS = {
    "inv_delete_property",
    "inv_delete_parameter",
}


def test_policy_zero_unknown_and_exact_phase1b2a_classifications():
    registered = set(mcp_server.registry.names())
    all_new = PHASE_1B2A_READ_TOOLS | PHASE_1B2A_WRITE_TOOLS | PHASE_1B2A_DESTRUCTIVE_TOOLS
    assert all_new.issubset(registered)

    # Assert ZERO UNKNOWN tools across entire registry
    for tool_name in registered:
        eff, _note = policy.classify(tool_name, {})
        assert eff is not policy.Effect.UNKNOWN, f"Tool '{tool_name}' classified as UNKNOWN!"

    for name in PHASE_1B2A_READ_TOOLS:
        assert policy.classify(name, {})[0] is policy.Effect.READ
        assert policy.needs_active_document_identity(name) is False

    for name in PHASE_1B2A_WRITE_TOOLS:
        assert policy.classify(name, {})[0] is policy.Effect.WRITE
        assert policy.needs_active_document_identity(name) is True

    for name in PHASE_1B2A_DESTRUCTIVE_TOOLS:
        assert policy.classify(name, {})[0] is policy.Effect.DESTRUCTIVE
        assert policy.needs_active_document_identity(name) is True


def test_discovery_search_describe_and_tool_gate_guards(tmp_path):
    # Default search mode exposes ONLY the 3 meta-tools
    _srv, exposed = mcp_server.build_server(discovery_mode="search")
    assert exposed == ["inv_search_tools", "inv_describe_tool", "inv_call_tool"]

    tool_gate = gate.ToolGate(
        mcp_server.registry,
        mode="search",
        approval_mode="server",
    )

    # Search finds new metrology, properties, and appearance tools
    search_m = tool_gate.search("mass volume holes", limit=10)
    found_names = {item["name"] for item in search_m["tools"]}
    assert "inv_measure_part" in found_names or "inv_mass_properties" in found_names

    # Describe succeeds for every new tool
    for name in PHASE_1B2A_READ_TOOLS | PHASE_1B2A_WRITE_TOOLS | PHASE_1B2A_DESTRUCTIVE_TOOLS:
        desc = tool_gate.describe(name)
        assert desc["ok"] is True
        assert desc["tool"]["name"] == name
        assert "input_schema" in desc["tool"]

    # Read-only pure analytical inv_measure_distance passes gate without approval
    res = tool_gate.call_tool(
        "inv_measure_distance",
        {"mode": "distance", "point_a_mm": [0, 0, 0], "point_b_mm": [6, 8, 0]},
    )
    assert res["ok"] is True
    assert res["distance_mm"] == pytest.approx(10.0)

    # WRITE / DESTRUCTIVE tools are blocked by server approval gate without an approval ticket
    with pytest.raises(gate.ToolError):
        tool_gate.call_tool("inv_set_material", {"material_name": "Steel, Carbon"})
    with pytest.raises(gate.ToolError):
        tool_gate.call_tool("inv_delete_parameter", {"name": "WallThick"})
