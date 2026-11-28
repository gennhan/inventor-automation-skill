"""Phase 1B-2b unit tests for inv_export, inv_review, inv_build_from_spec,
extended inv_enums (Translator CLSIDs & Camera/View enums), DFM inventor_brep
integration, and MCP fail-closed policy/discovery/artifact wiring.

All Autodesk Inventor COM interactions are strictly mocked (1-based indexing,
internal cm/rad/kg database units) so tests run deterministically offline.
"""

from __future__ import annotations

import hashlib
import json
import struct
import sys
import zlib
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

import artifact_access  # noqa: E402
import dfm_review  # noqa: E402
import gate  # noqa: E402
import inv_build_from_spec  # noqa: E402
import inv_enums  # noqa: E402
import inv_export  # noqa: E402
import inv_review  # noqa: E402
import policy  # noqa: E402
import server as mcp_server  # noqa: E402


# ---------------------------------------------------------------------------
# Pure-Python PNG Writer (Produces Real Valid Non-Blank / Blank PNGs)
# ---------------------------------------------------------------------------


def _png_chunk(chunk_type: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", crc)


def _write_test_png(path: Path, width: int = 800, height: int = 600, *, blank: bool = False) -> None:
    """Write a standards-compliant 8-bit RGB PNG (shaded model rectangle or solid white blank)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)

    raw_rows = bytearray()
    bg_row = b"\x00" + (b"\xf0\xf4\xf8" * width)
    if blank:
        for _ in range(height):
            raw_rows.extend(bg_row)
    else:
        # Draw a shaded metallic block in the center of the viewport
        x0, x1 = width // 4, (3 * width) // 4
        y0, y1 = height // 4, (3 * height) // 4
        for y in range(height):
            if y0 <= y < y1:
                shade = 60 + ((y - y0) * 120) // max(y1 - y0, 1)
                block_px = bytes((shade, shade + 10, min(255, shade + 25)))
                row = (
                    b"\x00"
                    + (b"\xf0\xf4\xf8" * x0)
                    + (block_px * (x1 - x0))
                    + (b"\xf0\xf4\xf8" * (width - x1))
                )
                raw_rows.extend(row)
            else:
                raw_rows.extend(bg_row)

    compressed = zlib.compress(bytes(raw_rows), level=1)
    png_bytes = (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", compressed)
        + _png_chunk(b"IEND", b"")
    )
    path.write_bytes(png_bytes)


# ---------------------------------------------------------------------------
# Strict 1-Based Mock Inventor COM Harness for Phase 1B-2b
# ---------------------------------------------------------------------------


class MockComCollection:
    """Strict 1-based Inventor COM collection supporting Item(1..Count) and string keys."""

    def __init__(self, items: list[Any] | None = None) -> None:
        self._items: list[Any] = list(items or [])

    @property
    def Count(self) -> int:
        return len(self._items)

    def Item(self, index: int | str) -> Any:
        if isinstance(index, str):
            for item in self._items:
                if (
                    getattr(item, "Name", None) == index
                    or getattr(item, "DisplayName", None) == index
                    or getattr(item, "InternalName", None) == index
                ):
                    return item
            raise KeyError(f"Item '{index}' not found")
        if index < 1 or index > len(self._items):
            raise IndexError(f"1-based COM index out of range: {index}")
        return self._items[index - 1]

    def Add(self, item: Any) -> Any:
        self._items.append(item)
        return item


class MockNameValueMap:
    def __init__(self) -> None:
        self.Value: dict[str, Any] = {}

    def Add(self, name: str, value: Any) -> None:
        self.Value[str(name)] = value

    @property
    def Count(self) -> int:
        return len(self.Value)


class MockTranslatorAddIn:
    """Mock Autodesk Inventor TranslatorAddIn honoring HasSaveCopyAsOptions & SaveCopyAs."""

    def __init__(
        self,
        clsid: str,
        display_name: str,
        *,
        activated: bool = True,
        has_options: bool = True,
        payload_prefix: bytes = b"CAD-EXPORT-DATA:",
        write_file: bool = True,
    ) -> None:
        self.ClassIdString = clsid
        self.DisplayName = display_name
        self.Activated = activated
        self.AddInType = int(inv_enums.ApplicationAddInTypeEnum.kTranslationApplicationAddIn)
        self.has_options = has_options
        self.payload_prefix = payload_prefix
        self.write_file = write_file
        self.activate_calls = 0
        self.save_calls: list[dict[str, Any]] = []

    def Activate(self) -> None:
        self.activate_calls += 1
        self.Activated = True

    def HasSaveCopyAsOptions(self, doc: Any, context: Any, options: Any) -> bool:
        return self.has_options

    def SaveCopyAs(self, doc: Any, context: Any, options: Any, data_medium: Any) -> None:
        out_path = Path(data_medium.FileName)
        opts_copy = dict(getattr(options, "Value", {}))
        self.save_calls.append(
            {
                "doc": doc,
                "context_type": context.Type,
                "options": opts_copy,
                "file_name": str(out_path),
            }
        )
        if self.write_file:
            out_path.parent.mkdir(parents=True, exist_ok=True)
            content = self.payload_prefix + json.dumps(opts_copy, sort_keys=True).encode("utf-8") + b"\n"
            out_path.write_bytes(content)


class MockApplicationAddIns(MockComCollection):
    def ItemById(self, clsid: str) -> Any:
        target = clsid.strip().lower()
        for item in self._items:
            if str(getattr(item, "ClassIdString", "")).strip().lower() == target:
                return item
        raise KeyError(f"AddIn CLSID not found: {clsid}")


class MockCamera:
    def __init__(self) -> None:
        self.ViewOrientationType = int(inv_enums.ViewOrientationTypeEnum.kIsoTopRightViewOrientation)
        self.history: list[tuple[str, Any]] = []

    def Fit(self) -> None:
        self.history.append(("Fit", self.ViewOrientationType))

    def ApplyWithoutTransition(self) -> None:
        self.history.append(("ApplyWithoutTransition", self.ViewOrientationType))


class MockView:
    def __init__(self, *, blank_pngs: bool = False) -> None:
        self.Camera = MockCamera()
        self.DisplayMode = int(inv_enums.DisplayModeEnum.kShadedWithEdgesRendering)
        self.blank_pngs = blank_pngs
        self.saved_bitmaps: list[dict[str, Any]] = []
        self.update_count = 0

    def Update(self) -> None:
        self.update_count += 1

    def SaveAsBitmap(self, full_file_name: str, width: int, height: int) -> None:
        target = Path(full_file_name)
        _write_test_png(target, width=width, height=height, blank=self.blank_pngs)
        self.saved_bitmaps.append(
            {
                "path": str(target),
                "width": width,
                "height": height,
                "orientation": self.Camera.ViewOrientationType,
            }
        )


class MockSelectSet:
    def __init__(self) -> None:
        self.clear_calls = 0

    def Clear(self) -> None:
        self.clear_calls += 1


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


class MockProperty:
    def __init__(self, prop_set: Any, name: str, value: Any) -> None:
        self._set = prop_set
        self.Name = name
        self.DisplayName = name
        self.Value = value
        self.Expression = str(value)


class MockPropertySet(MockComCollection):
    def __init__(self, name: str, internal_name: str, initial: dict[str, Any] | None = None) -> None:
        super().__init__()
        self.Name = name
        self.DisplayName = name
        self.InternalName = internal_name
        for k, v in (initial or {}).items():
            super().Add(MockProperty(self, k, v))

    def Add(self, prop_value: Any, name: Any = None, prop_id: Any = None) -> MockProperty:
        prop = MockProperty(self, str(name), prop_value)
        super().Add(prop)
        return prop


class MockTransientObjects:
    def CreateTranslationContext(self) -> Any:
        return SimpleNamespace(Type=0)

    def CreateNameValueMap(self) -> MockNameValueMap:
        return MockNameValueMap()

    def CreateDataMedium(self) -> Any:
        return SimpleNamespace(FileName="")

    def CreateObjectCollection(self) -> MockComCollection:
        return MockComCollection()

    def CreateEdgeCollection(self) -> MockComCollection:
        return MockComCollection()

    def CreateFaceCollection(self) -> MockComCollection:
        return MockComCollection()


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


def _make_cylinder_face(
    center_mm: tuple[float, float, float],
    diameter_mm: float,
    depth_mm: float,
    *,
    internal: bool = True,
    edge_count: int = 2,
    feature_name: str = "Hole1",
    transient_key: int = 1001,
) -> Any:
    radius_cm = (diameter_mm / 2.0) / 10.0
    cx, cy, cz = center_mm[0] / 10.0, center_mm[1] / 10.0, center_mm[2] / 10.0
    half_h = (depth_mm / 2.0) / 10.0
    area_cm2 = 3.141592653589793 * (diameter_mm / 10.0) * (depth_mm / 10.0)

    # Point on cylinder wall at +X from center
    pt_on_face = MockPoint3d(cx + radius_cm, cy, cz)
    # Inward normal (-1, 0, 0) for internal hole; outward (+1, 0, 0) for external boss
    nx = -1.0 if internal else 1.0

    class MockEvaluator:
        Area = area_cm2

        def GetNormalAtPoint(self, _pt: Any) -> Any:
            return (nx, 0.0, 0.0)

    edges = MockComCollection([SimpleNamespace(TransientKey=i) for i in range(1, edge_count + 1)])
    return SimpleNamespace(
        SurfaceType=int(inv_enums.SurfaceTypeEnum.kCylinderSurface),
        Geometry=SimpleNamespace(
            BasePoint=MockPoint3d(cx, cy, cz),
            AxisVector=MockVector3d(0.0, 0.0, 1.0),
            Radius=radius_cm,
        ),
        PointOnFace=pt_on_face,
        Evaluator=MockEvaluator(),
        IsParamReversed=internal,
        Edges=edges,
        CreatedByFeature=SimpleNamespace(Name=feature_name),
        TransientKey=transient_key,
        RangeBox=MockBox(
            (cx - radius_cm, cy - radius_cm, cz - half_h),
            (cx + radius_cm, cy + radius_cm, cz + half_h),
        ),
    )


def _make_mock_part_doc(
    full_file_name: str | Path = "",
    *,
    display_name: str = "Bracket.ipt",
    size_mm: tuple[float, float, float] = (100.0, 60.0, 10.0),
    mass_kg: float = 0.45,
    features: list[Any] | None = None,
    cylindrical_faces: list[Any] | None = None,
    sick_nodes: int = 0,
    comatose_nodes: int = 0,
    update_ok: bool = True,
    solid_body_count: int = 1,
    sheet_metal: bool = False,
) -> Any:
    sx, sy, sz = size_mm[0] / 10.0, size_mm[1] / 10.0, size_mm[2] / 10.0
    bodies: list[Any] = []
    for idx in range(solid_body_count):
        bodies.append(
            SimpleNamespace(
                Name=f"Solid{idx + 1}",
                IsSolid=True,
                Visible=True,
                RangeBox=MockBox((0.0, 0.0, 0.0), (sx, sy, sz)),
                Faces=MockComCollection(list(cylindrical_faces or [])),
                Edges=MockComCollection([]),
            )
        )

    vol_cm3 = sx * sy * sz
    area_cm2 = 2.0 * (sx * sy + sy * sz + sz * sx)
    mass_props = SimpleNamespace(
        Accuracy=int(inv_enums.MassPropertiesAccuracyEnum.k_High),
        Mass=mass_kg,
        Volume=vol_cm3,
        Area=area_cm2,
        CenterOfMass=MockPoint3d(sx / 2.0, sy / 2.0, sz / 2.0),
        MassOverridden=False,
        VolumeOverridden=False,
        XYZMomentsOfInertia=lambda: (1.2, 2.3, 3.4, 0.0, 0.0, 0.0),
        PrincipalMomentsOfInertia=lambda: (1.2, 2.3, 3.4),
        RadiusOfGyration=lambda: (1.0, 1.5, 2.0),
    )

    default_features = features if features is not None else [
        SimpleNamespace(
            Name="Extrusion1",
            Type=int(inv_enums.ObjectTypeEnum.kExtrudeFeatureObject),
            HealthStatus=int(inv_enums.HealthStatusEnum.kUpToDateHealth),
            Suppressed=False,
        ),
        SimpleNamespace(
            Name="Hole1",
            Type=int(inv_enums.ObjectTypeEnum.kHoleFeatureObject),
            HealthStatus=int(inv_enums.HealthStatusEnum.kUpToDateHealth),
            Suppressed=False,
        ),
    ]

    prop_sets = MockComCollection(
        [
            MockPropertySet(
                inv_enums.PROPERTY_SET_SUMMARY_NAME,
                inv_enums.PROPERTY_SET_SUMMARY_FMTID,
                {"Title": "Mounting Bracket", "Author": "Engineer"},
            ),
            MockPropertySet(
                inv_enums.PROPERTY_SET_DOC_SUMMARY_NAME,
                inv_enums.PROPERTY_SET_DOC_SUMMARY_FMTID,
                {"Company": "ACME VN"},
            ),
            MockPropertySet(
                inv_enums.PROPERTY_SET_DESIGN_TRACKING_NAME,
                inv_enums.PROPERTY_SET_DESIGN_TRACKING_FMTID,
                {"Part Number": "BRK-001", "Designer": "Engineer", "Material": "Steel, Carbon"},
            ),
            MockPropertySet(
                inv_enums.PROPERTY_SET_USER_DEFINED_NAME,
                inv_enums.PROPERTY_SET_USER_DEFINED_FMTID,
                {"DrawingNo": "TCVN-BRK-001", "GeneralTolerance": "TCVN 2263-1-mK"},
            ),
        ]
    )

    flat_pattern = None
    if sheet_metal:
        class MockDataIO:
            def __init__(self) -> None:
                self.calls: list[tuple[str, str]] = []

            def WriteDataToFile(self, fmt: str, out_file: str) -> None:
                self.calls.append((fmt, out_file))
                Path(out_file).parent.mkdir(parents=True, exist_ok=True)
                Path(out_file).write_text("0\nSECTION\n2\nENTITIES\n0\nENDSEC\n0\nEOF\n", encoding="utf-8")

        flat_pattern = SimpleNamespace(DataIO=MockDataIO())

    circle_ent = SimpleNamespace(
        Type=int(inv_enums.ObjectTypeEnum.kSketchCircleObject),
        Radius=2.0,
        Construction=False,
    )
    dim_ent = SimpleNamespace(
        Type=int(inv_enums.ObjectTypeEnum.kDiameterDimConstraintObject),
        Driven=False,
        Parameter=SimpleNamespace(Name="d0", Value=4.0, Units="mm", Expression="40 mm"),
    )
    healthy_sketch = SimpleNamespace(
        Name="BaseSketch",
        ConstraintStatus=int(inv_enums.ConstraintStatusEnum.kFullyConstrainedConstraintStatus),
        HealthStatus=int(inv_enums.HealthStatusEnum.kUpToDateHealth),
        Consumed=True,
        Dependents=MockComCollection([default_features[0]]) if default_features else MockComCollection([]),
        SketchEntities=MockComCollection([circle_ent]),
        SketchLines=MockComCollection([]),
        SketchCircles=MockComCollection([circle_ent]),
        SketchArcs=MockComCollection([]),
        SketchSplines=MockComCollection([]),
        SketchEllipses=MockComCollection([]),
        SketchPoints=MockComCollection([]),
        GeometricConstraints=MockComCollection([]),
        DimensionConstraints=MockComCollection([dim_ent]),
        Profiles=SimpleNamespace(
            AddForSolid=lambda: MockComCollection([SimpleNamespace(Closed=True)])
        ),
    )

    comp_def = SimpleNamespace(
        SurfaceBodies=MockComCollection(bodies),
        RangeBox=MockBox((0.0, 0.0, 0.0), (sx, sy, sz)),
        MassProperties=mass_props,
        Features=MockComCollection(default_features),
        Sketches=MockComCollection([healthy_sketch]),
        FlatPattern=flat_pattern,
    )

    state: dict[str, Any] = {
        "full_file_name": str(full_file_name),
        "save_calls": [],
        "save_as_calls": [],
        "update_calls": [],
        "closed": False,
        "activated": 0,
    }

    class MockPartDoc:
        DocumentType = int(inv_enums.DocumentTypeEnum.kPartDocumentObject)
        DisplayName = display_name
        Dirty = False
        RequiresUpdate = False
        _SickNodesCount = sick_nodes
        _ComatoseNodesCount = comatose_nodes
        ComponentDefinition = comp_def
        PropertySets = prop_sets
        SelectSet = MockSelectSet()
        ActiveMaterial = SimpleNamespace(
            Name="Steel, Carbon",
            DisplayName="Steel, Carbon",
            PhysicalPropertiesAsset=None,
        )

        @property
        def FullFileName(self) -> str:
            return state["full_file_name"]

        @FullFileName.setter
        def FullFileName(self, val: str) -> None:
            state["full_file_name"] = val

        def Activate(self) -> None:
            state["activated"] += 1

        def Update2(self, accept_errors: bool = True) -> bool:
            state["update_calls"].append(accept_errors)
            return update_ok

        def Save(self) -> None:
            state["save_calls"].append(state["full_file_name"])
            if state["full_file_name"]:
                p = Path(state["full_file_name"])
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(b"INVENTOR-IPT-BINARY-CONTENT-V25\x00" * 4)

        def Save2(self, save_dependents: bool = True) -> None:
            state["save_calls"].append((state["full_file_name"], save_dependents))
            self.Save()

        def SaveAs(self, file_name: str, save_copy_as: bool = False) -> None:
            state["save_as_calls"].append((file_name, save_copy_as))
            p = Path(file_name)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(b"INVENTOR-IPT-SAVED-AS-V25\x00" * 4)
            if not save_copy_as:
                state["full_file_name"] = str(p)
                self.DisplayName = p.name

        def Close(self, skip_save: bool = True) -> None:
            state["closed"] = True

    doc = MockPartDoc()
    doc._state = state  # type: ignore[attr-defined]
    return doc


def _make_mock_app(
    doc: Any,
    *,
    translators: list[MockTranslatorAddIn] | None = None,
    blank_pngs: bool = False,
    open_docs: list[Any] | None = None,
    major: int = 25,
) -> Any:
    if translators is None:
        translators = [
            MockTranslatorAddIn(inv_enums.STEP_TRANSLATOR_CLSID, "Translator: STEP", activated=False),
            MockTranslatorAddIn(inv_enums.STL_TRANSLATOR_CLSID, "Translator: STL Export"),
            MockTranslatorAddIn(inv_enums.IGES_TRANSLATOR_CLSID, "Translator: IGES"),
            MockTranslatorAddIn(inv_enums.SAT_TRANSLATOR_CLSID, "Translator: SAT"),
            MockTranslatorAddIn(inv_enums.OBJ_TRANSLATOR_CLSID, "Translator: OBJ Export"),
            MockTranslatorAddIn(inv_enums.PDF_TRANSLATOR_CLSID, "Translator: PDF"),
            MockTranslatorAddIn(inv_enums.PARASOLID_TEXT_TRANSLATOR_CLSID, "Translator: Parasolid Text"),
            MockTranslatorAddIn(inv_enums.PARASOLID_BINARY_TRANSLATOR_CLSID, "Translator: Parasolid Binary"),
            MockTranslatorAddIn(inv_enums.DXF_TRANSLATOR_CLSID, "Translator: DXF"),
            MockTranslatorAddIn(inv_enums.DWG_TRANSLATOR_CLSID, "Translator: DWG"),
            MockTranslatorAddIn(inv_enums.JT_TRANSLATOR_CLSID, "Translator: JT"),
        ]

    docs_list = list(open_docs) if open_docs is not None else ([doc] if doc is not None else [])

    class MockDocuments(MockComCollection):
        def __init__(self, items: list[Any]) -> None:
            super().__init__(items)
            self.opened_paths: list[str] = []

        def Open(self, file_path: str, open_visible: bool = True) -> Any:
            self.opened_paths.append(file_path)
            opened = _make_mock_part_doc(file_path, display_name=Path(file_path).name)
            self._items.append(opened)
            app.ActiveDocument = opened
            return opened

    docs_col = MockDocuments(docs_list)
    app = SimpleNamespace(
        Visible=True,
        SilentOperation=False,
        SoftwareVersion=SimpleNamespace(Major=major, Minor=0, DisplayName=f"Autodesk Inventor {inv_enums.major_to_year(major)}"),
        ActiveDocument=doc,
        Documents=docs_col,
        ActiveView=MockView(blank_pngs=blank_pngs),
        ApplicationAddIns=MockApplicationAddIns(translators),
        TransientObjects=MockTransientObjects(),
        TransactionManager=MockTransactionManager(),
    )
    return app


# ---------------------------------------------------------------------------
# 1. inv_enums Translator CLSIDs & Camera/Export Constants Tests
# ---------------------------------------------------------------------------


def test_inv_enums_verified_translator_clsids_and_export_enums() -> None:
    assert inv_enums.STEP_TRANSLATOR_CLSID == "{90AF7F40-0C01-11D5-8E83-0010B541CD80}"
    assert inv_enums.STL_TRANSLATOR_CLSID == "{533E9A98-FC3B-11D4-8E7E-0010B541CD80}"
    assert inv_enums.IGES_TRANSLATOR_CLSID == "{90AF7F44-0C01-11D5-8E83-0010B541CD80}"
    assert inv_enums.SAT_TRANSLATOR_CLSID == "{89162634-02B6-11D5-8E80-0010B541CD80}"
    assert inv_enums.OBJ_TRANSLATOR_CLSID == "{F539FB09-FC01-4260-A429-1818B14D6BAC}"
    assert inv_enums.PDF_TRANSLATOR_CLSID == "{0AC6FD96-2F4D-42CE-8BE0-8AEA580399E4}"
    assert inv_enums.DWG_TRANSLATOR_CLSID == "{C24E3AC2-122E-11D5-8E91-0010B541CD80}"
    assert inv_enums.DXF_TRANSLATOR_CLSID == "{C24E3AC4-122E-11D5-8E91-0010B541CD80}"
    assert set(inv_enums.CORE_TRANSLATOR_CLSIDS) == {"STEP", "PDF"}
    assert {"STEP", "STL", "IGES", "SAT", "OBJ", "PDF", "DWG", "DXF"} <= set(inv_enums.TRANSLATOR_CLSIDS)

    assert int(inv_enums.STEPApplicationProtocolEnum.AP203) == 2
    assert int(inv_enums.STEPApplicationProtocolEnum.AP214) == 3
    assert int(inv_enums.STEPApplicationProtocolEnum.AP242) == 5
    assert int(inv_enums.STLExportUnitsEnum.kSTLUnitsMillimeter) == 5
    assert int(inv_enums.STLResolutionEnum.kSTLResolutionHigh) == 0
    assert int(inv_enums.STLOutputFileTypeEnum.kSTLOutputBinary) == 0
    assert int(inv_enums.DisplayModeEnum.kShadedWithEdgesRendering) == 8710
    assert inv_enums.view_orientation_name(10759) == "iso_top_right"


# ---------------------------------------------------------------------------
# 2. inv_export Tests (Workspace Isolation, STEP AP214, STL mm, Capability Gap, Batch)
# ---------------------------------------------------------------------------


def test_inv_export_blocks_paths_outside_cad_workspace(tmp_path: Path) -> None:
    ws = tmp_path / "CAD-Workspace" / "Inventor"
    ws.mkdir(parents=True)
    outside = tmp_path / "outside_repo" / "leak.step"
    doc = _make_mock_part_doc(ws / "part.ipt")
    app = _make_mock_app(doc)

    with pytest.raises(ValueError, match="outside the allowed CAD workspace"):
        inv_export.export_step(app, doc, outside, workspace_root=ws)

    with pytest.raises(ValueError, match="outside the allowed CAD workspace"):
        inv_export.export_stl(app, doc, tmp_path / "leak.stl", workspace_root=ws)

    with pytest.raises(ValueError, match="outside the allowed CAD workspace"):
        inv_export.save_document_as(app, tmp_path / "leak.ipt", doc=doc, workspace_root=ws)

    with pytest.raises(ValueError, match="outside the allowed CAD workspace"):
        inv_export.batch_export_formats(app, [ws / "part.ipt"], tmp_path / "outside_dir", workspace_root=ws)


def test_inv_export_save_document_and_save_as_with_sha256(tmp_path: Path) -> None:
    ws = tmp_path / "CAD-Workspace" / "Inventor"
    ws.mkdir(parents=True)
    doc = _make_mock_part_doc()
    app = _make_mock_app(doc)

    # Unnamed document cannot use save_document() directly
    with pytest.raises(ValueError, match="never been saved"):
        inv_export.save_document(app, doc, workspace_root=ws)

    # Save As inside workspace succeeds and restores SilentOperation
    res_as = inv_export.save_document_as(app, "parts/bracket.ipt", doc=doc, workspace_root=ws)
    assert res_as["ok"] is True
    assert res_as["size_bytes"] > 0
    assert len(res_as["sha256"]) == 64
    assert app.SilentOperation is False
    assert Path(res_as["output_path"]).is_file()

    # Overwrite=False blocks overwriting existing file
    blocked = inv_export.save_document_as(
        app, "parts/bracket.ipt", doc=doc, overwrite=False, workspace_root=ws
    )
    assert blocked["ok"] is False
    assert blocked["status"] == "blocked"

    # Subsequent save_document() works on the named workspace document
    res_save = inv_export.save_document(app, doc, save_dependents=True, workspace_root=ws)
    assert res_save["ok"] is True
    assert len(res_save["sha256"]) == 64
    assert app.SilentOperation is False


def test_inv_export_step_ap214_stl_mm_iges_sat_obj_pdf_and_flat_dxf(tmp_path: Path) -> None:
    ws = tmp_path / "CAD-Workspace" / "Inventor"
    ws.mkdir(parents=True)
    doc = _make_mock_part_doc(ws / "bracket.ipt", sheet_metal=True)
    app = _make_mock_app(doc)

    # STEP AP214 default + metadata + auto-activation of inactive STEP translator
    step_res = inv_export.export_step(
        app,
        doc,
        "exports/bracket.step",
        author="Kiet",
        organization="ACME VN",
        description="CNC Mounting Bracket",
        workspace_root=ws,
    )
    assert step_res["ok"] is True
    assert step_res["protocol"] == "AP214"
    assert step_res["application_protocol_type"] == 3
    assert step_res["options_applied"]["ApplicationProtocolType"] == 3
    assert step_res["options_applied"]["Author"] == "Kiet"
    assert step_res["options_applied"]["Organization"] == "ACME VN"
    assert step_res["options_applied"]["Description"] == "CNC Mounting Bracket"
    assert len(step_res["sha256"]) == 64
    assert app.SilentOperation is False

    step_addin = app.ApplicationAddIns.ItemById(inv_enums.STEP_TRANSLATOR_CLSID)
    assert step_addin.activate_calls == 1
    assert step_addin.save_calls[0]["context_type"] == int(inv_enums.IOMechanismEnum.kFileBrowseIOMechanism)

    # STL with explicit mm units, ASCII, coarse resolution
    stl_res = inv_export.export_stl(
        app,
        doc,
        "exports/bracket.stl",
        units="mm",
        resolution="coarse",
        binary=False,
        workspace_root=ws,
    )
    assert stl_res["ok"] is True
    assert stl_res["options_applied"]["ExportUnits"] == 5
    assert stl_res["options_applied"]["Resolution"] == int(inv_enums.STLResolutionEnum.kSTLResolutionLow)
    assert stl_res["options_applied"]["OutputFileType"] == int(inv_enums.STLOutputFileTypeEnum.kSTLOutputASCII)

    # IGES, SAT, OBJ, Parasolid, PDF, Sheet Metal Flat Pattern DXF
    assert inv_export.export_iges(app, doc, "exports/bracket.igs", workspace_root=ws)["ok"] is True
    assert inv_export.export_sat(app, doc, "exports/bracket.sat", workspace_root=ws)["ok"] is True
    assert inv_export.export_obj(app, doc, "exports/bracket.obj", workspace_root=ws)["ok"] is True
    assert inv_export.export_parasolid(app, doc, "exports/bracket.x_t", workspace_root=ws)["ok"] is True

    pdf_res = inv_export.export_pdf(app, doc, "exports/bracket.pdf", workspace_root=ws)
    assert pdf_res["ok"] is True
    assert pdf_res["options_applied"]["Remove_Line_Weights"] == 0
    assert pdf_res["options_applied"]["Sheet_Range"] == int(inv_enums.PrintRangeEnum.kPrintAllSheets)

    dxf_res = inv_export.export_dxf(app, doc, "exports/flat.dxf", flat_pattern=True, workspace_root=ws)
    assert dxf_res["ok"] is True
    assert dxf_res["format"] == "FLAT_PATTERN_DXF"
    assert len(doc.ComponentDefinition.FlatPattern.DataIO.calls) == 1


def test_inv_export_missing_translator_returns_structured_capability_gap(tmp_path: Path) -> None:
    ws = tmp_path / "CAD-Workspace" / "Inventor"
    ws.mkdir(parents=True)
    doc = _make_mock_part_doc(ws / "part.ipt")
    # Only STEP is installed; OBJ is absent
    app = _make_mock_app(
        doc,
        translators=[MockTranslatorAddIn(inv_enums.STEP_TRANSLATOR_CLSID, "Translator: STEP")],
    )

    res = inv_export.export_obj(app, doc, "exports/part.obj", workspace_root=ws)
    assert res["ok"] is False
    assert res["status"] == "unsupported"
    assert res["error_code"] == "TRANSLATOR_ADDIN_UNAVAILABLE"
    assert res["capability_gap"]["capability_id"] == "translator_obj"
    assert res["capability_gap"]["clsid"] == inv_enums.OBJ_TRANSLATOR_CLSID


def test_inv_export_unified_export_model_and_batch_guards(tmp_path: Path) -> None:
    ws = tmp_path / "CAD-Workspace" / "Inventor"
    ws.mkdir(parents=True)
    doc = _make_mock_part_doc(ws / "flange.ipt", display_name="flange.ipt")
    app = _make_mock_app(doc)

    # Multi-format manifest export
    manifest = inv_export.export_model(
        app,
        doc,
        output_dir="delivery/flange",
        basename="flange",
        formats=[".ipt", ".step", ".stl"],
        workspace_root=ws,
    )
    assert manifest["ok"] is True
    assert manifest["summary"] == {"requested": 3, "succeeded": 3, "failed": 0}
    assert all(len(o["sha256"]) == 64 and o["produced_this_run"] for o in manifest["outputs"])

    # Batch export: prepare 2 distinct files + 1 stem collision + 1 already-open doc
    src_a = ws / "src_a" / "plate.ipt"
    src_b = ws / "src_b" / "plate.ipt"  # same stem -> collision blocked
    src_c = ws / "src_a" / "shaft.ipt"
    for p in (src_a, src_b, src_c):
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"IPT-SOURCE")

    open_doc_a = _make_mock_part_doc(src_a, display_name="plate.ipt")
    batch_app = _make_mock_app(open_doc_a, open_docs=[open_doc_a])

    report = inv_export.batch_export_formats(
        batch_app,
        [src_a, src_b, src_c],
        output_dir="batch_out",
        formats=(".step",),
        overwrite=False,
        close_documents=True,
        workspace_root=ws,
    )
    assert report["documents"][0]["was_open"] is True
    assert report["documents"][0]["success"] is True
    # Already-open document must NOT be closed
    assert open_doc_a._state["closed"] is False
    # Stem collision on src_b blocked cleanly
    assert report["documents"][1]["success"] is False
    assert "collision" in report["documents"][1]["outputs"][0]["error"].lower()
    # Newly opened src_c succeeded AND was closed
    assert report["documents"][2]["was_open"] is False
    assert report["documents"][2]["success"] is True
    assert batch_app.Documents._items[-1]._state["closed"] is True


# ---------------------------------------------------------------------------
# 3. inv_review Tests (PNG Blank Detection, Multi-Angle Pack, Health, DFM inventor_brep)
# ---------------------------------------------------------------------------


def test_inv_review_png_inspection_distinguishes_shaded_vs_blank(tmp_path: Path) -> None:
    shaded_png = tmp_path / "shaded.png"
    blank_png = tmp_path / "blank.png"
    _write_test_png(shaded_png, width=800, height=600, blank=False)
    _write_test_png(blank_png, width=800, height=600, blank=True)

    shaded_info = inv_review.inspect_png_preview(shaded_png)
    assert shaded_info["exists"] is True
    assert shaded_info["width"] == 800
    assert shaded_info["height"] == 600
    assert shaded_info["likely_blank"] is False
    assert len(shaded_info["sha256"]) == 64

    blank_info = inv_review.inspect_png_preview(blank_png)
    assert blank_info["exists"] is True
    assert blank_info["width"] == 800
    assert blank_info["height"] == 600
    assert blank_info["likely_blank"] is True


def test_inv_review_full_run_emits_report_summary_and_dfm_ready_inventor_brep(tmp_path: Path) -> None:
    ws = tmp_path / "CAD-Workspace" / "Inventor"
    ws.mkdir(parents=True)
    ipt_path = ws / "parts" / "bracket.ipt"
    ipt_path.parent.mkdir(parents=True, exist_ok=True)
    ipt_path.write_bytes(b"SAVED-INVENTOR-IPT-BYTES" * 16)

    # Two coaxial cylindrical faces (compound CBore hole) + one simple hole
    cyl_faces = [
        _make_cylinder_face((20.0, 20.0, 5.0), 6.6, 10.0, internal=True, feature_name="CBore1", transient_key=101),
        _make_cylinder_face((20.0, 20.0, 8.0), 11.0, 6.0, internal=True, feature_name="CBore1", transient_key=102),
        _make_cylinder_face((80.0, 40.0, 5.0), 8.0, 10.0, internal=True, feature_name="Hole2", transient_key=103),
    ]
    doc = _make_mock_part_doc(
        ipt_path,
        display_name="bracket.ipt",
        size_mm=(100.0, 60.0, 10.0),
        mass_kg=0.45,
        cylindrical_faces=cyl_faces,
    )
    app = _make_mock_app(doc)

    report, report_path = inv_review.run_review(
        app,
        doc,
        output_dir="review/bracket",
        basename="bracket",
        views=("iso_top_right", "front", "top", "right"),
        expected_outputs=[ipt_path],
        width=1200,
        height=800,
        workspace_root=ws,
    )

    assert Path(report_path).is_file()
    assert Path(report["summary_path"]).is_file()
    assert report["checks"]["rebuild_succeeded"] is True
    assert report["checks"]["previews_created"] is True
    assert report["checks"]["previews_not_blank"] is True
    assert report["checks"]["expected_outputs_exist"] is True
    assert report["checks"]["feature_errors_absent"] is True
    assert report["evaluation"]["status"] == "pass"
    assert report["evaluation"]["verification_status"] == "PASS"
    assert report["evaluation"]["score"] == 100
    assert report["evaluation"]["manual_review_required"] is True

    # Camera oriented for all 4 views + SelectSet cleared
    assert len(app.ActiveView.saved_bitmaps) == 4
    orientations = [item["orientation"] for item in app.ActiveView.saved_bitmaps]
    assert orientations == [
        int(inv_enums.ViewOrientationTypeEnum.kIsoTopRightViewOrientation),
        int(inv_enums.ViewOrientationTypeEnum.kFrontViewOrientation),
        int(inv_enums.ViewOrientationTypeEnum.kTopViewOrientation),
        int(inv_enums.ViewOrientationTypeEnum.kRightViewOrientation),
    ]
    assert doc.SelectSet.clear_calls >= 4

    # Coaxial compound hole detection
    assert report["cad_spec"]["hole_count"] == 3
    assert len(report["cad_spec"]["hole_groups"]) == 2
    assert len(report["cad_spec"]["compound_holes"]) == 1
    assert report["cad_spec"]["compound_holes"][0]["diameters_mm"] == [6.6, 11.0]

    # CRITICAL: Direct zero-friction consumption by scripts/dfm_review.py!
    brep = report["inventor_brep"]
    assert brep["backend"] == "inventor_brep"
    assert brep["producedThisRun"] is True
    assert brep["readyForDfm"] is True
    assert brep["sourceSha256"] == hashlib.sha256(ipt_path.read_bytes()).hexdigest()

    neutral_doc = {
        "documentId": "bracket-001",
        "units": "mm",
        "metadata": {
            "manufacturing": {
                "process": "machining",
                "material": "6061-T6",
                "wallThickness": 5.0,
                "internalCornerRadius": 3.0,
            }
        },
        "features": [{"id": "H1", "type": "hole", "parameters": {"diameter": 6.6}}],
    }
    dfm_report = dfm_review.build_dfm_report(neutral_doc, process="machining", brep_evidence=brep)
    assert dfm_report["brepEvidence"]["available"] is True
    assert dfm_report["brepEvidence"]["backend"] == "inventor_brep"
    assert dfm_report["brepEvidence"]["size"] == [100.0, 60.0, 10.0]


def test_inv_review_detects_faulty_features_blank_previews_and_drawing_collisions(tmp_path: Path) -> None:
    ws = tmp_path / "CAD-Workspace" / "Inventor"
    ws.mkdir(parents=True)
    bad_features = [
        SimpleNamespace(
            Name="Extrusion1",
            Type=int(inv_enums.ObjectTypeEnum.kExtrudeFeatureObject),
            HealthStatus=int(inv_enums.HealthStatusEnum.kUpToDateHealth),
            Suppressed=False,
        ),
        SimpleNamespace(
            Name="Fillet_Broken",
            Type=int(inv_enums.ObjectTypeEnum.kFilletFeatureObject),
            HealthStatus=int(inv_enums.HealthStatusEnum.kInErrorHealth),
            Suppressed=False,
        ),
    ]
    doc = _make_mock_part_doc(
        ws / "broken.ipt",
        features=bad_features,
        sick_nodes=1,
        update_ok=False,
    )
    app = _make_mock_app(doc, blank_pngs=True)

    report, _ = inv_review.run_review(
        app,
        doc,
        output_dir="review/broken",
        basename="broken",
        views=("iso_top_right", "front"),
        workspace_root=ws,
    )
    codes = {issue["code"] for issue in report["evaluation"]["issues"]}
    assert report["evaluation"]["status"] == "fail"
    assert report["evaluation"]["verification_status"] == "FAIL"
    assert {"rebuild_failed", "feature_errors_present", "sick_nodes_present", "previews_blank"} <= codes

    # Drawing layout collision screening parity
    layout = inv_review.review_drawing_layout(
        {
            "views": [
                {"name": "Front", "box": {"left": 0.01, "bottom": 0.05, "right": 0.12, "top": 0.15}},
                {"name": "Top", "box": {"left": 0.10, "bottom": 0.05, "right": 0.20, "top": 0.15}},
                {"name": "Right", "box": {"left": 0.25, "bottom": 0.05, "right": 0.35, "top": 0.15}},
            ],
            "title_block": {"box": {"left": 0.24, "bottom": 0.0, "right": 0.42, "top": 0.06}},
            "dimensions": [],
            "notes": [],
        }
    )
    assert layout["status"] == "review_required"
    assert layout["error_code"] == "DRAWING_LAYOUT_COLLISION_DETECTED"
    assert layout["evidence_summary"]["confirmed_collision_count"] == 2


# ---------------------------------------------------------------------------
# 4. inv_build_from_spec Tests (Dry-Run Plan, Bounds Check, End-to-End Build)
# ---------------------------------------------------------------------------


def test_inv_build_from_spec_dry_run_and_bounds_validation(tmp_path: Path) -> None:
    ws = tmp_path / "CAD-Workspace" / "Inventor"
    ws.mkdir(parents=True)

    valid_spec = {
        "schema_version": "1.0",
        "part_name": "flange_plate",
        "units": "mm",
        "base": {"type": "rect_plate", "width": 120, "height": 80, "thickness": 10},
        "holes": [
            {
                "id": "MNT",
                "type": "through",
                "diameter": 6.6,
                "position": [60, 40, 0],
                "pattern": {"type": "circular", "count": 4, "radius": 25, "start_angle": 45},
            }
        ],
        "fillets": [{"radius": 3.0, "axis": "z", "convex_only": True}],
        "metadata": {
            "DrawingNo": "TCVN-FLG-001",
            "Title": "Flange Plate",
            "Material": "Steel, Carbon",
            "GeneralTolerance": "TCVN 2263-1-mK",
            "SurfaceRoughness": "Ra 3.2",
        },
        "verify": {"envelope_mm": [120, 80, 10], "hole_count": 4, "tolerance_mm": 0.1},
    }

    plan = inv_build_from_spec.build_from_spec(
        None,
        valid_spec,
        dry_run=True,
        output_path="parts/flange_plate.ipt",
        export_step=True,
        run_visual_review=True,
        workspace_root=ws,
    )
    assert plan["ok"] is True
    assert plan["dry_run"] is True
    assert plan["hole_count_planned"] == 4
    assert plan["metadata_planned"]["tcvn_metadata"]["drawing_no"] == "TCVN-FLG-001"
    assert plan["metadata_planned"]["tcvn_metadata"]["general_tolerance"] == "TCVN 2263-1-mK"

    # Out-of-bounds hole caught cleanly in dry_run before touching Inventor
    bad_spec = {
        "part_name": "oob_plate",
        "units": "mm",
        "base": {"type": "rect_plate", "width": 50, "height": 50, "thickness": 8},
        "holes": [{"id": "H_OOB", "type": "through", "diameter": 10, "position": [48, 25, 0]}],
    }
    bad_plan = inv_build_from_spec.plan_build_from_spec(bad_spec, workspace_root=ws)
    assert bad_plan["ok"] is False
    assert any("exceeds plate bounds" in err for err in bad_plan["errors"])


def test_inv_build_from_spec_end_to_end_pipeline(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws = tmp_path / "CAD-Workspace" / "Inventor"
    ws.mkdir(parents=True)

    cyl_faces = [
        _make_cylinder_face((15.0, 15.0, 5.0), 6.6, 10.0, internal=True, feature_name="H1", transient_key=201),
        _make_cylinder_face((85.0, 45.0, 5.0), 6.6, 10.0, internal=True, feature_name="H2", transient_key=202),
    ]
    doc = _make_mock_part_doc(
        display_name="MountPlate.ipt",
        size_mm=(100.0, 60.0, 10.0),
        mass_kg=0.45,
        cylindrical_faces=cyl_faces,
    )
    app = _make_mock_app(doc)

    # Patch low-level modeling calls in inv_build_from_spec to verify exact orchestration & arguments
    recorded_calls: list[tuple[str, Any]] = []

    class _DummySketchCtx:
        def __enter__(self) -> Any:
            return SimpleNamespace(name="BasePlateSketch")

        def __exit__(self, *args: Any) -> None:
            return None

    monkeypatch.setattr(
        inv_build_from_spec,
        "new_metric_part",
        lambda _app, template_path=None: (doc, {"display_name": doc.DisplayName, "units": {"length": "mm"}}),
    )
    monkeypatch.setattr(inv_build_from_spec, "sketch", lambda *a, **kw: _DummySketchCtx())
    monkeypatch.setattr(
        inv_build_from_spec,
        "sketch_corner_rectangle",
        lambda _app, _sk, x1, y1, x2, y2: recorded_calls.append(("rect", (x1, y1, x2, y2))),
    )
    monkeypatch.setattr(
        inv_build_from_spec,
        "extrude_boss",
        lambda _app, _doc, sk_name, depth_mm, **kw: (
            recorded_calls.append(("extrude_boss", depth_mm)) or SimpleNamespace(Name="BasePlate"),
            {"ok": True, "feature_name": "BasePlate"},
        ),
    )
    monkeypatch.setattr(
        inv_build_from_spec,
        "create_through_hole",
        lambda _app, _doc, center_mm, dia_mm, **kw: (
            recorded_calls.append(("through_hole", (kw.get("name"), center_mm, dia_mm)))
            or SimpleNamespace(Name=kw.get("name")),
            {"ok": True, "feature_names": (kw.get("name"),)},
        ),
    )
    monkeypatch.setattr(
        inv_build_from_spec,
        "add_fillet",
        lambda _app, _doc, r_mm, **kw: (
            recorded_calls.append(("fillet", r_mm)) or SimpleNamespace(Name="SpecFillet1"),
            {"ok": True, "feature_name": "SpecFillet1", "edge_count": 4},
        ),
    )
    monkeypatch.setattr(
        inv_build_from_spec,
        "set_material",
        lambda _app, _doc, mat_name, **kw: (
            recorded_calls.append(("material", mat_name)) or {"ok": True, "material": mat_name}
        ),
    )

    spec_file = tmp_path / "mount_plate.spec.json"
    spec_file.write_text(
        json.dumps(
            {
                "schema_version": "1.0",
                "part_name": "mount_plate",
                "units": "mm",
                "base": {"type": "rect_plate", "width": 100, "height": 60, "thickness": 10},
                "holes": [
                    {"id": "H1", "type": "through", "diameter": 6.6, "position": [15, 15, 0]},
                    {"id": "H2", "type": "through", "diameter": 6.6, "position": [85, 45, 0]},
                ],
                "fillets": [{"radius": 2.0, "axis": "z", "convex_only": True}],
                "metadata": {
                    "DrawingNo": "TCVN-MP-01",
                    "Title": "Mount Plate",
                    "Material": "Steel, Carbon",
                    "GeneralTolerance": "TCVN 2263-1-mK",
                    "SurfaceRoughness": "Ra 3.2",
                },
                "verify": {
                    "envelope_mm": [100, 60, 10],
                    "hole_count": 2,
                    "tolerance_mm": 0.1,
                    "min_mass_g": 400.0,
                    "max_mass_g": 500.0,
                },
            }
        ),
        encoding="utf-8",
    )

    result = inv_build_from_spec.build_from_spec(
        app,
        spec_file,
        output_path="parts/mount_plate.ipt",
        export_step=True,
        run_visual_review=True,
        review_output_dir="review/mount_plate",
        review_views=["iso_top_right", "front", "top", "right"],
        workspace_root=ws,
    )

    assert result["ok"] is True
    assert result["status"] == "ok"
    assert result["hole_count_created"] == 2
    assert result["verification"]["status"] == "pass"
    assert result["hole_position_checks"]["status"] == "pass"
    assert result["save_result"]["ok"] is True
    assert result["export_result"]["ok"] is True
    assert Path(result["output_path"]).is_file()
    assert Path(result["report_path"]).is_file()
    assert result["inventor_brep"]["readyForDfm"] is True
    assert ("rect", (0.0, 0.0, 100.0, 60.0)) in recorded_calls
    assert ("extrude_boss", 10.0) in recorded_calls
    assert ("material", "Steel, Carbon") in recorded_calls


# ---------------------------------------------------------------------------
# 5. MCP Policy, Discovery, Artifact Publishing & Server Wiring Tests
# ---------------------------------------------------------------------------


def test_mcp_policy_classifies_all_registered_tools_zero_unknown() -> None:
    registered = mcp_server.registry.names()
    expected_new = {
        "inv_save_document",
        "inv_export_model",
        "inv_export_step",
        "inv_export_stl",
        "inv_batch_export_files",
        "inv_review_model",
        "inv_capture_review_views",
        "inv_capture_view_png",
        "inv_validate_design_spec",
        "inv_build_from_spec",
        "inv_read_artifact",
    }
    assert expected_new <= set(registered)

    # Zero UNKNOWN tools anywhere in the registry
    unknown = [
        name for name in registered if policy.classify(name)[0] is policy.Effect.UNKNOWN
    ]
    assert unknown == [], f"Unclassified MCP tools found: {unknown}"

    assert policy.classify("inv_validate_design_spec")[0] is policy.Effect.READ
    assert policy.classify("inv_read_artifact")[0] is policy.Effect.READ
    assert policy.classify("inv_save_document")[0] is policy.Effect.WRITE
    assert policy.classify("inv_export_model")[0] is policy.Effect.WRITE
    assert policy.classify("inv_export_step")[0] is policy.Effect.WRITE
    assert policy.classify("inv_export_stl")[0] is policy.Effect.WRITE
    assert policy.classify("inv_review_model")[0] is policy.Effect.WRITE
    assert policy.classify("inv_capture_review_views")[0] is policy.Effect.WRITE
    assert policy.classify("inv_batch_export_files")[0] is policy.Effect.DESTRUCTIVE

    # Conditional dry_run rule for inv_build_from_spec
    assert policy.classify("inv_build_from_spec", {"dry_run": True})[0] is policy.Effect.READ
    assert policy.classify("inv_build_from_spec", {"dry_run": False})[0] is policy.Effect.WRITE

    # Active-document identity binding on active-doc writes
    for active_write in (
        "inv_save_document",
        "inv_export_model",
        "inv_export_step",
        "inv_export_stl",
        "inv_review_model",
        "inv_capture_review_views",
    ):
        assert policy.supports_document_identity(active_write) is True


def test_mcp_search_discovery_and_artifact_handle_publishing_loop(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws = tmp_path / "CAD-Workspace" / "Inventor"
    ws.mkdir(parents=True)
    monkeypatch.setenv("INV_WORKSPACE_DIR", str(ws))
    monkeypatch.setenv("INV_CAD_WORKSPACE", str(ws))

    # Default search discovery mode still exposes ONLY the 3 meta-tools
    _srv, exposed = mcp_server.build_server(discovery_mode="search")
    assert exposed == ["inv_search_tools", "inv_describe_tool", "inv_call_tool"]

    ipt_path = ws / "bracket.ipt"
    ipt_path.write_bytes(b"IPT-BYTES" * 10)
    doc = _make_mock_part_doc(ipt_path)
    app = _make_mock_app(doc)
    monkeypatch.setattr(mcp_server, "connect_inventor", lambda allow_launch=False: app)

    access = artifact_access.ArtifactAccess(root=ws)
    tg = gate.ToolGate(
        mcp_server.registry,
        mode="search",
        approval_mode="task",
        artifact_access=access,
    )

    # 1. inv_validate_design_spec (READ) works without Inventor
    val = tg.call_tool(
        "inv_validate_design_spec",
        {
            "spec": {
                "part_name": "demo",
                "units": "mm",
                "base": {"type": "cylinder", "diameter": 40, "height": 20},
            }
        },
    )
    assert val["ok"] is True
    assert val["normalized"]["base"]["diameter_mm"] == 40.0

    # 2. inv_export_step publishes opaque artifact_refs
    exp = tg.call_tool("inv_export_step", {"output_path": "exports/demo.step"})
    assert exp["ok"] is True
    assert "artifact_refs" in exp
    assert len(exp["artifact_refs"]) >= 1
    step_ref_id = exp["artifact_refs"][0]["artifact_id"]

    # 3. inv_read_artifact reads the opaque handle back with SHA-256 verification
    read_back = tg.call_tool("inv_read_artifact", {"artifact_id": step_ref_id})
    assert read_back["ok"] is True
    assert read_back["sha256"] == exp["sha256"]
    assert "ApplicationProtocolType" in read_back["content"]

    # 4. inv_review_model publishes PNGs + review JSON + Markdown summary as opaque artifact_refs
    rev = tg.call_tool(
        "inv_review_model",
        {
            "output_dir": "reviews/demo",
            "basename": "demo",
            "views": ["iso_top_right", "front"],
            "expected_outputs": [str(ipt_path)],
        },
    )
    assert rev["ok"] is True
    assert rev["inventor_brep"]["readyForDfm"] is True
    ref_names = {ref["name"] for ref in rev.get("artifact_refs", [])}
    assert "demo_review_report.json" in ref_names
    assert "demo_review_summary.md" in ref_names
    assert "demo_iso_top_right.png" in ref_names
    assert "demo_front.png" in ref_names
