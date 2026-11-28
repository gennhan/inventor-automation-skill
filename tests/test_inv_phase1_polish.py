"""Phase 1.5 surgical polish mocked unit tests (no live Inventor COM required)."""

from __future__ import annotations

import importlib.util
import struct
import sys
import zlib
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "scripts"
MCP_SERVER_PATH = REPO_ROOT / "mcp-server" / "server.py"

if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import inv_connect
import inv_document_data
import inv_hole_features
import inv_review
import inv_sketch_quality
from inv_enums import (
    ConstraintStatusEnum,
    DocumentTypeEnum,
    HealthStatusEnum,
    ObjectTypeEnum,
    PartFeatureExtentDirectionEnum,
)


class _OneBasedCollection:
    """Minimal 1-based Inventor COM collection mock."""

    def __init__(self, items: list[Any] | None = None) -> None:
        self._items: list[Any] = list(items or [])

    @property
    def Count(self) -> int:
        return len(self._items)

    def Item(self, idx: int) -> Any:
        if idx < 1 or idx > len(self._items):
            raise IndexError(f"1-based index {idx} out of range for count={len(self._items)}")
        return self._items[idx - 1]


def _write_non_blank_png(path: Path) -> None:
    """Write a minimal valid 4x4 RGBA PNG with two distinct colors."""
    width, height = 4, 4
    rows = []
    for y in range(height):
        row = bytearray([0])
        for x in range(width):
            if (x + y) % 2 == 0:
                row.extend((40, 120, 220, 255))
            else:
                row.extend((220, 220, 220, 255))
        rows.append(bytes(row))
    raw = b"".join(rows)

    def _chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    png = (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", ihdr)
        + _chunk(b"IDAT", zlib.compress(raw))
        + _chunk(b"IEND", b"")
    )
    path.write_bytes(png)


def test_hole_auto_flips_direction_on_driver_lost(monkeypatch: pytest.MonkeyPatch) -> None:
    """WorkPlane hole with HealthStatus==11780 (driver_lost) deletes and retries ONCE flipped."""
    deleted_features: list[str] = []
    attempted_dir_codes: list[int] = []

    class _FakeHoleFeature:
        def __init__(self, name: str, health: int) -> None:
            self.Name = name
            self.HealthStatus = health

        def Delete(self) -> None:
            deleted_features.append(self.Name)

    class _FakeHoleFeatures:
        def __init__(self, fail_both: bool = False) -> None:
            self.fail_both = fail_both

        def AddDrilledByThroughAllExtent(
            self, _placement: Any, _dia_cm: float, dir_code: int
        ) -> _FakeHoleFeature:
            attempted_dir_codes.append(dir_code)
            if self.fail_both:
                return _FakeHoleFeature(f"Hole_{len(attempted_dir_codes)}", 11780)
            if dir_code == int(PartFeatureExtentDirectionEnum.kNegativeExtentDirection):
                return _FakeHoleFeature("Hole_Bad", int(HealthStatusEnum.kDriverLostHealth))
            return _FakeHoleFeature("Hole_Good", int(HealthStatusEnum.kUpToDateHealth))

    def _make_env(fail_both: bool = False) -> tuple[Any, Any]:
        hole_feats = _FakeHoleFeatures(fail_both=fail_both)
        comp_def = SimpleNamespace(Features=SimpleNamespace(HoleFeatures=hole_feats))
        part_doc = SimpleNamespace(
            DocumentType=int(DocumentTypeEnum.kPartDocumentObject),
            ComponentDefinition=comp_def,
            DisplayName="Plate.ipt",
            Update2=lambda _accept=True: True,
        )
        txn = SimpleNamespace(End=lambda: None, Abort=lambda: None)
        app = SimpleNamespace(
            ActiveDocument=part_doc,
            TransactionManager=SimpleNamespace(StartTransaction=lambda _d, _n: txn),
        )
        return app, part_doc

    monkeypatch.setattr(
        inv_hole_features,
        "_create_sketch_hole_placement",
        lambda *_a, **_kw: (object(), "HoleSketch1", "WorkPlane1"),
    )
    monkeypatch.setattr(
        inv_hole_features,
        "update_and_verify_part",
        lambda _doc, feat: {
            "ok": feat.HealthStatus == int(HealthStatusEnum.kUpToDateHealth),
            "feature_health_code": feat.HealthStatus,
            "feature_health": (
                "up_to_date"
                if feat.HealthStatus == int(HealthStatusEnum.kUpToDateHealth)
                else "driver_lost"
            ),
        },
    )

    # Case 1: negative fails with driver_lost -> deletes & retries positive -> succeeds
    app, part_doc = _make_env(fail_both=False)
    feat, result = inv_hole_features.create_drilled_hole(
        app,
        part_doc,
        [20.0, 15.0],
        8.0,
        through=True,
        plane="WorkPlane1",
        direction="negative",
        feature_name="MountHole",
    )
    assert feat.HealthStatus == int(HealthStatusEnum.kUpToDateHealth)
    assert deleted_features == ["MountHole"]
    assert attempted_dir_codes == [
        int(PartFeatureExtentDirectionEnum.kNegativeExtentDirection),
        int(PartFeatureExtentDirectionEnum.kPositiveExtentDirection),
    ]
    assert result["feature_evidence"]["direction_auto_flipped"] is True
    assert result["feature_evidence"]["direction"] == "positive"

    # Case 2: both directions fail with driver_lost -> retries only ONCE and keeps unhealthy status
    deleted_features.clear()
    attempted_dir_codes.clear()
    app2, part_doc2 = _make_env(fail_both=True)
    feat2, result2 = inv_hole_features.create_drilled_hole(
        app2,
        part_doc2,
        [20.0, 15.0],
        8.0,
        through=True,
        plane="WorkPlane1",
        direction="negative",
        feature_name="FailHole",
    )
    assert len(attempted_dir_codes) == 2
    assert feat2.HealthStatus == int(HealthStatusEnum.kDriverLostHealth)
    assert result2["feature_evidence"]["direction_auto_flipped"] is False


def test_point_only_hole_center_sketch_passes_with_role() -> None:
    """Point-only HoleFeatures sketches pass cleanly with sketch_role='hole_center_points'."""
    hole_pt_1 = SimpleNamespace(Type=int(ObjectTypeEnum.kSketchPointObject), HoleCenter=True)
    hole_pt_2 = SimpleNamespace(Type=int(ObjectTypeEnum.kSketchPointObject), HoleCenter=True)

    # Real Inventor COM behavior: SketchEntities is empty while SketchPoints has center points
    sketch_com_style = SimpleNamespace(
        Name="HolePlacementSketch",
        ConstraintStatus=int(ConstraintStatusEnum.kUnderConstrainedConstraintStatus),
        HealthStatus=int(HealthStatusEnum.kUpToDateHealth),
        GeometricConstraints=_OneBasedCollection([]),
        DimensionConstraints=_OneBasedCollection([]),
        SketchEntities=_OneBasedCollection([]),
        SketchPoints=_OneBasedCollection([hole_pt_1, hole_pt_2]),
        Profiles=_OneBasedCollection([]),
    )

    rec = inv_sketch_quality.inspect_sketch(sketch_com_style, check_profiles=True)
    assert rec["status"] == "pass"
    assert rec["sketch_role"] == "hole_center_points"
    assert rec["open_loop_detected"] is False
    assert rec["entity_counts"]["points"] == 2
    assert rec["entity_counts"]["lines"] == 0

    # Also works when a mock places kSketchPointObject directly inside SketchEntities
    sketch_entities_style = SimpleNamespace(
        Name="HolePlacementSketchMock",
        ConstraintStatus=int(ConstraintStatusEnum.kUnderConstrainedConstraintStatus),
        HealthStatus=int(HealthStatusEnum.kUpToDateHealth),
        GeometricConstraints=_OneBasedCollection([]),
        DimensionConstraints=_OneBasedCollection([]),
        SketchEntities=_OneBasedCollection([hole_pt_1]),
        Profiles=_OneBasedCollection([]),
    )
    rec2 = inv_sketch_quality.inspect_sketch(sketch_entities_style, check_profiles=True)
    assert rec2["status"] == "pass"
    assert rec2["sketch_role"] == "hole_center_points"
    assert rec2["open_loop_detected"] is False


def test_capture_view_png_hides_and_restores_work_feature_visibility(tmp_path: Path) -> None:
    """capture_view_png suppresses UserWorkPlanes/Axes/Points during SaveAsBitmap and always restores."""
    observed_during_save: dict[str, bool] = {}

    obj_vis = SimpleNamespace(
        UserWorkPlanes=True,
        UserWorkAxes=True,
        UserWorkPoints=False,
    )
    doc = SimpleNamespace(
        ObjectVisibility=obj_vis,
        SelectSet=SimpleNamespace(Clear=lambda: None),
        Activate=lambda: None,
    )

    def _save_as_bitmap(path_str: str, _w: int, _h: int) -> None:
        observed_during_save["UserWorkPlanes"] = obj_vis.UserWorkPlanes
        observed_during_save["UserWorkAxes"] = obj_vis.UserWorkAxes
        observed_during_save["UserWorkPoints"] = obj_vis.UserWorkPoints
        _write_non_blank_png(Path(path_str))

    active_view = SimpleNamespace(
        Camera=SimpleNamespace(Fit=lambda: None, ApplyWithoutTransition=lambda: None),
        SaveAsBitmap=_save_as_bitmap,
    )
    app = SimpleNamespace(
        SilentOperation=False,
        ActiveDocument=doc,
        ActiveView=active_view,
    )

    out_png = tmp_path / "clean_iso.png"
    res = inv_review.capture_view_png(
        app,
        out_png,
        width=4,
        height=4,
        doc=doc,
        fit=True,
        workspace_root=tmp_path,
    )
    assert res["ok"] is True
    assert observed_during_save == {
        "UserWorkPlanes": False,
        "UserWorkAxes": False,
        "UserWorkPoints": False,
    }
    assert obj_vis.UserWorkPlanes is True
    assert obj_vis.UserWorkAxes is True
    assert obj_vis.UserWorkPoints is False

    # Verify restoration even when SaveAsBitmap raises an exception
    active_view.SaveAsBitmap = MagicMock(side_effect=RuntimeError("bitmap failure"))
    with pytest.raises(RuntimeError, match="bitmap failure"):
        inv_review.capture_view_png(
            app,
            tmp_path / "fail_iso.png",
            width=4,
            height=4,
            doc=doc,
            fit=True,
            workspace_root=tmp_path,
        )
    assert obj_vis.UserWorkPlanes is True
    assert obj_vis.UserWorkAxes is True
    assert obj_vis.UserWorkPoints is False


def test_tcvn_subject_auto_fill_and_ttcn_template_priority(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """set_tcvn_metadata auto-populates Subject=title (PropId=3), MCP exposes subject, and TTCN-Arial wins."""

    class _FakeProp:
        def __init__(self, name: str, prop_id: int, value: Any = "") -> None:
            self.Name = name
            self.PropId = prop_id
            self.Value = value

    class _FakeSummarySet:
        Name = inv_document_data.PROPERTY_SET_SUMMARY_NAME
        InternalName = inv_document_data.PROPERTY_SET_SUMMARY_FMTID

        def __init__(self) -> None:
            self._props = [
                _FakeProp("Title", 2, ""),
                _FakeProp("Subject", 3, ""),
            ]

        @property
        def Count(self) -> int:
            return len(self._props)

        def Item(self, key: int | str) -> _FakeProp:
            if isinstance(key, int):
                return self._props[key - 1]
            for p in self._props:
                if p.Name.lower() == key.lower():
                    return p
            raise KeyError(key)

        def ItemByPropId(self, prop_id: int) -> _FakeProp:
            for p in self._props:
                if p.PropId == prop_id:
                    return p
            raise KeyError(prop_id)

    summary_set = _FakeSummarySet()
    doc = SimpleNamespace(
        DisplayName="Bracket.ipt",
        PropertySets=_OneBasedCollection([summary_set]),
    )

    # Omitting subject while passing title auto-fills Subject = title
    res1 = inv_document_data.set_tcvn_metadata(doc, title="GIA DO TRUC")
    assert res1["ok"] is True
    assert summary_set.ItemByPropId(2).Value == "GIA DO TRUC"
    assert summary_set.ItemByPropId(3).Value == "GIA DO TRUC"

    # Explicit subject overrides title
    res2 = inv_document_data.set_tcvn_metadata(doc, title="GIA DO TRUC", subject="CUM TRUC CHINH")
    assert res2["ok"] is True
    assert summary_set.ItemByPropId(2).Value == "GIA DO TRUC"
    assert summary_set.ItemByPropId(3).Value == "CUM TRUC CHINH"

    # Verify MCP inv_set_properties schema exposes subject
    spec = importlib.util.spec_from_file_location("inv_mcp_server_polish_check", MCP_SERVER_PATH)
    assert spec is not None and spec.loader is not None
    server_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(server_mod)
    reg = server_mod.build_registry()
    entry = reg.get("inv_set_properties")
    assert entry is not None
    assert "subject" in entry.input_schema["properties"]

    # Verify resolve_metric_templates prioritizes TTCN-Arial - Inventor 2021.idw over Metric/ISO.idw
    monkeypatch.delenv("INV_DRAWING_TEMPLATE", raising=False)
    metric_dir = tmp_path / "Metric"
    metric_dir.mkdir(parents=True)
    (metric_dir / "Standard (mm).ipt").write_text("", encoding="utf-8")
    (metric_dir / "Standard (mm).iam").write_text("", encoding="utf-8")
    (metric_dir / "ISO.idw").write_text("", encoding="utf-8")
    ttcn_idw = tmp_path / "TTCN-Arial - Inventor 2021.idw"
    ttcn_idw.write_text("", encoding="utf-8")

    resolved = inv_connect.resolve_metric_templates(
        templates_root=tmp_path,
        allow_public_fallback=False,
    )
    assert resolved["ready"] is True
    assert Path(resolved["templates"]["drawing_idw"]) == ttcn_idw
