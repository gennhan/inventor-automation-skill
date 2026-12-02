"""Unit tests for Phase 3A Assembly & Sheet Metal parity modules, MCP tools, and fail-closed policy.

All Inventor COM objects are mocked in-memory (no live Inventor session required).
Verifies:
1. Assembly creation/opening, 4x4 Matrix placement (mm/deg -> cm/rad), occurrence management.
2. Deterministic geometry proxy mapping (CreateGeometryProxy) and native constraints
   (Mate, Flush, Insert, Concentric by cylinders, Angle, Tangent, RotateRotate/Gear).
3. AnalyzeInterference collision pairs (cm^3 -> mm^3, centroids, bounding boxes) & BOM
   extraction (Structured multi-level & Parts-Only + workspace-confined CSV export).
4. Sheet Metal creation/conversion (Sheet Metal.ipt preset & DocumentSubType GUID),
   rule configuration (thickness, bend radius, K-factor, relief in mm -> cm), native
   features (Face, Flange, ContourFlange, Cut, Hem, CornerRound, CornerChamfer,
   CornerSeam, Fold, Unfold/Refold), FlatPattern extents & bend table, and DataIO DXF export.
5. Exact MCP tool registration (95 total tools), parameter validation, conditional policy
   effects, and ZERO Effect.UNKNOWN tools across the entire registry.
"""

from __future__ import annotations

import csv
import math
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "scripts"
MCP_DIR = REPO_ROOT / "mcp-server"
for _p in (str(SCRIPTS_DIR), str(MCP_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import inv_assembly  # noqa: E402
import inv_enums  # noqa: E402
import inv_sheet_metal  # noqa: E402
import policy  # noqa: E402
import server  # noqa: E402


# ---------------------------------------------------------------------------
# Lightweight 1-Based COM Mock Primitives
# ---------------------------------------------------------------------------


class MockComCollection:
    """Strict 1-based Autodesk Inventor COM collection mock."""

    def __init__(self, items: list[Any] | None = None) -> None:
        self._items: list[Any] = list(items or [])

    @property
    def Count(self) -> int:
        return len(self._items)

    def Item(self, index: int | str) -> Any:
        if isinstance(index, str):
            for item in self._items:
                if (
                    str(getattr(item, "Name", "") or "") == index
                    or str(getattr(item, "InternalName", "") or "") == index
                ):
                    return item
            raise KeyError(index)
        if index < 1 or index > len(self._items):
            raise IndexError(f"1-based index {index} out of range (Count={len(self._items)})")
        return self._items[index - 1]

    def Add(self, item: Any) -> Any:
        self._items.append(item)
        return item

    def remove(self, item: Any) -> None:
        self._items.remove(item)


class MockPoint:
    def __init__(self, x: float, y: float, z: float = 0.0) -> None:
        self.X = float(x)
        self.Y = float(y)
        self.Z = float(z)


class MockVector:
    def __init__(self, x: float, y: float, z: float = 0.0) -> None:
        self.X = float(x)
        self.Y = float(y)
        self.Z = float(z)


class MockBox:
    def __init__(self, lo_cm: tuple[float, float, float], hi_cm: tuple[float, float, float]) -> None:
        self.MinPoint = MockPoint(*lo_cm)
        self.MaxPoint = MockPoint(*hi_cm)


class MockMatrix:
    def __init__(self) -> None:
        self._cells = [
            1.0, 0.0, 0.0, 0.0,
            0.0, 1.0, 0.0, 0.0,
            0.0, 0.0, 1.0, 0.0,
            0.0, 0.0, 0.0, 1.0,
        ]

    def SetToIdentity(self) -> None:
        self._cells = [
            1.0, 0.0, 0.0, 0.0,
            0.0, 1.0, 0.0, 0.0,
            0.0, 0.0, 1.0, 0.0,
            0.0, 0.0, 0.0, 1.0,
        ]

    def SetTranslation(self, vec: MockVector, reset_rotation: bool = False) -> None:
        if reset_rotation:
            self.SetToIdentity()
        self._cells[3] = float(vec.X)
        self._cells[7] = float(vec.Y)
        self._cells[11] = float(vec.Z)

    def SetCoordinateSystem(self, origin: MockPoint, x: MockVector, y: MockVector, z: MockVector) -> None:
        self._cells = [
            x.X, y.X, z.X, origin.X,
            x.Y, y.Y, z.Y, origin.Y,
            x.Z, y.Z, z.Z, origin.Z,
            0.0, 0.0, 0.0, 1.0,
        ]

    def PutMatrixData(self, cells: list[float]) -> None:
        assert len(cells) == 16
        self._cells = [float(v) for v in cells]

    def GetMatrixData(self) -> list[float]:
        return list(self._cells)

    @property
    def Translation(self) -> MockVector:
        return MockVector(self._cells[3], self._cells[7], self._cells[11])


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


class MockProperty:
    def __init__(self, name: str, value: Any, prop_id: int = 0) -> None:
        self.Name = name
        self.DisplayName = name
        self.Value = value
        self.PropId = prop_id


class MockPropertySet(MockComCollection):
    def __init__(self, name: str, internal_name: str, props: list[MockProperty]) -> None:
        super().__init__(props)
        self.Name = name
        self.DisplayName = name
        self.InternalName = internal_name

    def ItemByPropId(self, prop_id: int) -> MockProperty:
        for p in self._items:
            if p.PropId == prop_id:
                return p
        raise KeyError(prop_id)


def _make_mock_iproperties(
    *,
    part_number: str = "STV-001",
    stock_number: str = "STK-01",
    subject: str = "Shaft",
    description: str = "Drive shaft",
    material: str = "Thép C45 TCVN 1766-75",
) -> MockComCollection:
    summary = MockPropertySet(
        inv_enums.PROPERTY_SET_SUMMARY_NAME,
        inv_enums.PROPERTY_SET_SUMMARY_FMTID,
        [MockProperty("Subject", subject, 3), MockProperty("Title", subject, 2)],
    )
    design = MockPropertySet(
        inv_enums.PROPERTY_SET_DESIGN_TRACKING_NAME,
        inv_enums.PROPERTY_SET_DESIGN_TRACKING_FMTID,
        [
            MockProperty("Part Number", part_number, 5),
            MockProperty("Stock Number", stock_number, 55),
            MockProperty("Description", description, 29),
            MockProperty("Material", material, 20),
        ],
    )
    return MockComCollection([summary, design])


class MockProxy:
    def __init__(self, occ_name: str, native: Any) -> None:
        self.occ_name = occ_name
        self.native = native


class MockParameter:
    def __init__(self, name: str, value: float, expression: str = "") -> None:
        self.Name = name
        self.Value = float(value)
        self.Expression = expression or f"{value * 10.0:g} mm"


def _make_planar_face(normal: tuple[float, float, float], point_cm: tuple[float, float, float], area_cm2: float, tkey: int) -> Any:
    return SimpleNamespace(
        SurfaceType=int(inv_enums.SurfaceTypeEnum.kPlaneSurface),
        IsParamReversed=False,
        TransientKey=tkey,
        PointOnFace=MockPoint(*point_cm),
        Geometry=SimpleNamespace(Normal=MockVector(*normal), RootPoint=MockPoint(*point_cm)),
        Evaluator=SimpleNamespace(
            Area=area_cm2,
            RangeBox=MockBox(point_cm, (point_cm[0] + 1.0, point_cm[1] + 1.0, point_cm[2] + 0.1)),
        ),
        Edges=MockComCollection([]),
        CreatedByFeature=SimpleNamespace(Name="Extrusion1"),
    )


def _make_cylinder_face(radius_cm: float, area_cm2: float, axis: tuple[float, float, float], tkey: int) -> Any:
    return SimpleNamespace(
        SurfaceType=int(inv_enums.SurfaceTypeEnum.kCylinderSurface),
        IsParamReversed=False,
        TransientKey=tkey,
        PointOnFace=MockPoint(radius_cm, 0.0, 0.0),
        Geometry=SimpleNamespace(
            Radius=radius_cm,
            AxisVector=MockVector(*axis),
            BasePoint=MockPoint(0.0, 0.0, 0.0),
        ),
        Evaluator=SimpleNamespace(
            Area=area_cm2,
            RangeBox=MockBox((-radius_cm, -radius_cm, 0.0), (radius_cm, radius_cm, 5.0)),
        ),
        Edges=MockComCollection([]),
        CreatedByFeature=SimpleNamespace(Name="Hole1"),
    )


def _make_circular_edge(radius_cm: float, center_cm: tuple[float, float, float], tkey: int) -> Any:
    p = MockPoint(center_cm[0] + radius_cm, center_cm[1], center_cm[2])
    return SimpleNamespace(
        GeometryType=int(inv_enums.CurveTypeEnum.kCircleCurve),
        TransientKey=tkey,
        StartVertex=SimpleNamespace(Point=p),
        StopVertex=SimpleNamespace(Point=p),
        Geometry=SimpleNamespace(
            Center=MockPoint(*center_cm),
            Radius=radius_cm,
            Normal=MockVector(0.0, 0.0, 1.0),
        ),
        Evaluator=SimpleNamespace(
            GetLengthAtParam=lambda *_a: 2.0 * math.pi * radius_cm,
        ),
        Faces=MockComCollection([]),
    )


def _make_linear_edge(p1_cm: tuple[float, float, float], p2_cm: tuple[float, float, float], tkey: int) -> Any:
    length_cm = math.sqrt(sum((p2_cm[i] - p1_cm[i]) ** 2 for i in range(3)))
    return SimpleNamespace(
        GeometryType=int(inv_enums.CurveTypeEnum.kLineSegmentCurve),
        TransientKey=tkey,
        StartVertex=SimpleNamespace(Point=MockPoint(*p1_cm)),
        StopVertex=SimpleNamespace(Point=MockPoint(*p2_cm)),
        Geometry=SimpleNamespace(
            StartPoint=MockPoint(*p1_cm),
            EndPoint=MockPoint(*p2_cm),
            Direction=MockVector(
                (p2_cm[0] - p1_cm[0]) / max(length_cm, 1e-9),
                (p2_cm[1] - p1_cm[1]) / max(length_cm, 1e-9),
                (p2_cm[2] - p1_cm[2]) / max(length_cm, 1e-9),
            ),
        ),
        Evaluator=SimpleNamespace(GetLengthAtParam=lambda *_a: length_cm),
        Faces=MockComCollection([]),
    )


# ---------------------------------------------------------------------------
# Assembly Mock Harness
# ---------------------------------------------------------------------------


class MockOccurrence:
    def __init__(
        self,
        name: str,
        path: str,
        matrix: MockMatrix,
        parent_collection: MockComCollection,
        *,
        grounded: bool = False,
        cyl_radius_cm: float = 1.0,
        mass_kg: float = 1.25,
        part_number: str = "PN-01",
        stock_number: str = "ST-01",
        subject: str = "Component",
    ) -> None:
        self.Name = name
        self._path = path
        self.Transformation = matrix
        self._parent_col = parent_collection
        self.Grounded = grounded
        self.Suppressed = False
        self.Visible = True
        self.BOMStructure = int(inv_enums.BOMStructureEnum.kNormalBOMStructure)
        self.DefinitionDocumentType = int(inv_enums.DocumentTypeEnum.kPartDocumentObject)
        self.HealthStatus = int(inv_enums.HealthStatusEnum.kUpToDateHealth)
        self.Constraints = MockComCollection([])
        self.SubOccurrences = MockComCollection([])
        self.RangeBox = MockBox((0.0, 0.0, 0.0), (10.0, 5.0, 5.0))
        self.proxy_calls: list[Any] = []
        self.replace_calls: list[tuple[str, bool]] = []

        # Part bodies with planar face, cylinder face, and circular edge
        top_face = _make_planar_face((0.0, 0.0, 1.0), (0.0, 0.0, 5.0), 50.0, 101)
        cyl_face = _make_cylinder_face(cyl_radius_cm, 2.0 * math.pi * cyl_radius_cm * 5.0, (0.0, 0.0, 1.0), 102)
        circ_edge = _make_circular_edge(cyl_radius_cm, (0.0, 0.0, 5.0), 201)
        body = SimpleNamespace(
            Name="Solid1",
            IsSolid=True,
            Visible=True,
            Faces=MockComCollection([top_face, cyl_face]),
            Edges=MockComCollection([circ_edge]),
            ConvexEdges=MockComCollection([]),
            ConcaveEdges=MockComCollection([]),
            RangeBox=self.RangeBox,
        )
        part_doc = SimpleNamespace(
            DocumentType=int(inv_enums.DocumentTypeEnum.kPartDocumentObject),
            DisplayName=Path(path).name,
            FullFileName=path,
            PropertySets=_make_mock_iproperties(
                part_number=part_number,
                stock_number=stock_number,
                subject=subject,
            ),
            ComponentDefinition=None,
        )
        work_planes = MockComCollection(
            [
                SimpleNamespace(Name="YZ Plane"),
                SimpleNamespace(Name="XZ Plane"),
                SimpleNamespace(Name="XY Plane"),
            ]
        )
        work_axes = MockComCollection(
            [
                SimpleNamespace(Name="X Axis"),
                SimpleNamespace(Name="Y Axis"),
                SimpleNamespace(Name="Z Axis"),
            ]
        )
        work_points = MockComCollection([SimpleNamespace(Name="Center Point")])
        self.Definition = SimpleNamespace(
            Document=part_doc,
            SurfaceBodies=MockComCollection([body]),
            WorkPlanes=work_planes,
            WorkAxes=work_axes,
            WorkPoints=work_points,
            MassProperties=SimpleNamespace(Mass=mass_kg, Volume=160.0, Area=250.0),
        )
        part_doc.ComponentDefinition = self.Definition
        self.ReferencedDocumentDescriptor = SimpleNamespace(
            FullDocumentName=path,
            ReferencedDocument=part_doc,
        )

    def CreateGeometryProxy(self, native_entity: Any) -> MockProxy:
        self.proxy_calls.append(native_entity)
        return MockProxy(self.Name, native_entity)

    def Suppress(self, skip_document_save: bool = False) -> None:
        self.Suppressed = True
        self._last_skip_save = skip_document_save

    def Unsuppress(self) -> None:
        self.Suppressed = False

    def Replace(self, file_name: str, replace_all: bool) -> None:
        self.replace_calls.append((file_name, replace_all))
        self._path = file_name
        self.ReferencedDocumentDescriptor.FullDocumentName = file_name

    def Delete(self) -> None:
        self._parent_col.remove(self)

    def SetTransformWithoutConstraints(self, matrix: MockMatrix) -> None:
        self.Transformation = matrix


class MockAssemblyConstraints(MockComCollection):
    def __init__(self) -> None:
        super().__init__([])
        self.calls: list[dict[str, Any]] = []

    def _make_con(
        self,
        name: str,
        obj_type: int,
        e1: Any,
        e2: Any,
        **extras: Any,
    ) -> Any:
        con = SimpleNamespace(
            Name=name,
            Type=obj_type,
            Suppressed=False,
            HealthStatus=int(inv_enums.HealthStatusEnum.kUpToDateHealth),
            EntityOne=e1,
            EntityTwo=e2,
            OccurrenceOne=SimpleNamespace(Name=getattr(e1, "occ_name", "AssemblyRoot")),
            OccurrenceTwo=SimpleNamespace(Name=getattr(e2, "occ_name", "AssemblyRoot")),
            **extras,
        )
        con.Delete = lambda c=con: self.remove(c)
        self.Add(con)
        return con

    def AddMateConstraint(self, e1: Any, e2: Any, offset_cm: float, inf1: int = 24833, inf2: int = 24833) -> Any:
        self.calls.append({"method": "AddMateConstraint", "e1": e1, "e2": e2, "offset_cm": offset_cm, "inf1": inf1, "inf2": inf2})
        return self._make_con(
            f"Mate:{self.Count + 1}",
            int(inv_enums.ObjectTypeEnum.kMateConstraintObject),
            e1,
            e2,
            Offset=MockParameter("d_mate", offset_cm),
        )

    def AddMateConstraint2(self, e1: Any, e2: Any, offset_cm: float, inf1: int = 24833, inf2: int = 24833, sol: int = 115457) -> Any:
        self.calls.append({"method": "AddMateConstraint2", "e1": e1, "e2": e2, "offset_cm": offset_cm, "inf1": inf1, "inf2": inf2, "solution": sol})
        return self._make_con(
            f"Mate:{self.Count + 1}",
            int(inv_enums.ObjectTypeEnum.kMateConstraintObject),
            e1,
            e2,
            Offset=MockParameter("d_mate", offset_cm),
        )

    def AddFlushConstraint(self, e1: Any, e2: Any, offset_cm: float) -> Any:
        self.calls.append({"method": "AddFlushConstraint", "e1": e1, "e2": e2, "offset_cm": offset_cm})
        return self._make_con(
            f"Flush:{self.Count + 1}",
            int(inv_enums.ObjectTypeEnum.kFlushConstraintObject),
            e1,
            e2,
            Offset=MockParameter("d_flush", offset_cm),
        )

    def AddInsertConstraint2(self, e1: Any, e2: Any, axes_opposed: bool, dist_cm: float, lock_rotation: bool = False) -> Any:
        self.calls.append({"method": "AddInsertConstraint2", "e1": e1, "e2": e2, "axes_opposed": axes_opposed, "dist_cm": dist_cm, "lock_rotation": lock_rotation})
        return self._make_con(
            f"Insert:{self.Count + 1}",
            int(inv_enums.ObjectTypeEnum.kInsertConstraintObject),
            e1,
            e2,
            AxesOpposed=axes_opposed,
            Distance=MockParameter("d_ins", dist_cm),
            LockRotation=lock_rotation,
        )

    def AddAngleConstraint(self, e1: Any, e2: Any, angle_rad: float, sol: int = 78593, ref_vec: Any = None) -> Any:
        self.calls.append({"method": "AddAngleConstraint", "e1": e1, "e2": e2, "angle_rad": angle_rad, "solution": sol, "ref_vec": ref_vec})
        return self._make_con(
            f"Angle:{self.Count + 1}",
            int(inv_enums.ObjectTypeEnum.kAngleConstraintObject),
            e1,
            e2,
            Angle=MockParameter("d_ang", angle_rad),
            SolutionType=sol,
        )

    def AddTangentConstraint(self, e1: Any, e2: Any, inside: bool, offset_cm: float) -> Any:
        self.calls.append({"method": "AddTangentConstraint", "e1": e1, "e2": e2, "inside": inside, "offset_cm": offset_cm})
        return self._make_con(
            f"Tangent:{self.Count + 1}",
            int(inv_enums.ObjectTypeEnum.kTangentConstraintObject),
            e1,
            e2,
            InsideTangency=inside,
            Offset=MockParameter("d_tan", offset_cm),
        )

    def AddRotateRotateConstraint(self, e1: Any, e2: Any, ratio: float, forward: bool) -> Any:
        self.calls.append({"method": "AddRotateRotateConstraint", "e1": e1, "e2": e2, "ratio": ratio, "forward": forward})
        return self._make_con(
            f"Gear:{self.Count + 1}",
            int(inv_enums.ObjectTypeEnum.kRotateRotateConstraintObject),
            e1,
            e2,
            Ratio=MockParameter("r_gear", ratio),
        )


def _make_mock_assembly_app(tmp_path: Path) -> tuple[Any, Any]:
    templates_dir = tmp_path / "Templates"
    metric_dir = templates_dir / "Metric"
    metric_dir.mkdir(parents=True, exist_ok=True)
    (metric_dir / "Standard (mm).iam").write_bytes(b"IAM-TPL")
    (metric_dir / "Standard (mm).ipt").write_bytes(b"IPT-TPL")
    (metric_dir / "Sheet Metal (mm).ipt").write_bytes(b"SM-TPL")
    (templates_dir / "Sheet Metal.ipt").write_bytes(b"COMPANY-SM-TPL")

    occs = MockComCollection([])
    constraints = MockAssemblyConstraints()
    add_calls: list[tuple[str, MockMatrix]] = []

    def _add_occ(full_name: str, matrix: MockMatrix) -> MockOccurrence:
        add_calls.append((full_name, matrix))
        idx = occs.Count + 1
        stem = Path(full_name).stem
        occ = MockOccurrence(
            f"{stem}:{idx}",
            full_name,
            matrix,
            occs,
            cyl_radius_cm=1.5 if idx == 1 else 1.5,
            mass_kg=2.0 * idx,
            part_number=f"STV-10{idx}",
            stock_number=f"C45-{idx}",
            subject=f"Part {idx}",
        )
        occs._items.append(occ)
        return occ

    occs.Add = _add_occ  # type: ignore[method-assign]

    # Build Structured & Parts-Only BOMViews
    def _build_bom() -> Any:
        def _make_row(item_no: str, qty: int, occ: MockOccurrence, children: list[Any] | None = None) -> Any:
            return SimpleNamespace(
                ItemNumber=item_no,
                ItemQuantity=qty,
                TotalQuantity=qty,
                BOMStructure=int(inv_enums.BOMStructureEnum.kNormalBOMStructure),
                ComponentDefinitions=MockComCollection([occ.Definition]),
                ChildRows=MockComCollection(children or []),
            )

        class _DynamicBOMView:
            def __init__(self, name: str, view_type: int) -> None:
                self.Name = name
                self.ViewType = view_type

            @property
            def BOMRows(self) -> MockComCollection:
                rows = []
                items = list(occs._items)
                if self.ViewType == int(inv_enums.BOMViewTypeEnum.kStructuredBOMViewType) and len(items) >= 2:
                    child = _make_row("1.1", 2, items[1])
                    rows.append(_make_row("1", 1, items[0], children=[child]))
                else:
                    for i, occ in enumerate(items, start=1):
                        rows.append(_make_row(str(i), i, occ))
                return MockComCollection(rows)

        return SimpleNamespace(
            StructuredViewEnabled=True,
            StructuredViewFirstLevelOnly=False,
            PartsOnlyViewEnabled=True,
            BOMViews=MockComCollection(
                [
                    _DynamicBOMView("Model Data", int(inv_enums.BOMViewTypeEnum.kModelDataBOMViewType)),
                    _DynamicBOMView("Structured", int(inv_enums.BOMViewTypeEnum.kStructuredBOMViewType)),
                    _DynamicBOMView("Parts Only", int(inv_enums.BOMViewTypeEnum.kPartsOnlyBOMViewType)),
                ]
            ),
        )

    bom_obj = _build_bom()

    def _analyze_interference(occ_col: MockComCollection) -> MockComCollection:
        if occ_col.Count < 2:
            return MockComCollection([])
        occ1 = occ_col.Item(1)
        occ2 = occ_col.Item(2)
        clash = SimpleNamespace(
            Volume=0.25,  # 0.25 cm^3 = 250.0 mm^3
            Centroid=MockPoint(1.0, 2.0, 3.0),  # (10, 20, 30) mm
            OccurrenceOne=occ1,
            OccurrenceTwo=occ2,
            InterferenceBody=SimpleNamespace(RangeBox=MockBox((0.5, 1.5, 2.5), (1.5, 2.5, 3.5))),
        )
        return MockComCollection([clash])

    comp_def = SimpleNamespace(
        Occurrences=occs,
        Constraints=constraints,
        BOM=bom_obj,
        RangeBox=MockBox((0.0, 0.0, 0.0), (20.0, 15.0, 10.0)),
        SurfaceBodies=MockComCollection([]),
        WorkPlanes=MockComCollection(
            [
                SimpleNamespace(Name="YZ Plane"),
                SimpleNamespace(Name="XZ Plane"),
                SimpleNamespace(Name="XY Plane"),
            ]
        ),
        WorkAxes=MockComCollection(
            [
                SimpleNamespace(Name="X Axis"),
                SimpleNamespace(Name="Y Axis"),
                SimpleNamespace(Name="Z Axis"),
            ]
        ),
        WorkPoints=MockComCollection([SimpleNamespace(Name="Center Point")]),
        MassProperties=SimpleNamespace(
            Mass=6.0,
            Volume=800.0,
            Area=1200.0,
            CenterOfMass=MockPoint(5.0, 4.0, 3.0),
            Accuracy=int(inv_enums.MassPropertiesAccuracyEnum.k_High),
            XYZMomentsOfInertia=lambda: (10.0, 20.0, 30.0, 0.0, 0.0, 0.0),
            PrincipalMomentsOfInertia=lambda: (10.0, 20.0, 30.0),
            RadiusOfGyration=lambda: (2.0, 3.0, 4.0),
        ),
        AnalyzeInterference=_analyze_interference,
        _add_calls=add_calls,
    )

    asm_doc = SimpleNamespace(
        DocumentType=int(inv_enums.DocumentTypeEnum.kAssemblyDocumentObject),
        DisplayName="Gearbox.iam",
        FullFileName=str(tmp_path / "Gearbox.iam"),
        Dirty=False,
        UnitsOfMeasure=SimpleNamespace(
            LengthUnits=int(inv_enums.UnitsTypeEnum.kMillimeterLengthUnits),
            AngleUnits=int(inv_enums.UnitsTypeEnum.kDegreeAngleUnits),
            MassUnits=int(inv_enums.UnitsTypeEnum.kKilogramMassUnits),
        ),
        ComponentDefinition=comp_def,
        Update2=lambda accept=True: True,
        PropertySets=_make_mock_iproperties(part_number="ASM-00", subject="Gearbox"),
        AllReferencedDocuments=MockComCollection([]),
    )

    txn_mgr = MockTransactionManager()
    docs_col = MockComCollection([asm_doc])

    def _docs_add(doc_type: int, template: str, visible: bool = True) -> Any:
        asm_doc._created_from_template = template
        asm_doc._created_visible = visible
        asm_doc.DocumentType = doc_type
        return asm_doc

    def _docs_open(full_name: str, open_visible: bool = True) -> Any:
        asm_doc.FullFileName = full_name
        asm_doc.DisplayName = Path(full_name).name
        asm_doc._opened_visible = open_visible
        return asm_doc

    docs_col.Add = _docs_add  # type: ignore[method-assign]
    docs_col.Open = _docs_open  # type: ignore[method-assign]

    app = SimpleNamespace(
        SilentOperation=False,
        ActiveDocument=asm_doc,
        Documents=docs_col,
        TransactionManager=txn_mgr,
        FileOptions=SimpleNamespace(TemplatesPath=str(templates_dir)),
        SoftwareVersion=SimpleNamespace(Major=25, Minor=0, DisplayName="Autodesk Inventor 2021"),
        TransientGeometry=SimpleNamespace(
            CreateMatrix=lambda: MockMatrix(),
            CreatePoint=lambda x, y, z: MockPoint(x, y, z),
            CreatePoint2d=lambda x, y: MockPoint(x, y, 0.0),
            CreateVector=lambda x, y, z: MockVector(x, y, z),
        ),
        TransientObjects=SimpleNamespace(
            CreateObjectCollection=lambda: MockComCollection([]),
            CreateEdgeCollection=lambda: MockComCollection([]),
            CreateFaceCollection=lambda: MockComCollection([]),
        ),
    )
    asm_doc.Parent = app
    return app, asm_doc


# ---------------------------------------------------------------------------
# Sheet Metal Mock Harness
# ---------------------------------------------------------------------------


def _make_mock_sheet_metal_app(tmp_path: Path, *, start_as_sheet_metal: bool = True) -> tuple[Any, Any]:
    templates_dir = tmp_path / "Templates"
    metric_dir = templates_dir / "Metric"
    metric_dir.mkdir(parents=True, exist_ok=True)
    (templates_dir / "Sheet Metal.ipt").write_bytes(b"COMPANY-SM-TPL")
    (metric_dir / "Sheet Metal (mm).ipt").write_bytes(b"METRIC-SM-TPL")

    unfold_method = SimpleNamespace(
        Name="Default_KFactor",
        UnfoldMethodType=int(inv_enums.UnfoldMethodTypeEnum.kLinearUnfoldMethod),
        kFactor="0.44",
    )

    class MockStyle:
        def __init__(self, name: str) -> None:
            self.Name = name
            self.Thickness = "2 mm"
            self.BendRadius = "2 mm"
            self.BendReliefShape = int(inv_enums.BendReliefShapeEnum.kStraightBendReliefShape)
            self.BendReliefWidth = "1 mm"
            self.BendReliefDepth = "1 mm"
            self.MinimumRemnant = "4 mm"
            self.GapSize = "0.5 mm"
            self.CornerReliefShape = int(inv_enums.CornerReliefShapeEnum.kRoundCornerReliefShape)
            self.CornerReliefSize = "2 mm"
            self.UnfoldMethod = unfold_method
            self.activated = False

        def Activate(self) -> None:
            self.activated = True
            sm_def.ActiveSheetMetalStyle = self

        def Copy(self, new_name: str) -> "MockStyle":
            copied = MockStyle(new_name)
            styles_col.Add(copied)
            return copied

    default_style = MockStyle("Default_mm")
    styles_col = MockComCollection([default_style])

    all_features = MockComCollection([])
    feature_log: list[dict[str, Any]] = []

    def _record_feat(name: str, obj_type: int, extra: dict[str, Any]) -> Any:
        feat = SimpleNamespace(
            Name=name,
            Type=obj_type,
            Suppressed=False,
            HealthStatus=int(inv_enums.HealthStatusEnum.kUpToDateHealth),
            **extra,
        )
        all_features.Add(feat)
        feature_log.append({"name": name, "type": obj_type, **extra})
        return feat

    class MockFaceFeatures:
        def CreateFaceFeatureDefinition(self, profile: Any) -> Any:
            return SimpleNamespace(Profile=profile, Direction=int(inv_enums.PartFeatureExtentDirectionEnum.kPositiveExtentDirection))

        def Add(self, defn: Any) -> Any:
            return _record_feat("Face1", int(inv_enums.ObjectTypeEnum.kFaceFeatureObject), {"definition": defn})

    class MockFlangeFeatures:
        def CreateFlangeDefinition(self, edges: Any, angle_rad: float, dist_cm: float) -> Any:
            d = SimpleNamespace(
                Edges=edges,
                FlangeAngle=angle_rad,
                Distance=dist_cm,
                BendPosition=int(inv_enums.BendPositionEnum.kBendPositionInsideBendFace),
                ApplyAutoMitering=True,
                BendRadius=None,
                height_extent=None,
                centered_width_cm=None,
            )
            d.SetDistanceHeightExtent = lambda dist, direction, datum: setattr(d, "height_extent", (dist, direction, datum))
            d.SetCenteredDefaultWidthExtent = lambda w: setattr(d, "centered_width_cm", w)
            return d

        def Add(self, defn: Any) -> Any:
            return _record_feat("Flange1", int(inv_enums.ObjectTypeEnum.kFlangeFeatureObject), {"definition": defn})

    class MockContourFlangeFeatures:
        def CreateContourFlangeDefinition(self, path: Any, edges: Any = None) -> Any:
            d = SimpleNamespace(Path=path, Edges=edges, BendRadius=None, distance_extent=None)
            d.SetDistanceExtent = lambda dist, direction: setattr(d, "distance_extent", (dist, direction))
            return d

        def Add(self, defn: Any) -> Any:
            return _record_feat("ContourFlange1", int(inv_enums.ObjectTypeEnum.kContourFlangeFeatureObject), {"definition": defn})

    class MockCutFeatures:
        def CreateCutDefinition(self, profile: Any) -> Any:
            d = SimpleNamespace(Profile=profile, CutNormalToFlat=True, extent=None)
            d.SetDistanceExtent = lambda dist, direction: setattr(d, "extent", ("distance", dist, direction))
            d.SetThroughAllExtent = lambda direction: setattr(d, "extent", ("through_all", direction))
            d.SetToNextExtent = lambda direction: setattr(d, "extent", ("to_next", direction))
            d.SetCutAcrossBendsExtent = lambda dist: setattr(d, "extent", ("across_bends", dist))
            return d

        def Add(self, defn: Any) -> Any:
            return _record_feat("Cut1", int(inv_enums.ObjectTypeEnum.kCutFeatureObject), {"definition": defn})

    class MockHemFeatures:
        def CreateHemDefinition(self, edges: Any) -> Any:
            d = SimpleNamespace(Edges=edges, IsOnEdgeSide=True, hem_params=None)
            d.SetSingleHemType = lambda gap, length: setattr(d, "hem_params", ("single", gap, length))
            d.SetDoubleHemType = lambda gap, length: setattr(d, "hem_params", ("double", gap, length))
            d.SetTeardropHemType = lambda rad, ang: setattr(d, "hem_params", ("teardrop", rad, ang))
            d.SetRolledHemType = lambda rad, ang: setattr(d, "hem_params", ("rolled", rad, ang))
            return d

        def Add(self, defn: Any) -> Any:
            return _record_feat("Hem1", int(inv_enums.ObjectTypeEnum.kHemFeatureObject), {"definition": defn})

    class MockCornerRoundFeatures:
        def CreateCornerRoundDefinition(self, edges: Any, radius_cm: float) -> Any:
            return SimpleNamespace(Edges=edges, Radius=radius_cm)

        def Add(self, defn: Any) -> Any:
            return _record_feat("CornerRound1", int(inv_enums.ObjectTypeEnum.kCornerRoundFeatureObject), {"definition": defn})

    class MockCornerChamferFeatures:
        def CreateCornerChamferDefinition(self, edges: Any, dist_cm: float) -> Any:
            return SimpleNamespace(Edges=edges, Distance=dist_cm)

        def Add(self, defn: Any) -> Any:
            return _record_feat("CornerChamfer1", int(inv_enums.ObjectTypeEnum.kCornerChamferFeatureObject), {"definition": defn})

    class MockCornerFeatures:
        def CreateCornerDefinition(self, edges: Any, ripped: bool) -> Any:
            return SimpleNamespace(Edges=edges, IsRippedCorner=ripped, GapWidth=0.0, CornerType=0, PercentOverlap=0.0)

        def Add(self, defn: Any) -> Any:
            return _record_feat("CornerSeam1", int(inv_enums.ObjectTypeEnum.kCornerFeatureObject), {"definition": defn})

    class MockFoldFeatures:
        def CreateFoldDefinition(self, line: Any, angle_rad: float) -> Any:
            return SimpleNamespace(BendLine=line, BendAngle=angle_rad, BendLocation=0, IsPositiveBendDirection=True, IsPositiveBendSide=True, BendRadius=None)

        def Add(self, defn: Any) -> Any:
            return _record_feat("Fold1", int(inv_enums.ObjectTypeEnum.kFoldFeatureObject), {"definition": defn})

    class MockUnfoldFeatures:
        def Add(self, face: Any, bends: Any = None) -> Any:
            return _record_feat("Unfold1", int(inv_enums.ObjectTypeEnum.kUnfoldFeatureObject), {"face": face, "bends": bends})

    class MockRefoldFeatures:
        def Add(self, face: Any, bends: Any = None) -> Any:
            return _record_feat("Refold1", int(inv_enums.ObjectTypeEnum.kRefoldFeatureObject), {"face": face, "bends": bends})

    class MockSheetMetalFeatures(MockComCollection):
        def __init__(self) -> None:
            super().__init__([])
            self._items = all_features._items
            self.FaceFeatures = MockFaceFeatures()
            self.FlangeFeatures = MockFlangeFeatures()
            self.ContourFlangeFeatures = MockContourFlangeFeatures()
            self.CutFeatures = MockCutFeatures()
            self.HemFeatures = MockHemFeatures()
            self.CornerRoundFeatures = MockCornerRoundFeatures()
            self.CornerChamferFeatures = MockCornerChamferFeatures()
            self.CornerFeatures = MockCornerFeatures()
            self.FoldFeatures = MockFoldFeatures()
            self.UnfoldFeatures = MockUnfoldFeatures()
            self.RefoldFeatures = MockRefoldFeatures()

        def CreatePath(self, entity: Any) -> Any:
            return SimpleNamespace(FirstEntity=entity)

    sketches_col = MockComCollection([])

    def _add_sketch(planar_entity: Any) -> Any:
        lines = MockComCollection([])
        circles = MockComCollection([])
        arcs = MockComCollection([])
        sk_idx = sketches_col.Count + 1

        def _add_line(p1: MockPoint, p2: MockPoint) -> Any:
            ln = SimpleNamespace(StartSketchPoint=SimpleNamespace(Geometry=p1), EndSketchPoint=SimpleNamespace(Geometry=p2))
            lines.Add(ln)
            return ln

        def _add_rect_centered(c: MockPoint, corner: MockPoint) -> Any:
            l1 = _add_line(c, corner)
            return MockComCollection([l1])

        def _add_circle(c: MockPoint, r: float) -> Any:
            ci = SimpleNamespace(CenterSketchPoint=SimpleNamespace(Geometry=c), Radius=r)
            circles.Add(ci)
            return ci

        lines.AddByTwoPoints = _add_line  # type: ignore[attr-defined]
        lines.AddAsTwoPointCenteredRectangle = _add_rect_centered  # type: ignore[attr-defined]
        circles.AddByCenterRadius = _add_circle  # type: ignore[attr-defined]

        sk = SimpleNamespace(
            Name=f"Sketch{sk_idx}",
            PlanarEntity=planar_entity,
            ConstraintStatus=int(inv_enums.ConstraintStatusEnum.kFullyConstrainedConstraintStatus),
            HealthStatus=int(inv_enums.HealthStatusEnum.kUpToDateHealth),
            SketchLines=lines,
            SketchCircles=circles,
            SketchArcs=arcs,
            SketchPoints=MockComCollection([]),
            SketchSplines=MockComCollection([]),
            SketchEllipses=MockComCollection([]),
            SketchEntities=MockComCollection([]),
            GeometricConstraints=MockComCollection([]),
            DimensionConstraints=MockComCollection([]),
            Profiles=SimpleNamespace(
                AddForSolid=lambda: SimpleNamespace(Count=1),
                AddForSurface=lambda: SimpleNamespace(Count=1),
            ),
        )
        sketches_col._items.append(sk)
        return sk

    sketches_col.Add = _add_sketch  # type: ignore[method-assign]

    # Body with planar top face & straight flange edges (in cm)
    top_face = _make_planar_face((0.0, 0.0, 1.0), (0.0, 0.0, 0.2), 100.0, 501)
    edge1 = _make_linear_edge((0.0, 0.0, 0.2), (10.0, 0.0, 0.2), 601)
    edge2 = _make_linear_edge((10.0, 0.0, 0.2), (10.0, 5.0, 0.2), 602)
    body = SimpleNamespace(
        Name="SheetMetalSolid1",
        IsSolid=True,
        Visible=True,
        Faces=MockComCollection([top_face]),
        Edges=MockComCollection([edge1, edge2]),
        ConvexEdges=MockComCollection([edge1, edge2]),
        ConcaveEdges=MockComCollection([]),
        RangeBox=MockBox((0.0, 0.0, 0.0), (10.0, 5.0, 0.2)),
    )

    dxf_write_log: list[tuple[str, str]] = []

    def _write_data_to_file(fmt: str, fname: str) -> None:
        dxf_write_log.append((fmt, fname))
        Path(fname).write_text("0\nSECTION\n2\nENTITIES\n0\nENDSEC\n0\nEOF\n", encoding="utf-8")

    bend_top = SimpleNamespace(
        InternalName="Bend1_Top",
        IsDirectionUp=True,
        Angle=math.radians(90.0),
        InnerRadius=0.15,  # 1.5 mm
        IsOnBottomFace=False,
        kFactor=0.42,
    )
    bend_bottom = SimpleNamespace(
        InternalName="Bend1_Bottom",
        IsDirectionUp=True,
        Angle=math.radians(90.0),
        InnerRadius=0.15,
        IsOnBottomFace=True,
        kFactor=0.42,
    )
    flat_pattern_obj = SimpleNamespace(
        Length=14.25,  # 142.5 mm
        Width=6.5,     # 65.0 mm
        RangeBox=MockBox((0.0, 0.0, 0.0), (14.25, 6.5, 0.2)),
        TopFace=SimpleNamespace(Evaluator=SimpleNamespace(Area=90.5)),  # 9050 mm^2
        FlatBendResults=MockComCollection([bend_top, bend_bottom]),
        DataIO=SimpleNamespace(WriteDataToFile=_write_data_to_file),
        exit_called=False,
    )
    flat_pattern_obj.ExitEdit = lambda: setattr(flat_pattern_obj, "exit_called", True)

    sm_def = SimpleNamespace(
        Type=int(inv_enums.ObjectTypeEnum.kSheetMetalComponentDefinitionObject),
        ActiveSheetMetalStyle=default_style,
        SheetMetalStyles=styles_col,
        UnfoldMethod=unfold_method,
        UseSheetMetalStyleThickness=True,
        Thickness=MockParameter("Thickness", 0.2, "2 mm"),
        BendRadius=MockParameter("BendRadius", 0.2, "2 mm"),
        BendReliefWidth=MockParameter("BendReliefWidth", 0.1, "1 mm"),
        BendReliefDepth=MockParameter("BendReliefDepth", 0.1, "1 mm"),
        MinimumRemnant=MockParameter("MinimumRemnant", 0.4, "4 mm"),
        GapSize=MockParameter("GapSize", 0.05, "0.5 mm"),
        HasFlatPattern=False,
        FlatPattern=None,
        Features=MockSheetMetalFeatures(),
        Sketches=sketches_col,
        SurfaceBodies=MockComCollection([body]),
        WorkPlanes=MockComCollection(
            [
                SimpleNamespace(Name="YZ Plane"),
                SimpleNamespace(Name="XZ Plane"),
                SimpleNamespace(Name="XY Plane"),
            ]
        ),
        WorkAxes=MockComCollection(
            [
                SimpleNamespace(Name="X Axis"),
                SimpleNamespace(Name="Y Axis"),
                SimpleNamespace(Name="Z Axis"),
            ]
        ),
        _feature_log=feature_log,
        _dxf_log=dxf_write_log,
    )

    def _unfold() -> None:
        sm_def.HasFlatPattern = True
        sm_def.FlatPattern = flat_pattern_obj

    sm_def.Unfold = _unfold
    sm_def.Unfold2 = lambda _face: _unfold()

    class MockPartDoc:
        def __init__(self) -> None:
            self.DocumentType = int(inv_enums.DocumentTypeEnum.kPartDocumentObject)
            self.DisplayName = "Bracket_SM.ipt"
            self.FullFileName = str(tmp_path / "Bracket_SM.ipt")
            self._subtype = (
                inv_enums.SHEET_METAL_SUBTYPE_GUID
                if start_as_sheet_metal
                else inv_enums.MODELING_PART_SUBTYPE_GUID
            )
            self.UnitsOfMeasure = SimpleNamespace(
                LengthUnits=int(inv_enums.UnitsTypeEnum.kMillimeterLengthUnits),
                AngleUnits=int(inv_enums.UnitsTypeEnum.kDegreeAngleUnits),
                MassUnits=int(inv_enums.UnitsTypeEnum.kKilogramMassUnits),
            )
            self.ComponentDefinition = (
                sm_def
                if start_as_sheet_metal
                else SimpleNamespace(
                    Type=0,
                    SurfaceBodies=MockComCollection([body]),
                    Features=MockComCollection([]),
                )
            )

        @property
        def SubType(self) -> str:
            return self._subtype

        @SubType.setter
        def SubType(self, val: str) -> None:
            self._subtype = val
            if val.upper() == inv_enums.SHEET_METAL_SUBTYPE_GUID.upper():
                self.ComponentDefinition = sm_def

        @property
        def DocumentSubType(self) -> Any:
            return SimpleNamespace(DocumentSubTypeID=self._subtype)

        def Update2(self, accept: bool = True) -> bool:
            return True

    part_doc = MockPartDoc()
    txn_mgr = MockTransactionManager()
    docs_col = MockComCollection([part_doc])

    def _docs_add(doc_type: int, template: str, visible: bool = True) -> Any:
        part_doc._created_from_template = template
        return part_doc

    docs_col.Add = _docs_add  # type: ignore[method-assign]

    app = SimpleNamespace(
        SilentOperation=False,
        ActiveDocument=part_doc,
        Documents=docs_col,
        TransactionManager=txn_mgr,
        FileOptions=SimpleNamespace(TemplatesPath=str(templates_dir)),
        SoftwareVersion=SimpleNamespace(Major=25, Minor=0, DisplayName="Autodesk Inventor 2021"),
        TransientGeometry=SimpleNamespace(
            CreatePoint2d=lambda x, y: MockPoint(x, y, 0.0),
            CreatePoint=lambda x, y, z: MockPoint(x, y, z),
            CreateVector=lambda x, y, z: MockVector(x, y, z),
        ),
        TransientObjects=SimpleNamespace(
            CreateObjectCollection=lambda: MockComCollection([]),
            CreateEdgeCollection=lambda: MockComCollection([]),
            CreateFaceCollection=lambda: MockComCollection([]),
        ),
    )
    return app, part_doc


# ---------------------------------------------------------------------------
# 1. Assembly Tests: Creation, Placement (mm -> cm), Occurrence Ops
# ---------------------------------------------------------------------------


def test_assembly_create_open_and_place_component_mm_to_cm(tmp_path: Path) -> None:
    app, _asm = _make_mock_assembly_app(tmp_path)
    part_a = tmp_path / "Housing.ipt"
    part_b = tmp_path / "Shaft.ipt"
    part_a.write_bytes(b"IPT-A")
    part_b.write_bytes(b"IPT-B")

    asm_doc, meta = inv_assembly.new_metric_assembly(app)
    assert meta["ok"] is True
    assert meta["document_type"] == "Assembly"
    assert meta["template_path"].endswith("Standard (mm).iam")
    assert meta["units"]["confirmed"] is True

    # Place Housing at (100 mm, 25 mm, -10 mm) with 90 deg Z-rotation and grounded=True
    occ_a, res_a = inv_assembly.add_component(
        app,
        asm_doc,
        part_a,
        x_mm=100.0,
        y_mm=25.0,
        z_mm=-10.0,
        rz_deg=90.0,
        grounded=True,
    )
    assert res_a["ok"] is True
    assert occ_a.Grounded is True
    # Verify internal Matrix stored cm (10.0, 2.5, -1.0) and rotation cos/sin(90 deg)
    cells = occ_a.Transformation.GetMatrixData()
    assert cells[3] == pytest.approx(10.0)
    assert cells[7] == pytest.approx(2.5)
    assert cells[11] == pytest.approx(-1.0)
    assert cells[0] == pytest.approx(0.0, abs=1e-9)
    assert cells[1] == pytest.approx(-1.0, abs=1e-9)
    assert cells[4] == pytest.approx(1.0, abs=1e-9)
    assert res_a["component"]["translation_mm"] == [100.0, 25.0, -10.0]

    # Place Shaft and test ground/suppress/replace/delete lifecycle
    occ_b, res_b = inv_assembly.add_component(app, asm_doc, part_b, x_mm=50.0)
    assert res_b["ok"] is True
    assert len(inv_assembly.get_components(asm_doc)) == 2

    g_res = inv_assembly.set_component_grounded(app, asm_doc, "Shaft", grounded=True)
    assert g_res["ok"] is True and g_res["grounded"] is True

    sup_res = inv_assembly.suppress_component(app, asm_doc, "Shaft")
    assert sup_res["ok"] is True and sup_res["suppressed"] is True

    unsup_res = inv_assembly.unsuppress_component(app, asm_doc, "Shaft")
    assert unsup_res["ok"] is True and unsup_res["suppressed"] is False

    part_b2 = tmp_path / "Shaft_Rev2.ipt"
    part_b2.write_bytes(b"IPT-B2")
    rep_res = inv_assembly.replace_component(app, asm_doc, "Shaft", part_b2, replace_all=True)
    assert rep_res["ok"] is True
    assert occ_b.replace_calls[-1] == (str(part_b2.resolve()), True)

    tr_res = inv_assembly.set_component_transform(app, asm_doc, "Shaft", x_mm=120.0, y_mm=30.0, z_mm=0.0)
    assert tr_res["ok"] is True
    assert tr_res["component"]["translation_mm"] == [120.0, 30.0, 0.0]

    del_res = inv_assembly.delete_component(app, asm_doc, "Shaft")
    assert del_res["ok"] is True
    assert del_res["occurrence_count_after"] == 1

    # Open existing assembly
    iam_file = tmp_path / "Existing.iam"
    iam_file.write_bytes(b"IAM")
    _opened, open_meta = inv_assembly.open_assembly(app, iam_file)
    assert open_meta["ok"] is True
    assert open_meta["display_name"] == "Existing.iam"


# ---------------------------------------------------------------------------
# 2. Assembly Constraints via CreateGeometryProxy (Mate, Flush, Insert, Concentric, Angle, Tangent, Gear)
# ---------------------------------------------------------------------------


def test_assembly_constraints_geometry_proxy_and_units(tmp_path: Path) -> None:
    app, asm_doc = _make_mock_assembly_app(tmp_path)
    p1 = tmp_path / "Base.ipt"
    p2 = tmp_path / "Pin.ipt"
    p1.write_bytes(b"1")
    p2.write_bytes(b"2")

    occ1, _ = inv_assembly.add_component(app, asm_doc, p1, grounded=True)
    occ2, _ = inv_assembly.add_component(app, asm_doc, p2, x_mm=40.0)

    # 1. Mate constraint between WorkPlanes with 15 mm offset -> 1.5 cm
    _c1, r1 = inv_assembly.add_mate_constraint(
        app, asm_doc, "Base", "XY", "Pin", "XY", offset_mm=15.0, solution_type="opposed", name="Mate_Base_Pin"
    )
    assert r1["ok"] is True
    assert r1["constraint_name"] == "Mate_Base_Pin"
    assert len(occ1.proxy_calls) == 1
    assert len(occ2.proxy_calls) == 1
    call1 = asm_doc.ComponentDefinition.Constraints.calls[-1]
    assert call1["method"] == "AddMateConstraint2"
    assert call1["offset_cm"] == pytest.approx(1.5)
    assert isinstance(call1["e1"], MockProxy) and isinstance(call1["e2"], MockProxy)

    # 2. Flush constraint between planar B-Rep faces resolved via face_spec (5 mm -> 0.5 cm)
    _c2, r2 = inv_assembly.add_flush_constraint(
        app,
        asm_doc,
        "Base",
        {"kind": "face", "face_spec": {"surface_type": "plane"}},
        "Pin",
        {"kind": "face", "face_spec": {"surface_type": "plane"}},
        offset_mm=5.0,
    )
    assert r2["ok"] is True
    call2 = asm_doc.ComponentDefinition.Constraints.calls[-1]
    assert call2["method"] == "AddFlushConstraint"
    assert call2["offset_cm"] == pytest.approx(0.5)

    # 3. Insert constraint between circular edges with axial distance 10 mm -> 1.0 cm and LockRotation=True
    _c3, r3 = inv_assembly.add_insert_constraint(
        app,
        asm_doc,
        "Base",
        {"kind": "edge", "edge_spec": {"circular": True}},
        "Pin",
        {"kind": "edge", "edge_spec": {"circular": True}},
        distance_mm=10.0,
        axes_opposed=True,
        lock_rotation=True,
    )
    assert r3["ok"] is True
    call3 = asm_doc.ComponentDefinition.Constraints.calls[-1]
    assert call3["method"] == "AddInsertConstraint2"
    assert call3["dist_cm"] == pytest.approx(1.0)
    assert call3["lock_rotation"] is True

    # 4. Concentric mate by largest matching cylinders (radius 15 mm -> matches 1.5 cm mock cylinder)
    _c4, r4 = inv_assembly.add_concentric_mate_by_cylinders(
        app, asm_doc, "Base", "Pin", radius_a_min_mm=10.0, radius_a_max_mm=20.0
    )
    assert r4["ok"] is True
    assert r4["concentric_by_cylinders"] is True
    call4 = asm_doc.ComponentDefinition.Constraints.calls[-1]
    assert call4["inf1"] == int(inv_enums.InferredTypeEnum.kInferredLine)
    assert call4["inf2"] == int(inv_enums.InferredTypeEnum.kInferredLine)

    # 5. Angle constraint (45 deg -> pi/4 rad)
    _c5, r5 = inv_assembly.add_angle_constraint(
        app, asm_doc, "Base", "XZ", "Pin", "XZ", angle_deg=45.0, solution_type="directed"
    )
    assert r5["ok"] is True
    call5 = asm_doc.ComponentDefinition.Constraints.calls[-1]
    assert call5["method"] == "AddAngleConstraint"
    assert call5["angle_rad"] == pytest.approx(math.radians(45.0))

    # 6. Tangent constraint (2 mm -> 0.2 cm)
    _c6, r6 = inv_assembly.add_tangent_constraint(
        app, asm_doc, "Base", {"kind": "cylinder"}, "Pin", {"kind": "face", "face_spec": {"surface_type": "plane"}},
        inside_tangency=True, offset_mm=2.0,
    )
    assert r6["ok"] is True
    call6 = asm_doc.ComponentDefinition.Constraints.calls[-1]
    assert call6["method"] == "AddTangentConstraint"
    assert call6["inside"] is True
    assert call6["offset_cm"] == pytest.approx(0.2)

    # 7. Gear (RotateRotate) constraint
    _c7, r7 = inv_assembly.add_gear_constraint(
        app, asm_doc, "Base", {"kind": "cylinder"}, "Pin", {"kind": "cylinder"}, ratio=2.5, forward_direction=False
    )
    assert r7["ok"] is True
    call7 = asm_doc.ComponentDefinition.Constraints.calls[-1]
    assert call7["method"] == "AddRotateRotateConstraint"
    assert call7["ratio"] == pytest.approx(2.5)

    # Inspect & delete constraints
    inspected = inv_assembly.inspect_constraints(asm_doc)
    assert inspected["ok"] is True
    assert inspected["constraint_count"] == 7
    assert inspected["healthy_count"] == 7

    del_c = inv_assembly.delete_constraint(app, asm_doc, "Mate_Base_Pin")
    assert del_c["ok"] is True
    assert inv_assembly.inspect_constraints(asm_doc)["constraint_count"] == 6


# ---------------------------------------------------------------------------
# 3. Assembly Interference (AnalyzeInterference) & BOM Extraction (Structured / Parts-Only)
# ---------------------------------------------------------------------------


def test_assembly_interference_and_bom_extraction(tmp_path: Path) -> None:
    app, asm_doc = _make_mock_assembly_app(tmp_path)
    p1 = tmp_path / "Frame.ipt"
    p2 = tmp_path / "Cover.ipt"
    p1.write_bytes(b"1")
    p2.write_bytes(b"2")
    inv_assembly.add_component(app, asm_doc, p1, grounded=True)
    inv_assembly.add_component(app, asm_doc, p2, x_mm=5.0)

    # Interference verification: 0.25 cm^3 -> 250 mm^3, centroid (10, 20, 30) mm, bounding boxes
    interf = inv_assembly.check_interference(app, asm_doc)
    assert interf["ok"] is True
    assert interf["status"] == "warn"
    assert interf["manual_review_required"] is True
    assert interf["interference_count"] == 1
    assert interf["max_volume_mm3"] == pytest.approx(250.0)
    assert interf["severity"] == "major"
    item = interf["items"][0]
    assert item["centroid_mm"] == [10.0, 20.0, 30.0]
    assert item["bounding_box_mm"]["min_mm"] == [5.0, 15.0, 25.0]
    assert item["bounding_box_mm"]["max_mm"] == [15.0, 25.0, 35.0]
    assert item["occurrence_one_bbox_mm"] is not None
    assert item["occurrence_two_bbox_mm"] is not None

    # Structured BOM extraction (multi-level) + CSV export strictly inside workspace
    csv_out = tmp_path / "bom_structured.csv"
    bom_struct = inv_assembly.extract_assembly_bom(
        asm_doc,
        view_type="structured",
        include_mass=True,
        csv_output_path=csv_out,
        workspace_root=tmp_path,
    )
    assert bom_struct["ok"] is True
    assert bom_struct["view_type"] == "structured"
    assert bom_struct["row_count"] == 2
    assert bom_struct["rows"][0]["item_number"] == "1"
    assert bom_struct["rows"][0]["part_number"] == "STV-101"
    assert bom_struct["rows"][0]["stock_number"] == "C45-1"
    assert bom_struct["rows"][0]["unit_mass_kg"] == pytest.approx(2.0)
    assert bom_struct["rows"][1]["item_number"] == "1.1"
    assert bom_struct["rows"][1]["depth"] == 1
    assert bom_struct["csv"]["produced_this_run"] is True
    assert len(bom_struct["csv"]["sha256"]) == 64
    with csv_out.open("r", encoding="utf-8-sig") as f:
        csv_rows = list(csv.DictReader(f))
    assert len(csv_rows) == 2

    # Parts-Only BOM extraction
    bom_parts = inv_assembly.extract_assembly_bom(asm_doc, view_type="parts_only")
    assert bom_parts["ok"] is True
    assert bom_parts["view_type"] == "parts_only"
    assert bom_parts["row_count"] == 2
    assert bom_parts["quantity_total"] == 3  # 1 + 2

    # Assembly mass & bounding box summary
    mb = inv_assembly.get_assembly_mass_and_bbox(asm_doc)
    assert mb["ok"] is True
    assert mb["mass_properties"]["mass_kg"] == pytest.approx(6.0)
    assert mb["bounding_box"]["size_mm"] == [200.0, 150.0, 100.0]


# ---------------------------------------------------------------------------
# 4. Sheet Metal Creation, Conversion, Rule Setup (mm -> cm), Features, FlatPattern & DXF
# ---------------------------------------------------------------------------


def test_sheet_metal_create_convert_and_rule_config(tmp_path: Path) -> None:
    # Rule validation rejects invalid inputs before COM
    with pytest.raises(ValueError):
        inv_sheet_metal.SheetMetalRuleSpec(thickness_mm=0.0, bend_radius_mm=1.0).validate()
    with pytest.raises(ValueError):
        inv_sheet_metal.SheetMetalRuleSpec(thickness_mm=2.0, bend_radius_mm=-0.5).validate()
    with pytest.raises(ValueError):
        inv_sheet_metal.SheetMetalRuleSpec(thickness_mm=2.0, bend_radius_mm=1.0, k_factor=1.2).validate()

    # Convert standard modeling part -> Sheet Metal via SubType GUID
    app_std, std_doc = _make_mock_sheet_metal_app(tmp_path, start_as_sheet_metal=False)
    assert inv_sheet_metal.is_sheet_metal_document(std_doc) is False
    conv = inv_sheet_metal.convert_to_sheet_metal(app_std, std_doc)
    assert conv["ok"] is True
    assert conv["converted"] is True
    assert conv["subtype_id"] == inv_enums.SHEET_METAL_SUBTYPE_GUID

    # Create new Sheet Metal part via Sheet Metal.ipt preset & configure rule
    app, sm_doc = _make_mock_sheet_metal_app(tmp_path, start_as_sheet_metal=True)
    doc, meta = inv_sheet_metal.new_sheet_metal_part(
        app,
        thickness_mm=3.0,
        bend_radius_mm=2.5,
        k_factor=0.38,
        bend_relief_shape="round",
    )
    assert meta["ok"] is True
    assert meta["sheet_metal"] is True
    assert Path(meta["template_path"]).name == "Sheet Metal.ipt"
    assert meta["rule"]["thickness_mm"] == pytest.approx(3.0)
    assert meta["rule"]["bend_radius_mm"] == pytest.approx(2.5)
    assert meta["rule"]["k_factor"] == pytest.approx(0.38)
    assert meta["rule"]["bend_relief_shape"] == "round"
    # Verify internal Parameter.Value converted mm -> cm (3.0 mm -> 0.3 cm, 2.5 mm -> 0.25 cm)
    assert doc.ComponentDefinition.Thickness.Value == pytest.approx(0.3)
    assert doc.ComponentDefinition.BendRadius.Value == pytest.approx(0.25)

    # Configure relief width/depth & copy style
    cfg = inv_sheet_metal.configure_sheet_metal_rule(
        app,
        doc,
        bend_relief_width_mm=1.5,
        bend_relief_depth_mm=2.0,
        corner_relief_shape="square",
        corner_relief_size_mm=3.0,
        style_name="STV_3mm_SUS304",
        copy_to_new_style=True,
    )
    assert cfg["ok"] is True
    assert cfg["rule"]["style_name"] == "STV_3mm_SUS304"
    assert cfg["rule"]["bend_relief_width_mm"] == pytest.approx(1.5)
    assert cfg["rule"]["bend_relief_depth_mm"] == pytest.approx(2.0)
    assert cfg["rule"]["corner_relief_shape"] == "square"
    assert doc.ComponentDefinition.BendReliefWidth.Value == pytest.approx(0.15)


def test_sheet_metal_features_flat_pattern_and_dxf_export(tmp_path: Path) -> None:
    app, sm_doc = _make_mock_sheet_metal_app(tmp_path, start_as_sheet_metal=True)
    sm_def = sm_doc.ComponentDefinition

    # 1. Base Face (100 x 50 mm rectangle)
    _f1, r1 = inv_sheet_metal.create_base_face(
        app, sm_doc, plane="XY", shape="rectangle", width_mm=100.0, height_mm=50.0, thickness_mm=2.0
    )
    assert r1["ok"] is True
    assert r1["feature_type"] == "sheet_metal_face"

    # 2. Edge Flange (25 mm height -> 2.5 cm, 90 deg -> pi/2 rad, R=1.5 mm -> 0.15 cm)
    _f2, r2 = inv_sheet_metal.add_edge_flange(
        app,
        sm_doc,
        edge_spec={"axis": "x"},
        distance_mm=25.0,
        angle_deg=90.0,
        bend_position="outside_base_face",
        bend_radius_mm=1.5,
        width_type="centered",
        width_mm=40.0,
    )
    assert r2["ok"] is True
    flange_defn = sm_def._feature_log[-1]["definition"]
    assert flange_defn.Distance == pytest.approx(2.5)
    assert flange_defn.FlangeAngle == pytest.approx(math.radians(90.0))
    assert flange_defn.BendRadius == pytest.approx(0.15)
    assert flange_defn.centered_width_cm == pytest.approx(4.0)
    assert flange_defn.BendPosition == int(inv_enums.BendPositionEnum.kBendPositionOutsideBaseFace)

    # 3. Contour Flange (open polyline -> distance 60 mm -> 6.0 cm)
    _f3, r3 = inv_sheet_metal.add_contour_flange(
        app, sm_doc, points_mm=[(0.0, 0.0), (50.0, 0.0), (50.0, 30.0)], distance_mm=60.0
    )
    assert r3["ok"] is True
    cf_defn = sm_def._feature_log[-1]["definition"]
    assert cf_defn.distance_extent[0] == pytest.approx(6.0)

    # 4. Normal Sheet Metal Cut across thickness (2 mm -> 0.2 cm)
    _f4, r4 = inv_sheet_metal.add_sheet_metal_cut(
        app, sm_doc, shape="circle", radius_mm=5.0, extent_type="thickness", cut_normal_to_flat=True
    )
    assert r4["ok"] is True
    cut_defn = sm_def._feature_log[-1]["definition"]
    assert cut_defn.extent[0] == "distance"
    assert cut_defn.extent[1] == pytest.approx(0.2)
    assert cut_defn.CutNormalToFlat is True

    # 5. Hem, Corner Round, Corner Chamfer, Corner Seam, Unfold/Refold
    _f5, r5 = inv_sheet_metal.add_hem(app, sm_doc, edge_spec={"axis": "x"}, hem_type="single", gap_mm=0.5, length_mm=8.0)
    assert r5["ok"] is True
    assert sm_def._feature_log[-1]["definition"].hem_params == ("single", pytest.approx(0.05), pytest.approx(0.8))

    _f6, r6 = inv_sheet_metal.add_corner_round(app, sm_doc, edge_spec={"axis": "y"}, radius_mm=3.0)
    assert r6["ok"] is True
    assert sm_def._feature_log[-1]["definition"].Radius == pytest.approx(0.3)

    _f7, r7 = inv_sheet_metal.add_corner_chamfer(app, sm_doc, edge_spec={"axis": "y"}, distance_mm=2.0)
    assert r7["ok"] is True
    assert sm_def._feature_log[-1]["definition"].Distance == pytest.approx(0.2)

    _f8, r8 = inv_sheet_metal.add_corner_seam(app, sm_doc, edge_spec={"axis": "x"}, gap_width_mm=0.4, corner_type="no_overlap")
    assert r8["ok"] is True
    assert sm_def._feature_log[-1]["definition"].GapWidth == pytest.approx(0.04)

    _f9, r9 = inv_sheet_metal.unfold_bends(app, sm_doc, stationary_face_spec={"surface_type": "plane"})
    assert r9["ok"] is True and r9["feature_type"] == "unfold"
    _f10, r10 = inv_sheet_metal.refold_bends(app, sm_doc, stationary_face_spec={"surface_type": "plane"})
    assert r10["ok"] is True and r10["feature_type"] == "refold"

    # 6. Flat Pattern Generation (extents cm -> mm, bend table rad -> deg, top-face dedup)
    fp = inv_sheet_metal.generate_flat_pattern(app, sm_doc)
    assert fp["ok"] is True
    assert fp["created_now"] is True
    assert fp["flat_length_mm"] == pytest.approx(142.5)
    assert fp["flat_width_mm"] == pytest.approx(65.0)
    assert fp["flat_area_mm2"] == pytest.approx(9050.0)
    assert fp["bend_count"] == 1
    assert fp["total_bend_result_entries"] == 2
    assert fp["bend_table"][0]["angle_deg"] == pytest.approx(90.0)
    assert fp["bend_table"][0]["inner_radius_mm"] == pytest.approx(1.5)
    assert fp["bend_table"][0]["k_factor"] == pytest.approx(0.42)
    assert sm_def.FlatPattern.exit_called is True

    # 7. Flat Pattern DXF Export via DataIO.WriteDataToFile + workspace boundary guard
    dxf_out = tmp_path / "flat_patterns" / "bracket_flat.dxf"
    dxf = inv_sheet_metal.export_flat_pattern_dxf(
        app,
        sm_doc,
        dxf_out,
        acad_version="2018",
        include_bend_lines=True,
        include_tangent_lines=False,
        spline_tolerance_mm=0.01,
        workspace_root=tmp_path,
    )
    assert dxf["ok"] is True
    assert Path(dxf["output_path"]).is_file()
    assert len(dxf["sha256"]) == 64
    spec_str = dxf["data_io_format"]
    assert "FLAT PATTERN DXF?AcadVersion=2018" in spec_str
    assert "OuterProfileLayer=IV_OUTER_PROFILE" in spec_str
    assert "SplineTolerance=0.001" in spec_str  # 0.01 mm -> 0.001 cm
    assert "IV_TANGENT" in spec_str

    # Reject DXF output outside workspace root
    with pytest.raises(ValueError, match="outside the allowed CAD workspace"):
        inv_sheet_metal.export_flat_pattern_dxf(
            app, sm_doc, tmp_path.parent / "escaped.dxf", workspace_root=tmp_path
        )

    # 8. Sheet Metal evidence audit (1:1 parity with sw_sheet_metal.sheet_metal_evidence)
    ev = inv_sheet_metal.sheet_metal_evidence(sm_doc)
    assert ev["ok"] is True
    assert ev["is_sheet_metal"] is True
    assert ev["has_base_face"] is True
    assert ev["has_sheet_metal_feature"] is True
    assert ev["has_flat_pattern"] is True
    assert ev["all_solid_bodies_are_sheet_metal"] is True
    assert ev["flat_pattern"]["bend_count"] == 1


# ---------------------------------------------------------------------------
# 5. MCP Registry, Handler Wiring & Zero UNKNOWN Policy Enforcement
# ---------------------------------------------------------------------------


def test_phase3a_mcp_registry_handlers_and_zero_unknown_policy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    reg = server.build_registry()
    registered = set(reg.names())

    expected_phase3a = {
        "inv_open_document",
        "inv_create_assembly",
        "inv_add_component",
        "inv_list_components",
        "inv_manage_component",
        "inv_add_constraint",
        "inv_inspect_constraints",
        "inv_extract_assembly_bom",
        "inv_create_sheet_metal",
        "inv_configure_sheet_metal_rule",
        "inv_add_sheet_metal_face",
        "inv_add_sheet_metal_flange",
        "inv_add_sheet_metal_cut",
        "inv_generate_flat_pattern",
        "inv_export_flat_pattern_dxf",
        "inv_inspect_sheet_metal",
    }
    assert expected_phase3a <= registered
    assert len(registered) >= 95

    # Assert ZERO UNKNOWN tools across the ENTIRE MCP registry (fail-closed policy)
    unknown_tools = [
        name for name in sorted(registered) if policy.classify(name)[0] is policy.Effect.UNKNOWN
    ]
    assert unknown_tools == [], f"Unclassified tools found in policy.py: {unknown_tools}"

    # Verify read/write/destructive & conditional classifications
    assert policy.classify("inv_list_components", {})[0] is policy.Effect.READ
    assert policy.classify("inv_inspect_constraints", {})[0] is policy.Effect.READ
    assert policy.classify("inv_inspect_sheet_metal", {})[0] is policy.Effect.READ
    assert policy.classify("inv_extract_assembly_bom", {})[0] is policy.Effect.READ
    assert policy.classify("inv_extract_assembly_bom", {"csv_output_path": "bom.csv"})[0] is policy.Effect.WRITE
    assert policy.classify("inv_manage_component", {"action": "ground"})[0] is policy.Effect.WRITE
    assert policy.classify("inv_manage_component", {"action": "delete"})[0] is policy.Effect.DESTRUCTIVE
    assert policy.classify("inv_add_component", {})[0] is policy.Effect.WRITE
    assert policy.classify("inv_add_constraint", {})[0] is policy.Effect.WRITE
    assert policy.classify("inv_export_flat_pattern_dxf", {"output_path": "a.dxf"})[0] is policy.Effect.WRITE

    # Smoke-test MCP handlers with mocked Inventor connection
    asm_app, _asm_doc = _make_mock_assembly_app(tmp_path)
    p1 = tmp_path / "CompA.ipt"
    p1.write_bytes(b"IPT")
    monkeypatch.setattr(server, "connect_inventor", lambda allow_launch=False: asm_app)

    res_add = server.inv_add_component(path=str(p1), x_mm=20.0, grounded=True)
    assert res_add["ok"] is True
    res_list = server.inv_list_components()
    assert res_list["ok"] is True and res_list["component_count"] == 1
    res_bom = server.inv_extract_assembly_bom(view_type="parts_only")
    assert res_bom["ok"] is True and res_bom["row_count"] == 1

    sm_app, _sm_doc = _make_mock_sheet_metal_app(tmp_path, start_as_sheet_metal=True)
    monkeypatch.setattr(server, "connect_inventor", lambda allow_launch=False: sm_app)
    monkeypatch.setattr(server, "default_workspace_root", lambda: tmp_path)

    res_sm_rule = server.inv_configure_sheet_metal_rule(thickness_mm=2.5, bend_radius_mm=2.0, k_factor=0.4)
    assert res_sm_rule["ok"] is True and res_sm_rule["rule"]["thickness_mm"] == pytest.approx(2.5)
    res_fp = server.inv_generate_flat_pattern()
    assert res_fp["ok"] is True and res_fp["flat_length_mm"] == pytest.approx(142.5)
    res_dxf = server.inv_export_flat_pattern_dxf(output_path=str(tmp_path / "sm.dxf"))
    assert res_dxf["ok"] is True and Path(res_dxf["output_path"]).is_file()
    res_ev = server.inv_inspect_sheet_metal()
    assert res_ev["ok"] is True and res_ev["is_sheet_metal"] is True
