"""Regression and coverage tests for v1.2.0 audit fixes (P0/P1/P2).

Covers:
1. Late-bound COM ByRef SurfaceEvaluator / CurveEvaluator / Curve2dEvaluator signatures.
2. Cylindrical B-Rep internal-hole vs external-boss classification (HoleFeature owner & IsPointInside probe).
3. HoleThreadNote.Text DimensionText COM object unwrapping in inv_drawing and inv_tolerance_extract.
4. Multi-hole quantity prefix (4x) and automatic deduplication of retrieved hole diameter dimensions.
5. inv_create_drawing active_sheet_name / auto_name_sheet refresh after auto_layout_views.
6. inv_drawing_review SurfaceTextureSymbol KV-border & view collision QA + render_pdf_pngs warning.
7. Exact bijection between server.registry and policy._EFFECTS (zero stale/orphan entries).
8. Direct unit coverage for scripts/fastener_audit.py.
"""

from __future__ import annotations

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

import fastener_audit
import inv_drawing
import inv_drawing_package
import inv_drawing_review
import inv_entity_reference
import inv_measure
import inv_tolerance_extract
import policy
import server
from inv_enums import CurveTypeEnum, ObjectTypeEnum, SurfaceTypeEnum


class _ComList:
    """1-based Inventor COM collection mock."""

    def __init__(self, items: list[Any] | None = None) -> None:
        self._items = list(items or [])

    @property
    def Count(self) -> int:
        return len(self._items)

    def Item(self, index: int) -> Any:
        if index < 1 or index > len(self._items):
            raise IndexError(index)
        return self._items[index - 1]

    def __iter__(self):
        return iter(self._items)


class _Pt3:
    def __init__(self, x: float, y: float, z: float) -> None:
        self.X = float(x)
        self.Y = float(y)
        self.Z = float(z)


class _Pt2:
    def __init__(self, x: float, y: float) -> None:
        self.X = float(x)
        self.Y = float(y)


class _FakeDimensionTextComObject:
    """Simulates Autodesk Inventor DimensionText COM object where str(obj) is '<COMObject <unknown>>'."""

    def __init__(self, text: str, formatted: str | None = None) -> None:
        self.Text = text
        self.FormattedText = formatted if formatted is not None else text

    def __str__(self) -> str:
        return "<COMObject <unknown>>"


# ---------------------------------------------------------------------------
# 1. P0: SurfaceEvaluator ByRef & Hole vs Boss Classification
# ---------------------------------------------------------------------------


def test_surface_evaluator_byref_and_hole_vs_boss_classification() -> None:
    """Verify 2-arg ByRef GetNormalAtPoint, HoleFeature ownership, and SurfaceBody.IsPointInside probe."""

    class _ByRefSurfaceEvaluator:
        Area = 2.82743339  # cm^2 (Ø9 x 10 mm)
        RangeBox = SimpleNamespace(MinPoint=_Pt3(4.05, 2.05, 0.0), MaxPoint=_Pt3(4.95, 2.95, 1.0))

        def GetNormalAtPoint(self, points: Any, normals: Any) -> tuple[Any, ...]:
            # Late-bound pywin32 ByRef returns tuple containing the out-parameter vector.
            # Point is at (4.95, 2.5, 0.5) cm, axis at (4.5, 2.5, z); inward normal is (-1, 0, 0).
            return ((-1.0, 0.0, 0.0),)

    class _BadParamEvaluator:
        Area = 2.82743339
        RangeBox = SimpleNamespace(MinPoint=_Pt3(4.05, 2.05, 0.0), MaxPoint=_Pt3(4.95, 2.95, 1.0))

        def GetNormalAtPoint(self, *args: Any) -> Any:
            raise RuntimeError("DISP_E_BADPARAMCOUNT")

    cyl_geom = SimpleNamespace(
        AxisVector=_Pt3(0.0, 0.0, 1.0),
        BasePoint=_Pt3(4.5, 2.5, 0.0),
        Radius=0.45,  # 4.5 mm radius = Ø9 mm
    )

    # Case A: Late-bound 2-arg ByRef GetNormalAtPoint succeeds -> inward normal -> internal_hole
    face_byref = SimpleNamespace(
        SurfaceType=int(SurfaceTypeEnum.kCylinderSurface),
        Evaluator=_ByRefSurfaceEvaluator(),
        PointOnFace=_Pt3(4.95, 2.5, 0.5),
        Geometry=cyl_geom,
        IsParamReversed=False,
        Edges=_ComList([object(), object()]),
        TransientKey=101,
    )
    desc_a = inv_entity_reference.describe_face(face_byref, body_index=1, face_index=1)
    assert desc_a["normal"] == [-1.0, 0.0, 0.0]
    internal_a, method_a = inv_measure._classify_cylinder_internal(face_byref, desc_a)
    assert internal_a is True
    assert method_a == "outward_normal_vs_radial"

    # Case B: GetNormalAtPoint fails & IsParamReversed=False, but CreatedByFeature is HoleFeature
    hole_feat = SimpleNamespace(
        Name="Bolt_Holes_4xD9",
        Type=int(ObjectTypeEnum.kHoleFeatureObject),
        HoleDiameter=SimpleNamespace(Value=0.9),
    )
    face_hole_feat = SimpleNamespace(
        SurfaceType=int(SurfaceTypeEnum.kCylinderSurface),
        Evaluator=_BadParamEvaluator(),
        PointOnFace=_Pt3(4.95, 2.5, 0.5),
        Geometry=cyl_geom,
        IsParamReversed=False,
        CreatedByFeature=hole_feat,
        Edges=_ComList([object(), object()]),
        TransientKey=102,
    )
    desc_b = inv_entity_reference.describe_face(face_hole_feat, body_index=1, face_index=2)
    internal_b, method_b = inv_measure._classify_cylinder_internal(face_hole_feat, desc_b)
    assert internal_b is True
    assert method_b == "hole_feature_owner"

    # Case C: ExtrudeCut hole (not HoleFeature) where GetNormalAtPoint fails -> IsPointInside probe
    class _PlateBodyWithHole:
        def IsPointInside(self, pt_cm: list[float], use_box: bool = False) -> bool:
            dist = math.hypot(pt_cm[0] - 4.5, pt_cm[1] - 2.5)
            return dist > 0.45  # Solid material outside r=0.45 cm

    face_cut_hole = SimpleNamespace(
        SurfaceType=int(SurfaceTypeEnum.kCylinderSurface),
        Evaluator=_BadParamEvaluator(),
        PointOnFace=_Pt3(4.95, 2.5, 0.5),
        Geometry=cyl_geom,
        IsParamReversed=False,
        Parent=_PlateBodyWithHole(),
        Edges=_ComList([object(), object()]),
        TransientKey=103,
    )
    desc_c = inv_entity_reference.describe_face(face_cut_hole, body_index=1, face_index=3)
    internal_c, method_c = inv_measure._classify_cylinder_internal(face_cut_hole, desc_c)
    assert internal_c is True
    assert method_c == "body_is_point_inside"

    # Case D: External boss/shaft where IsPointInside returns True inside r=0.45 cm -> external_boss
    class _BossBody:
        def IsPointInside(self, pt_cm: list[float], use_box: bool = False) -> bool:
            dist = math.hypot(pt_cm[0] - 4.5, pt_cm[1] - 2.5)
            return dist < 0.45  # Solid material inside r=0.45 cm

    face_boss = SimpleNamespace(
        SurfaceType=int(SurfaceTypeEnum.kCylinderSurface),
        Evaluator=_BadParamEvaluator(),
        PointOnFace=_Pt3(4.95, 2.5, 0.5),
        Geometry=cyl_geom,
        IsParamReversed=True,  # Even if IsParamReversed disagrees, body probe determines boss!
        Parent=_BossBody(),
        Edges=_ComList([object(), object()]),
        TransientKey=104,
    )
    desc_d = inv_entity_reference.describe_face(face_boss, body_index=1, face_index=4)
    internal_d, method_d = inv_measure._classify_cylinder_internal(face_boss, desc_d)
    assert internal_d is False
    assert method_d == "body_is_point_inside"


# ---------------------------------------------------------------------------
# 2. P0: CurveEvaluator & Curve2dEvaluator ByRef Signatures
# ---------------------------------------------------------------------------


def test_curve_evaluator_byref_edge_and_2d_sampling() -> None:
    """Verify late-bound ByRef CurveEvaluator and Curve2dEvaluator handling."""

    class _ByRefCurveEval:
        RangeBox = SimpleNamespace(MinPoint=_Pt3(0.0, 0.0, 0.0), MaxPoint=_Pt3(12.0, 0.0, 0.0))

        def GetParamExtents(self, min_p: float, max_p: float) -> tuple[float, float]:
            return (0.0, 1.0)

        def GetLengthAtParam(self, p0: float, p1: float, length: float) -> tuple[float]:
            return (12.0,)  # 12 cm = 120 mm

        def GetPointAtParam(self, params: list[float], points: list[Any]) -> tuple[tuple[float, float, float]]:
            return ((6.0, 0.0, 0.0),)

        def GetTangent(self, params: list[float], tangents: list[Any]) -> tuple[tuple[float, float, float]]:
            return ((1.0, 0.0, 0.0),)

    edge = SimpleNamespace(
        GeometryType=int(CurveTypeEnum.kLineSegmentCurve),
        Evaluator=_ByRefCurveEval(),
        StartVertex=SimpleNamespace(Point=_Pt3(0.0, 0.0, 0.0)),
        StopVertex=SimpleNamespace(Point=_Pt3(12.0, 0.0, 0.0)),
        Faces=_ComList([]),
        TransientKey=201,
    )
    edesc = inv_entity_reference.describe_edge_topology(edge, body_index=1, edge_index=1)
    assert edesc["length_mm"] == pytest.approx(120.0)
    assert edesc["mid_point_mm"] == [60.0, 0.0, 0.0]
    assert edesc["direction"] == [1.0, 0.0, 0.0]

    class _ByRefEval2D:
        def GetParamExtents(self, a: float, b: float) -> tuple[float, float]:
            return (0.0, 2.0 * math.pi)

        def GetPointAtParam(self, params: list[float], pts: list[Any]) -> tuple[tuple[float, float]]:
            return ((10.0, 20.0),)

    app_mock = SimpleNamespace(
        TransientGeometry=SimpleNamespace(CreatePoint2d=lambda x, y: _Pt2(x, y)),
    )
    curve2d = SimpleNamespace(Evaluator2D=_ByRefEval2D(), CenterPoint=_Pt2(0.0, 0.0))
    pt = inv_drawing_package._extract_curve_attach_point_cm(curve2d, app_mock)
    assert pt is not None
    assert (pt.X, pt.Y) == (10.0, 20.0)


# ---------------------------------------------------------------------------
# 3. P0/P1: HoleThreadNote DimensionText Unwrapping, 4x Prefix & Deduplication
# ---------------------------------------------------------------------------


def test_hole_thread_note_unwrapping_quantity_and_deduplication() -> None:
    """Verify DimensionText unwrapping, 4x quantity prefix, and duplicate hole dim deletion."""

    class _MockHoleNote:
        def __init__(self, text_val: str) -> None:
            self._fmt = text_val
            self.Text = _FakeDimensionTextComObject(text_val, text_val)
            self.QuantityDefinition = 0
            self.IsHoleNote = True

        @property
        def FormattedHoleThreadNote(self) -> str:
            return self._fmt

        @FormattedHoleThreadNote.setter
        def FormattedHoleThreadNote(self, value: str) -> None:
            self._fmt = value
            self.Text = _FakeDimensionTextComObject(value, value)

    # 3a. Verify inv_tolerance_extract unwraps DimensionText COM object cleanly
    ht_note_thread = _MockHoleNote("M10x1.5 - 6H")
    sheet_tol = SimpleNamespace(
        Name="01-STV-MCP-001:1",
        DrawingDimensions=_ComList([]),
        DrawingNotes=SimpleNamespace(
            HoleThreadNotes=_ComList([ht_note_thread]),
            GeneralNotes=_ComList([]),
            LeaderNotes=_ComList([]),
        ),
        FeatureControlFrames=_ComList([]),
        SurfaceTextureSymbols=_ComList([]),
    )
    dwg_doc_tol = SimpleNamespace(
        DocumentType=12292,
        DisplayName="flange.idw",
        Sheets=_ComList([sheet_tol]),
    )
    tol_res = inv_tolerance_extract.extract_drawing_tolerances(dwg_doc_tol, resolve_stv=False)
    assert len(tol_res["threads"]) == 1
    assert tol_res["threads"][0]["raw_text"] == "M10x1.5 - 6H"
    assert "<COMObject" not in tol_res["threads"][0]["raw_text"]

    # 3b. Verify inv_drawing.add_hole_and_thread_notes unwraps Text, adds 4x prefix, & deduplicates Ø24/Ø9
    center_feat = SimpleNamespace(
        Name="Center_Hole_D24",
        Type=int(ObjectTypeEnum.kHoleFeatureObject),
        HoleCenterPoints=_ComList([object()]),
        HoleDiameter=SimpleNamespace(Value=2.4),  # 24 mm
    )
    bolt_feat = SimpleNamespace(
        Name="Bolt_Holes_4xD9",
        Type=int(ObjectTypeEnum.kHoleFeatureObject),
        HoleCenterPoints=_ComList([object(), object(), object(), object()]),
        HoleDiameter=SimpleNamespace(Value=0.9),  # 9 mm
    )

    def _make_circle_curve(cx_cm: float, cy_cm: float, feat: Any) -> Any:
        face = SimpleNamespace(CreatedByFeature=feat)
        return SimpleNamespace(
            CurveType=int(CurveTypeEnum.kCircleCurve),
            EdgeType=0,
            CenterPoint=_Pt2(cx_cm, cy_cm),
            ModelGeometry=SimpleNamespace(Faces=_ComList([face])),
            Segments=_ComList([SimpleNamespace(HiddenLine=False)]),
        )

    curves = [
        _make_circle_curve(15.0, 21.0, center_feat),
        _make_circle_curve(19.5, 23.5, bolt_feat),
        _make_circle_curve(10.5, 23.5, bolt_feat),
        _make_circle_curve(19.5, 18.5, bolt_feat),
        _make_circle_curve(10.5, 18.5, bolt_feat),
    ]

    deleted_dims: list[str] = []

    class _MockDim:
        def __init__(self, text: str) -> None:
            self.Text = _FakeDimensionTextComObject(text)
            self._label = text

        def Delete(self) -> None:
            deleted_dims.append(self._label)

    dims_col = _ComList([_MockDim("120"), _MockDim("80"), _MockDim("n24"), _MockDim("n9"), _MockDim("10")])

    class _MockHoleNotesCol:
        def Add(self, pos: Any, target: Any, *args: Any) -> Any:
            feat = target.ModelGeometry.Faces.Item(1).CreatedByFeature
            if feat.Name == "Center_Hole_D24":
                return _MockHoleNote("\u00d824 THRU")
            return _MockHoleNote("\u00d89 THRU")

    view1 = SimpleNamespace(
        Name="VIEW1",
        ViewType=10501,
        Camera=SimpleNamespace(ViewOrientationType=10764),
        DrawingCurves=lambda: _ComList(curves),
    )
    sheet = SimpleNamespace(
        Name="01-STV-MCP-001:1",
        DrawingViews=_ComList([view1]),
        DrawingNotes=SimpleNamespace(HoleThreadNotes=_MockHoleNotesCol()),
        DrawingDimensions=SimpleNamespace(GeneralDimensions=dims_col),
    )
    app = SimpleNamespace(
        TransientGeometry=SimpleNamespace(CreatePoint2d=lambda x, y: _Pt2(x, y)),
    )

    res = inv_drawing.add_hole_and_thread_notes(
        app,
        sheet,
        include_hole_quantity=True,
        deduplicate_hole_dimensions=True,
    )
    assert res["ok"] is True
    assert res["notes_added_count"] == 2
    texts = [n["text"] for n in res["notes"]]
    assert all("<COMObject" not in t for t in texts)
    assert "\u00d824 THRU" in texts
    assert "4x \u00d89 THRU" in texts
    assert res["deduplicated_dimensions_count"] == 2
    assert set(deleted_dims) == {"n24", "n9"}


# ---------------------------------------------------------------------------
# 4. P1: inv_create_drawing active_sheet_name & auto_name_sheet Refresh
# ---------------------------------------------------------------------------


def test_inv_create_drawing_refreshes_active_sheet_name(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify inv_create_drawing updates active_sheet_name and auto_name_sheet after auto_layout_views."""

    class _Sheet:
        Name = "BVCT:1"

    sheet_obj = _Sheet()
    dwg_doc = SimpleNamespace(ActiveSheet=sheet_obj)

    monkeypatch.setattr(server, "connect_inventor", lambda allow_launch=False: SimpleNamespace(ActiveDocument=None))
    monkeypatch.setattr(
        server,
        "create_drawing_from_template",
        lambda *args, **kwargs: (
            dwg_doc,
            {
                "ok": True,
                "sheet_preset": "BVCT",
                "active_sheet_name": "BVCT:1",
                "auto_name_sheet": kwargs.get("auto_name_sheet", False),
                "auto_name_pending": True,
            },
        ),
    )
    monkeypatch.setattr(inv_drawing, "_resolve_model_document", lambda app, ref: (SimpleNamespace(), False))

    def _fake_auto_layout(*args: Any, **kwargs: Any) -> dict[str, Any]:
        sheet_obj.Name = "01-STV-MCP-001:1"
        return {
            "ok": True,
            "sheet_naming": {"ok": True, "updated_count": 1, "sheets": [{"new_name": "01-STV-MCP-001:1"}]},
        }

    monkeypatch.setattr(server, "auto_layout_standard_views", _fake_auto_layout)

    out = server.inv_create_drawing(
        model_path="flange_c45.ipt",
        auto_layout_views=True,
        auto_name_sheet=True,
    )
    assert out["ok"] is True
    assert out["active_sheet_name"] == "01-STV-MCP-001:1"
    assert out["auto_name_sheet"] is True
    assert out["auto_name_pending"] is False


# ---------------------------------------------------------------------------
# 5. P1: inv_drawing_review SurfaceTextureSymbol KV-Border Audit & Warning
# ---------------------------------------------------------------------------


def test_drawing_review_surface_texture_border_audit_and_png_warning() -> None:
    """Verify SurfaceTextureSymbol KV-border violation detection and render_pdf_pngs warning."""

    def _make_structure(st_x: float, st_y: float) -> dict[str, Any]:
        return {
            "document_name": "flange_c45.idw",
            "is_assembly": False,
            "active_standard": "TCVN",
            "first_angle_projection": True,
            "decimal_marker_type": 41474,
            "model_properties": {
                "Subject": "Flange",
                "Part Number": "STV-MCP-001",
                "Material": "Thép C45 TCVN 1766-75",
                "GeneralTolerance": "TCVN 2263-1:2007-mk",
                "Mass_kg": 0.698,
            },
            "sheets": [
                {
                    "name": "01-STV-MCP-001:1",
                    "width_mm": 420.0,
                    "height_mm": 297.0,
                    "border_name": "KV",
                    "border_box_mm": {"left": 20.0, "bottom": 5.0, "right": 415.0, "top": 292.0},
                    "title_block_name": "KTM",
                    "title_block_box_mm": {"left": 230.0, "bottom": 5.0, "right": 415.0, "top": 60.0},
                    "views": [
                        {
                            "name": "VIEW1",
                            "scale": 1.0,
                            "box_mm": {"left": 90.0, "bottom": 170.0, "right": 210.0, "top": 250.0},
                        }
                    ],
                    "notes": [
                        {
                            "index": 1,
                            "text": "YÊU CẦU KỸ THUẬT: 1. Dung sai các kích thước còn lại cấp 12 theo TCVN 2263-1:2007-mk.",
                            "box_mm": {"left": 232.0, "bottom": 76.0, "right": 280.0, "top": 84.0},
                        }
                    ],
                    "parts_lists": [],
                    "dimension_count": 5,
                    "overridden_dimension_count": 0,
                    "dimension_texts": ["120", "80"],
                    "balloon_count": 0,
                    "fcf_count": 0,
                    "surface_texture_count": 1,
                    "surface_textures": [
                        {
                            "index": 1,
                            "majority": True,
                            "maximum_roughness": "3,2",
                            "position_mm": [st_x, st_y],
                            "box_mm": {
                                "left": st_x - 4.0,
                                "bottom": st_y - 2.0,
                                "right": st_x + 28.0,
                                "top": st_y + 12.0,
                            },
                        }
                    ],
                }
            ],
        }

    # Safe default position (370, 276) -> box right=398 <= 415, top=288 <= 292 -> PASS
    clean_rep = inv_drawing_review.evaluate_drawing_review(_make_structure(370.0, 276.0))
    assert clean_rep["status"] == "pass"
    assert clean_rep["score"] == 100

    # Crossing right/top KV border (405, 286) -> right=433 > 415, top=298 > 292 -> WARN
    bad_rep = inv_drawing_review.evaluate_drawing_review(_make_structure(405.0, 286.0))
    codes = [iss["code"] for iss in bad_rep["issues"]]
    assert "DRAWING_SURFACE_TEXTURE_BORDER_VIOLATION" in codes

    # Overlapping VIEW1 (150, 200) -> WARN
    ov_rep = inv_drawing_review.evaluate_drawing_review(_make_structure(150.0, 200.0))
    ov_codes = [iss["code"] for iss in ov_rep["issues"]]
    assert "DRAWING_SURFACE_TEXTURE_VIEW_OVERLAP" in ov_codes

    # Verify render_pdf_pngs=True without output_dir emits explicit warning
    out = inv_drawing_review.review_drawing(
        structure=_make_structure(370.0, 276.0),
        pdf_path="nonexistent_demo.pdf",
        output_dir=None,
        render_pdf_pngs=True,
    )
    assert out["pdf_audit"] is not None
    assert any("output_dir" in w for w in out["pdf_audit"].get("warnings", []))


# ---------------------------------------------------------------------------
# 6. P2: Exact Bijection Between server.registry and policy._EFFECTS
# ---------------------------------------------------------------------------


def test_policy_registry_exact_bijection() -> None:
    """Every registered MCP tool must exist in policy._EFFECTS and vice versa (zero stale entries)."""
    reg_names = set(server.registry.names())
    pol_names = set(policy._EFFECTS.keys())
    assert reg_names == pol_names, (
        f"Mismatch: missing_from_policy={sorted(reg_names - pol_names)}, "
        f"stale_in_policy={sorted(pol_names - reg_names)}"
    )
    assert policy._ACTIVE_DOCUMENT_WRITES.issubset(reg_names)
    assert policy._UNSUPPORTED_DOCUMENT_WRITES.issubset(reg_names)
    assert set(policy._NOTES.keys()).issubset(reg_names)


# ---------------------------------------------------------------------------
# 7. P2: Direct Unit Coverage for scripts/fastener_audit.py
# ---------------------------------------------------------------------------


def test_fastener_audit_direct_coverage() -> None:
    """Direct unit tests for fastener_audit helpers, head accommodation, and cylinder pairing."""
    assert fastener_audit.nominal_from_thread("M8x1.25") == 8.0
    assert fastener_audit.nominal_from_thread("invalid") is None

    m8_shcs = fastener_audit.head_dimensions("socket_cap", 8.0)
    assert m8_shcs == {"dk": 13.0, "k": 8.0}

    # Valid M8 socket cap counterbore (dk=13 + 0.5 clearance = 13.5, k=8 -> CBore Ø14.5 x 9.0)
    valid_feat = {
        "id": "CB_M8_OK",
        "parameters": {
            "diameter": 9.0,
            "thread": "M8",
            "headType": "socket_cap",
            "counterbore": {"diameter": 14.5, "depth": 9.0},
        },
    }
    parsed_ok = fastener_audit.parse_fastener_hole(valid_feat)
    assert parsed_ok is not None
    checks_ok = fastener_audit.audit_fastener_holes([parsed_ok])
    assert not any(c["status"] == "fail" for c in checks_ok)

    # Undersized counterbore (Ø12.0 < dk=13.0 for M8) must fail
    undersized_feat = {
        "id": "CB_M8_SMALL",
        "parameters": {
            "diameter": 9.0,
            "fastenerNominalMm": 8.0,
            "headType": "socket_cap",
            "counterbore": {"diameter": 12.0, "depth": 5.0},
        },
    }
    parsed_bad = fastener_audit.parse_fastener_hole(undersized_feat)
    assert parsed_bad is not None
    checks_bad = fastener_audit.audit_fastener_holes([parsed_bad])
    assert any(c["status"] == "fail" for c in checks_bad)

    # Coaxial two-step cylinder pairing into counterbore record
    cyls = [
        {"origin_mm": [45.0, 25.0, 0.0], "diameter_mm": 9.0, "axis": [0.0, 0.0, 1.0]},
        {"origin_mm": [45.0, 25.0, 5.0], "diameter_mm": 14.5, "axis": [0.0, 0.0, 1.0]},
    ]
    cbs = fastener_audit.counterbores_from_cylinders(cyls)
    assert len(cbs) == 1
    assert cbs[0]["main_diameter_mm"] == 9.0
    assert cbs[0]["sink_diameter_mm"] == 14.5


# ---------------------------------------------------------------------------
# 8. Regression: Prevent Duplicate View Overlay & Activate New Drawing
# ---------------------------------------------------------------------------


def test_create_drawing_activates_new_document(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify create_drawing_from_template explicitly calls drawing_doc.Activate()."""
    activated_calls: list[str] = []

    class _FakeSheet:
        Name = "BVCT:1"
        Size = 9993  # A3
        Orientation = 10242  # Landscape
        Width = 42.0
        Height = 29.7
        DrawingViews = _ComList([])
        Border = SimpleNamespace(Name="KV")
        TitleBlock = SimpleNamespace(Name="KTM")

        def Activate(self) -> None:
            activated_calls.append("sheet")

    sheet_obj = _FakeSheet()

    class _FakeDrawingDoc:
        DisplayName = "NewDrawing.idw"
        FullFileName = ""
        ActiveSheet = sheet_obj
        Sheets = _ComList([sheet_obj])

        def Activate(self) -> None:
            activated_calls.append("drawing_doc")
            app_obj.ActiveDocument = self

    new_doc = _FakeDrawingDoc()
    old_doc = SimpleNamespace(DisplayName="OldDrawing.idw", FullFileName="C:\\old.idw")
    app_obj = SimpleNamespace(
        ActiveDocument=old_doc,
        Documents=SimpleNamespace(Add=lambda doc_type, tpl, visible: new_doc),
    )

    monkeypatch.setattr(
        inv_drawing,
        "resolve_drawing_template",
        lambda app, template_path=None: {
            "template_path": "C:\\tpl\\TTCN-Arial - Inventor 2021.idw",
            "template_name": "TTCN-Arial - Inventor 2021.idw",
            "warnings": [],
        },
    )
    monkeypatch.setattr(
        inv_drawing,
        "_ensure_border_and_title_block",
        lambda doc, sh, preset, warnings: ("KV", "KTM"),
    )
    monkeypatch.setattr(
        inv_drawing,
        "_verify_tcvn_standard_and_projection",
        lambda doc, warnings: {"ok": True, "active_standard": "TCVN", "first_angle_projection": True},
    )

    doc_out, meta = inv_drawing.create_drawing_from_template(app_obj, create_visible=True)
    assert doc_out is new_doc
    assert "drawing_doc" in activated_calls
    assert app_obj.ActiveDocument is new_doc
    assert meta["activated_new_document"] is True


def test_auto_layout_standard_views_blocks_duplicate_overlay() -> None:
    """Verify auto_layout_standard_views blocks instead of stamping a second view grid on a populated sheet."""
    populated_sheet = SimpleNamespace(
        Name="15-LJT05.15:1",
        DrawingViews=_ComList([SimpleNamespace(Name="VIEW1"), SimpleNamespace(Name="VIEW2")]),
    )
    res = inv_drawing.auto_layout_standard_views(
        SimpleNamespace(),
        populated_sheet,
        SimpleNamespace(),
        model_size_mm=[72.0, 94.0, 66.0],
    )
    assert res["ok"] is False
    assert res["status"] == "blocked"
    assert res["error_code"] == "SHEET_ALREADY_HAS_VIEWS"
    assert res["existing_view_count"] == 2


def test_retrieve_model_dimensions_deduplicates_and_prunes_border_overflow() -> None:
    """Verify retrieve_model_dimensions removes same-view/cross-view duplicates and KV-border overflows."""
    deleted: list[str] = []

    class _Dim:
        def __init__(self, text: str, dim_type: int, x_cm: float, y_cm: float) -> None:
            self.DimensionType = dim_type
            self.Text = SimpleNamespace(
                Text=text,
                FormattedText=text,
                Origin=_Pt2(x_cm, y_cm),
            )
            self._label = f"{text}@{dim_type}"

        def Delete(self) -> None:
            deleted.append(self._label)

    # 60163 = kVerticalDimensionType, 60162 = kHorizontalDimensionType
    v1_dims = [
        _Dim("79", 60163, 7.0, 20.0),
        _Dim("79", 60163, 6.5, 20.0),
        _Dim("79", 60163, 6.0, 20.0),
        _Dim("79", 60163, 5.5, 20.0),
        _Dim("27", 60162, 10.0, 25.0),
        _Dim("27", 60162, 10.0, 26.0),
        _Dim("27", 60162, 10.0, 27.0),
        _Dim("72", 60162, 11.5, 27.5),
        _Dim("101,8", 60163, 15.0, 29.8),  # Y=298 mm > KV top=292 mm -> border overflow
    ]
    v2_dims = [
        _Dim("79", 60163, 21.0, 20.0),  # cross-view vertical height duplicate of VIEW1's 79
        _Dim("79", 60163, 20.5, 20.0),
        _Dim("66", 60162, 24.0, 28.0),
        _Dim("66", 60162, 24.0, 28.5),
        _Dim("46", 60162, 24.0, 27.0),
    ]

    v1 = SimpleNamespace(Name="VIEW1", ViewType=10501, ViewStyle=32258)
    v2 = SimpleNamespace(Name="VIEW2", ViewType=10502, ViewStyle=32258)

    arranged_batches: list[int] = []

    class _ObjCol:
        def __init__(self) -> None:
            self.items: list[Any] = []

        def Add(self, obj: Any) -> None:
            self.items.append(obj)

    class _DrawingDims:
        GeneralDimensions = SimpleNamespace(
            Retrieve=lambda view: _ComList(v1_dims if view.Name == "VIEW1" else v2_dims)
        )

        def Arrange(self, col: _ObjCol) -> None:
            arranged_batches.append(len(col.items))

    sheet = SimpleNamespace(
        Name="15-LJT05.15:1",
        Width=42.0,
        Height=29.7,
        Border=SimpleNamespace(
            RangeBox=SimpleNamespace(MinPoint=_Pt2(2.0, 0.5), MaxPoint=_Pt2(41.5, 29.2))
        ),
        DrawingViews=_ComList([v1, v2]),
        DrawingDimensions=_DrawingDims(),
    )
    app = SimpleNamespace(
        TransientObjects=SimpleNamespace(CreateObjectCollection=lambda: _ObjCol())
    )

    res = inv_drawing.retrieve_model_dimensions(app, sheet, arrange=True)
    assert res["ok"] is True
    assert res["raw_retrieved_count"] == 14
    assert res["deduplicated_count"] == 8
    assert res["border_pruned_count"] == 1
    assert res["retrieved_count"] == 5
    assert res["arranged"] is True
    assert arranged_batches == [6, 5]


def test_add_hole_notes_skips_section_deduplicates_sheet_and_staggers() -> None:
    """Verify add_hole_and_thread_notes skips section views, deduplicates text across views, and staggers anchors."""
    deleted_notes: list[str] = []

    class _Note:
        def __init__(self, text_val: str) -> None:
            self.Text = _FakeDimensionTextComObject(text_val, text_val)
            self.FormattedHoleThreadNote = text_val
            self.QuantityDefinition = 0

        def Delete(self) -> None:
            deleted_notes.append(self.FormattedHoleThreadNote)

    def _circle(cx_cm: float, cy_cm: float, label: str) -> Any:
        return SimpleNamespace(
            CurveType=int(CurveTypeEnum.kCircleCurve),
            EdgeType=0,
            CenterPoint=_Pt2(cx_cm, cy_cm),
            ModelGeometry=None,
            Segments=_ComList([SimpleNamespace(HiddenLine=False)]),
            _label=label,
        )

    v1 = SimpleNamespace(
        Name="VIEW1",
        ViewType=10501,
        ViewStyle=32258,
        DrawingCurves=lambda: _ComList([
            _circle(12.0, 20.0, "\u00d85 -15 DEEP / CBore \u00d810x6"),
            _circle(12.5, 20.2, "\u00d818H7 -40 DEEP"),
        ]),
    )
    v2 = SimpleNamespace(
        Name="VIEW2",
        ViewType=int(inv_drawing.DrawingViewTypeEnum.kProjectedDrawingViewType),
        ViewStyle=32258,
        DrawingCurves=lambda: _ComList([
            _circle(24.0, 20.0, "\u00d85 -15 DEEP / CBore \u00d810x6"),  # duplicate text across sheet
            _circle(25.0, 21.0, "\u00d86 THRU"),
        ]),
    )
    v_sec = SimpleNamespace(
        Name="A",
        ViewType=int(inv_drawing.DrawingViewTypeEnum.kSectionDrawingViewType),  # skipped automatically
        ViewStyle=32258,
        DrawingCurves=lambda: _ComList([
            _circle(12.0, 8.0, "\u00d85 -15 DEEP / CBore \u00d810x6"),
        ]),
    )

    class _HoleNotesCol:
        def Add(self, pos: Any, target: Any, *args: Any) -> Any:
            return _Note(target._label)

    sheet = SimpleNamespace(
        Name="15-LJT05.15:1",
        DrawingViews=_ComList([v1, v2, v_sec]),
        DrawingNotes=SimpleNamespace(HoleThreadNotes=_HoleNotesCol()),
        DrawingDimensions=SimpleNamespace(GeneralDimensions=_ComList([])),
    )
    app = SimpleNamespace(
        TransientGeometry=SimpleNamespace(CreatePoint2d=lambda x, y: _Pt2(x, y)),
    )

    res = inv_drawing.add_hole_and_thread_notes(app, sheet, deduplicate_hole_dimensions=False)
    assert res["ok"] is True
    assert res["notes_added_count"] == 3
    assert res["deduplicated_notes_count"] == 1
    assert deleted_notes == ["\u00d85 -15 DEEP / CBore \u00d810x6"]
    assert all(n["view"] != "A" for n in res["notes"])

    # Verify the two close holes on VIEW1 were staggered apart (no collision)
    p0 = res["notes"][0]["position_mm"]
    p1 = res["notes"][1]["position_mm"]
    assert abs(p0[0] - p1[0]) >= 36.0 or abs(p0[1] - p1[1]) >= 14.0


