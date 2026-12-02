"""Unit tests for Phase 3B-1 Delivery/Pack-and-Go, Safe File Rename/Copy, Weldments & GD&T Parity Closure.

All Inventor COM objects are mocked in-memory (no live Inventor session required).
Verifies:
1. ``inv_delivery``: dependency graph collection, native PackAndGoComponent & staged copy fallback,
   audit matrix, ZIP archiving, neutral manufacturing deliverables (STEP/PDF/flat-pattern DXF),
   BOM CSV + traceability, ``delivery_manifest.json`` with SHA-256 checksums, workspace boundary
   guards, and Major 25 vs Major >= 31 ``replace_bom_view`` capability gating.
2. ``inv_file_rename``: ``{Property}`` templates, Windows reserved/illegal filename guards,
   collision rejection, ``dry_run=True`` preview, single/batch ``.ipt`` rename-copy with SHA-256
   & geometry verification + ``Part Number`` sync, and topological assembly tree rename/clone
   (``.iam`` + ``.ipt`` + ``.idw``) updating references via ``ComponentOccurrence.Replace`` and
   ``FileDescriptor.ReplaceReference`` + ``Update2(True)`` with zero broken links.
3. ``inv_weldment``: Weldment assembly creation & active conversion (SubType GUID
   ``{28EC8354-9024-440F-A8A2-0E0E55D635B0}``), 5 parametric structural profiles (``mm -> cm``),
   3D frame member generation & 4x4 placement, grouped cut-list extraction + CSV export, and
   ``WeldmentComponentDefinition`` weld bead (``cm -> mm``) / cosmetic weld / preparations /
   machining inspection.
4. ``inv_gdt_annotation`` parity closure: ``normalize_gdt_options``, ``get_gdt_style_options``,
   ``configure_gdt_style_options`` (standard, First-Angle, comma decimal, text height ``mm -> cm``,
   arrowhead & FCF styles), and ``copy_gdt_annotations`` (dry-run, sheet-to-sheet transfer, and
   isolated ``.idw`` copy preserving source SHA-256 immutability).
5. Exact MCP tool registration (109 total tools), conditional policy effects, and ZERO
   ``Effect.UNKNOWN`` tools across the entire registry.
"""

from __future__ import annotations

import csv
import hashlib
import json
import math
import shutil
import sys
import zipfile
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

import inv_delivery  # noqa: E402
import inv_enums  # noqa: E402
import inv_file_rename  # noqa: E402
import inv_gdt_annotation  # noqa: E402
import inv_weldment  # noqa: E402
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

    def PutMatrixData(self, cells: list[float]) -> None:
        assert len(cells) == 16
        self._cells = [float(v) for v in cells]

    def GetMatrixData(self) -> list[float]:
        return list(self._cells)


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
    def __init__(self, name: str, internal_name: str, props: list[MockProperty] | None = None) -> None:
        super().__init__(props or [])
        self.Name = name
        self.DisplayName = name
        self.InternalName = internal_name

    def Add(self, value: Any, name: str) -> MockProperty:  # type: ignore[override]
        prop = MockProperty(name, value)
        self._items.append(prop)
        return prop


def _make_property_sets(
    *,
    part_number: str = "PN-001",
    description: str = "Component",
    material: str = "Steel C45",
    title: str = "Bracket",
    user_props: dict[str, Any] | None = None,
) -> MockComCollection:
    summary = MockPropertySet(
        inv_enums.PROPERTY_SET_SUMMARY_NAME,
        inv_enums.PROPERTY_SET_SUMMARY_FMTID,
        [MockProperty("Title", title, 2), MockProperty("Subject", title, 3)],
    )
    design = MockPropertySet(
        inv_enums.PROPERTY_SET_DESIGN_TRACKING_NAME,
        inv_enums.PROPERTY_SET_DESIGN_TRACKING_FMTID,
        [
            MockProperty("Part Number", part_number, 5),
            MockProperty("Stock Number", "STK-01", 55),
            MockProperty("Description", description, 29),
            MockProperty("Material", material, 20),
        ],
    )
    user = MockPropertySet(
        inv_enums.PROPERTY_SET_USER_DEFINED_NAME,
        inv_enums.PROPERTY_SET_USER_DEFINED_FMTID,
        [MockProperty(k, v) for k, v in (user_props or {}).items()],
    )
    return MockComCollection([summary, design, user])


class MockNameValueMap:
    def __init__(self) -> None:
        self.Value: dict[str, Any] = {}

    @property
    def Count(self) -> int:
        return len(self.Value)

    def Add(self, key: str, val: Any) -> None:
        self.Value[str(key)] = val

    def Name(self, idx: int) -> str:
        return list(self.Value.keys())[idx - 1]


class MockFileDescriptor:
    def __init__(
        self,
        full_file_name: str,
        *,
        missing: bool = False,
        library_name: str = "",
        file_type: int = int(inv_enums.FileTypeEnum.kPartFileType),
    ) -> None:
        self.FullFileName = full_file_name
        self.ResolvedFullFileName = full_file_name
        self.ReferenceMissing = missing
        self.ReferenceReplaced = False
        self.LibraryName = library_name
        self.ReferencedFileType = file_type
        self.replace_calls: list[str] = []

    def ReplaceReference(self, new_full_name: str) -> None:
        self.replace_calls.append(new_full_name)
        self.FullFileName = new_full_name
        self.ResolvedFullFileName = new_full_name
        self.ReferenceReplaced = True
        self.ReferenceMissing = not Path(new_full_name).is_file()


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# ---------------------------------------------------------------------------
# 1. inv_delivery Tests: Dependency Graph, Pack-and-Go, Release Package & Major Gate
# ---------------------------------------------------------------------------


def test_delivery_dependency_graph_pack_and_go_native_fallback_and_zip(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    src_dir = ws / "src_project"
    src_dir.mkdir(parents=True)

    asm_file = src_dir / "FrameAsm.iam"
    part_file = src_dir / "Rail.ipt"
    sm_file = src_dir / "Cover_SM.ipt"
    drw_file = src_dir / "FrameAsm.idw"
    asm_file.write_bytes(b"IAM-MAIN-CONTENT")
    part_file.write_bytes(b"IPT-RAIL-CONTENT")
    sm_file.write_bytes(b"IPT-SM-CONTENT")
    drw_file.write_bytes(b"IDW-DRAWING-CONTENT")

    part_doc = SimpleNamespace(
        DocumentType=int(inv_enums.DocumentTypeEnum.kPartDocumentObject),
        DisplayName="Rail.ipt",
        FullFileName=str(part_file),
        SubType=inv_enums.MODELING_PART_SUBTYPE_GUID,
        PropertySets=_make_property_sets(part_number="RAIL-01", description="Main Rail"),
    )
    sm_doc = SimpleNamespace(
        DocumentType=int(inv_enums.DocumentTypeEnum.kPartDocumentObject),
        DisplayName="Cover_SM.ipt",
        FullFileName=str(sm_file),
        SubType=inv_enums.SHEET_METAL_SUBTYPE_GUID,
        DocumentSubType=SimpleNamespace(DocumentSubTypeID=inv_enums.SHEET_METAL_SUBTYPE_GUID),
        PropertySets=_make_property_sets(part_number="COV-01", description="Sheet Cover"),
    )
    asm_doc = SimpleNamespace(
        DocumentType=int(inv_enums.DocumentTypeEnum.kAssemblyDocumentObject),
        DisplayName="FrameAsm.iam",
        FullFileName=str(asm_file),
        AllReferencedDocuments=MockComCollection([part_doc, sm_doc]),
        ReferencedDocumentDescriptors=MockComCollection([]),
        File=SimpleNamespace(
            ReferencedFileDescriptors=MockComCollection(
                [MockFileDescriptor(str(part_file)), MockFileDescriptor(str(sm_file))]
            )
        ),
        ComponentDefinition=SimpleNamespace(
            Occurrences=MockComCollection(
                [
                    SimpleNamespace(
                        Name="Rail:1",
                        BOMStructure=int(inv_enums.BOMStructureEnum.kNormalBOMStructure),
                        Definition=SimpleNamespace(Document=part_doc),
                    ),
                    SimpleNamespace(
                        Name="Cover_SM:1",
                        BOMStructure=int(inv_enums.BOMStructureEnum.kNormalBOMStructure),
                        Definition=SimpleNamespace(Document=sm_doc),
                    ),
                ]
            ),
            BOM=None,
        ),
    )
    app = SimpleNamespace(
        ActiveDocument=asm_doc,
        SilentOperation=False,
        SoftwareVersion=SimpleNamespace(Major=25, Minor=0),
        DesignProjectManager=SimpleNamespace(ActiveDesignProject=None),
    )

    # 1. Dependency graph discovers parts, sheet metal child, and associated .idw
    graph = inv_delivery.collect_dependency_graph(asm_doc, include_drawings=True)
    assert len(graph["dependencies"]) == 2
    assert len(graph["associated_drawings"]) == 1
    assert Path(graph["associated_drawings"][0]).name == "FrameAsm.idw"
    assert len(graph["sheet_metal_children"]) == 1

    # 2. Native PackAndGoComponent mock path
    pg_calls: list[dict[str, Any]] = []

    class MockPackAndGo:
        def __init__(self, src: str, dest: str) -> None:
            self.SourceFile = src
            self.DestinationFolder = dest
            self.ProjectFile = ""
            self.KeepFolderHierarchy = True
            self.SkipLibraries = False
            self.SkipStyles = True
            self.SkipTemplates = True
            self.IncludeLinkedFiles = True
            self._extra: list[str] = []
            self.TotalNumberOfFiles = 0

        def SearchForReferencedFiles(self, _r: list[Any], _m: list[Any]) -> tuple[list[str], list[str]]:
            return [str(part_file), str(sm_file)], []

        def AddFilesToPackage(self, files: list[str]) -> None:
            self._extra.extend(files)

        def CreatePackage(self, overwrite: bool) -> None:
            dest_dir = Path(self.DestinationFolder)
            dest_dir.mkdir(parents=True, exist_ok=True)
            all_files = [Path(self.SourceFile), part_file, sm_file, *(Path(p) for p in self._extra)]
            for f in all_files:
                shutil.copy2(f, dest_dir / f.name)
            self.TotalNumberOfFiles = len(all_files)
            pg_calls.append({"overwrite": overwrite, "count": len(all_files), "keep_hierarchy": self.KeepFolderHierarchy})

    native_out = ws / "pack_native"
    res_native = inv_delivery.pack_and_go(
        app,
        asm_doc,
        native_out,
        include_drawings=True,
        flatten=True,
        create_zip=True,
        workspace_root=ws,
        pack_and_go_factory=lambda: SimpleNamespace(CreatePackAndGo=lambda s, d: MockPackAndGo(s, d)),
    )
    assert res_native["ok"] is True
    assert res_native["status"] == "pass"
    assert res_native["backend"] == "inventor_pack_and_go"
    assert res_native["fallback_used"] is False
    assert res_native["produced_count"] == 4
    assert pg_calls[-1]["keep_hierarchy"] is False
    assert res_native["zip_archive"] is not None
    zip_path = Path(res_native["zip_archive"]["path"])
    assert zip_path.is_file()
    with zipfile.ZipFile(zip_path) as zf:
        assert set(zf.namelist()) >= {"FrameAsm.iam", "Rail.ipt", "Cover_SM.ipt", "FrameAsm.idw"}

    # 3. Staged fallback when PackAndGoComponent is unavailable
    def _fail_factory() -> Any:
        raise RuntimeError("PackAndGoComponent COM registration unavailable in headless test")

    staged_out = ws / "pack_staged"
    res_staged = inv_delivery.pack_and_go(
        app,
        asm_doc,
        staged_out,
        include_drawings=True,
        fallback_policy="stage_dependencies",
        workspace_root=ws,
        pack_and_go_factory=_fail_factory,
    )
    assert res_staged["ok"] is True
    assert res_staged["status"] == "pilot"
    assert res_staged["fallback_used"] is True
    assert res_staged["backend"] == "inventor_staged_dependencies"
    assert Path(res_staged["manifest"]).is_file()
    assert res_staged["missing_dependencies"] == []

    # 4. Strict blocked policy refuses fallback copy
    blocked_out = ws / "pack_blocked"
    res_blocked = inv_delivery.pack_and_go(
        app,
        asm_doc,
        blocked_out,
        fallback_policy="blocked",
        workspace_root=ws,
        pack_and_go_factory=_fail_factory,
    )
    assert res_blocked["ok"] is False
    assert res_blocked["status"] == "blocked"
    assert res_blocked["fallback_used"] is False

    # 5. Workspace boundary guard rejects output outside CAD-Workspace
    with pytest.raises(ValueError, match="outside the allowed CAD workspace"):
        inv_delivery.pack_and_go(app, asm_doc, tmp_path / "outside_dir", workspace_root=ws)


def test_delivery_release_package_manifest_checksums_and_bom_traceability(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = tmp_path / "ws"
    src_dir = ws / "design"
    src_dir.mkdir(parents=True)

    asm_file = src_dir / "Unit.iam"
    sm_file = src_dir / "Panel.ipt"
    drw_file = src_dir / "Unit.idw"
    asm_file.write_bytes(b"IAM-UNIT")
    sm_file.write_bytes(b"IPT-PANEL-SM")
    drw_file.write_bytes(b"IDW-UNIT")

    sm_doc = SimpleNamespace(
        DocumentType=int(inv_enums.DocumentTypeEnum.kPartDocumentObject),
        DisplayName="Panel.ipt",
        FullFileName=str(sm_file),
        SubType=inv_enums.SHEET_METAL_SUBTYPE_GUID,
        DocumentSubType=SimpleNamespace(DocumentSubTypeID=inv_enums.SHEET_METAL_SUBTYPE_GUID),
        PropertySets=_make_property_sets(part_number="PNL-01", description="Top Panel"),
    )
    drw_doc = SimpleNamespace(
        DocumentType=int(inv_enums.DocumentTypeEnum.kDrawingDocumentObject),
        DisplayName="Unit.idw",
        FullFileName=str(drw_file),
        Close=lambda _skip=True: None,
    )
    asm_doc = SimpleNamespace(
        DocumentType=int(inv_enums.DocumentTypeEnum.kAssemblyDocumentObject),
        DisplayName="Unit.iam",
        FullFileName=str(asm_file),
        AllReferencedDocuments=MockComCollection([sm_doc]),
        ReferencedDocumentDescriptors=MockComCollection([]),
        File=SimpleNamespace(ReferencedFileDescriptors=MockComCollection([MockFileDescriptor(str(sm_file))])),
        ComponentDefinition=SimpleNamespace(
            Occurrences=MockComCollection(
                [
                    SimpleNamespace(
                        Name="Panel:1",
                        BOMStructure=int(inv_enums.BOMStructureEnum.kNormalBOMStructure),
                        Definition=SimpleNamespace(Document=sm_doc),
                    )
                ]
            ),
            BOM=None,
        ),
    )
    app = SimpleNamespace(
        ActiveDocument=asm_doc,
        SilentOperation=False,
        SoftwareVersion=SimpleNamespace(Major=25, Minor=0),
        Documents=SimpleNamespace(Open=lambda p, _vis=False: drw_doc),
    )

    def _fake_export(payload_bytes: bytes):
        def _fn(_app: Any, _doc: Any, out_path: Any, **_kw: Any) -> dict[str, Any]:
            p = Path(out_path)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(payload_bytes)
            return {"ok": True, "output_path": str(p), "size_bytes": len(payload_bytes), "sha256": _sha256(p)}
        return _fn

    monkeypatch.setattr(inv_delivery, "export_step", _fake_export(b"ISO-10303-21;STEP"))
    monkeypatch.setattr(inv_delivery, "export_pdf", _fake_export(b"%PDF-1.7-UNIT"))
    monkeypatch.setattr(inv_delivery, "export_flat_pattern_dxf", _fake_export(b"0\nSECTION\nDXF"))

    out_dir = ws / "release_v1"
    res = inv_delivery.build_release_package(
        app,
        asm_doc,
        out_dir,
        export_step_file=True,
        step_protocol="AP242",
        export_pdf_file=True,
        export_sheet_metal_flat_dxf=True,
        export_bom_csv=True,
        create_zip=True,
        workspace_root=ws,
        pack_and_go_factory=lambda: (_ for _ in ()).throw(RuntimeError("headless")),
    )
    assert res["ok"] is True
    assert res["neutral_export_count"] == 3
    formats = {item["format"] for item in res["neutral_exports"]}
    assert formats == {"STEP", "PDF", "FLAT_PATTERN_DXF"}
    assert all(len(item["sha256"]) == 64 for item in res["neutral_exports"])
    assert res["bom_csv"]["ok"] is True
    assert res["bom_csv"]["row_count"] == 1
    assert res["bom_traceability"]["status"] == "pass"
    manifest_path = Path(res["manifest_path"])
    assert manifest_path.is_file()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["source"]["sha256"] == _sha256(asm_file)
    assert Path(res["zip_archive"]["path"]).is_file()


def test_delivery_replace_bom_view_major_25_vs_major_31() -> None:
    # Inventor 2021 (Major 25): clean capability_gap skip notice
    app_25 = SimpleNamespace(
        SoftwareVersion=SimpleNamespace(Major=25, Minor=0),
        SilentOperation=False,
        ActiveDocument=None,
    )
    res_25 = inv_delivery.replace_bom_view(app_25, source_view_name="Structured", target_view_type="parts_only")
    assert res_25["ok"] is False
    assert res_25["skipped"] is True
    assert res_25["status"] == "capability_gap"
    assert res_25["detected_major"] == 25
    assert res_25["required_major"] == 31
    assert res_25["capability_gap"]["requested_capability"] == "replace_bom_view"

    # Inventor 2027 (Major 31): executes native BOMViews.ReplaceBOMView
    calls: list[tuple[Any, ...]] = []

    def _replace_bom_view(src: str, dst: str, opts: dict[str, Any] | None = None) -> Any:
        calls.append((src, dst, opts))
        return SimpleNamespace(Name=dst)

    asm_doc = SimpleNamespace(
        DocumentType=int(inv_enums.DocumentTypeEnum.kAssemblyDocumentObject),
        ComponentDefinition=SimpleNamespace(
            BOM=SimpleNamespace(BOMViews=SimpleNamespace(ReplaceBOMView=_replace_bom_view))
        ),
    )
    app_31 = SimpleNamespace(
        SoftwareVersion=SimpleNamespace(Major=31, Minor=0),
        SilentOperation=False,
        ActiveDocument=asm_doc,
    )
    res_31 = inv_delivery.replace_bom_view(
        app_31,
        asm_doc,
        source_view_name="Structured",
        target_view_name="Parts Only",
    )
    assert res_31["ok"] is True
    assert res_31["skipped"] is False
    assert res_31["status"] == "pass"
    assert res_31["replaced_view_name"] == "Parts Only"
    assert len(calls) == 1


# ---------------------------------------------------------------------------
# 2. inv_file_rename Tests: Dry-Run, Collisions, Part Copy & Assembly Tree Clone
# ---------------------------------------------------------------------------


def test_file_rename_plan_templates_collisions_and_reserved_names(tmp_path: Path) -> None:
    assert inv_file_rename.template_fields("{Part Number}_{Title}") == ["Part Number", "Title"]
    with pytest.raises(ValueError, match="simple property placeholders"):
        inv_file_rename.template_fields("{Part.Name}")

    assert inv_file_rename.is_valid_filename("STV_001.ipt") is True
    assert inv_file_rename.is_valid_filename("CON.ipt") is False
    assert inv_file_rename.is_valid_filename("bad:name.ipt") is False

    entries = [
        {"path": str(tmp_path / "A.ipt"), "properties": {"Part Number": "STV-01", "Title": "Shaft"}},
        {"path": str(tmp_path / "B.ipt"), "properties": {"Part Number": "STV-01", "Title": "Shaft"}},  # duplicate!
        {"path": str(tmp_path / "C.ipt"), "properties": {"Part Number": "CON", "Title": ""}},          # missing Title
        {"path": str(tmp_path / "D.txt"), "properties": {"Part Number": "STV-04", "Title": "Doc"}},    # unsupported ext
    ]
    plans = inv_file_rename.plan_renames(entries, template="{Part Number}_{Title}")
    assert plans[0]["status"] == "blocked" and "conflict" in plans[0]["reason"].lower()
    assert plans[1]["status"] == "blocked" and "conflict" in plans[1]["reason"].lower()
    assert plans[2]["status"] == "blocked" and "Missing properties" in plans[2]["reason"]
    assert plans[3]["status"] == "blocked" and "Unsupported" in plans[3]["reason"]

    # Prefix/suffix + explicit mapping mode
    entries_ok = [
        {"path": str(tmp_path / "Shaft.ipt"), "properties": {}},
        {"path": str(tmp_path / "Housing.ipt"), "properties": {}},
    ]
    plans_ok = inv_file_rename.plan_renames(
        entries_ok,
        prefix="REV2_",
        suffix="_V2",
        mapping={"Housing.ipt": "Housing_Final.ipt"},
        output_dir=tmp_path / "out",
    )
    assert [p["status"] for p in plans_ok] == ["planned", "planned"]
    assert plans_ok[0]["new_name"] == "REV2_Shaft_V2.ipt"
    assert plans_ok[1]["new_name"] == "Housing_Final.ipt"


def test_rename_copy_parts_dry_run_collision_and_part_number_sync(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    src_dir = ws / "src"
    src_dir.mkdir(parents=True)
    part_a = src_dir / "Bracket.ipt"
    part_a.write_bytes(b"IPT-BRACKET-BINARY")
    orig_hash = _sha256(part_a)

    plans = [{"source": str(part_a), "new_name": "STV_Bracket_Rev2.ipt", "status": "planned"}]
    out_dir = ws / "copied_parts"

    # 1. Dry-run does NOT create target directory on disk
    dry = inv_file_rename.rename_copy_parts(
        None, plans, out_dir, dry_run=True, sync_part_number=True, workspace_root=ws
    )
    assert dry["ok"] is True
    assert dry["dry_run"] is True
    assert not out_dir.exists()
    assert dry["path_map"][0]["new_name"] == "STV_Bracket_Rev2.ipt"

    # 2. Execution with mocked Inventor COM verifying geometry & syncing Part Number
    prop_sets_by_path: dict[str, MockComCollection] = {}

    def _make_part_doc(path_str: str) -> Any:
        ps = prop_sets_by_path.setdefault(path_str, _make_property_sets(part_number="OLD-PN"))
        return SimpleNamespace(
            DocumentType=int(inv_enums.DocumentTypeEnum.kPartDocumentObject),
            DisplayName=Path(path_str).name,
            FullFileName=path_str,
            PropertySets=ps,
            ComponentDefinition=SimpleNamespace(
                SurfaceBodies=MockComCollection(
                    [SimpleNamespace(IsSolid=True, RangeBox=MockBox((0.0, 0.0, 0.0), (10.0, 5.0, 2.0)))]
                ),
                MassProperties=SimpleNamespace(Volume=100.0, Mass=0.785, Area=160.0),
            ),
            Update2=lambda _accept=True: True,
            Save=lambda: None,
            Close=lambda _skip=True: None,
        )

    app = SimpleNamespace(
        SilentOperation=False,
        TransactionManager=MockTransactionManager(),
        Documents=SimpleNamespace(
            Count=0,
            Item=lambda _i: None,
            Open=lambda p, _vis=False: _make_part_doc(p),
        ),
    )

    res = inv_file_rename.rename_copy_parts(
        app,
        plans,
        out_dir,
        dry_run=False,
        sync_part_number=True,
        verify_geometry=True,
        workspace_root=ws,
    )
    assert res["ok"] is True
    assert res["status"] == "review_required"
    copied = out_dir / "STV_Bracket_Rev2.ipt"
    assert copied.is_file()
    assert _sha256(part_a) == orig_hash  # source completely immutable
    assert res["outputs"][0]["part_number_synced"] == "STV_Bracket_Rev2"
    assert Path(res["manifest"]).is_file()

    # 3. Collision rejected when target already exists and overwrite=False
    dry_col = inv_file_rename.rename_copy_parts(
        None, plans, out_dir, dry_run=True, overwrite=False, workspace_root=ws
    )
    assert dry_col["ok"] is False
    assert len(dry_col["collisions"]) == 1
    with pytest.raises(FileExistsError, match="collision"):
        inv_file_rename.rename_copy_parts(
            app, plans, out_dir, dry_run=False, overwrite=False, workspace_root=ws
        )


def test_rename_copy_assembly_topological_and_reference_replacement(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    src_dir = ws / "asm_src"
    src_dir.mkdir(parents=True)

    part1 = src_dir / "Pin.ipt"
    asm1 = src_dir / "Joint.iam"
    drw1 = src_dir / "Joint.idw"
    part1.write_bytes(b"IPT-PIN")
    asm1.write_bytes(b"IAM-JOINT")
    drw1.write_bytes(b"IDW-JOINT")

    hashes_before = {p: _sha256(p) for p in (part1, asm1, drw1)}

    plans = [
        {"source": str(asm1), "new_name": "Joint_V2.iam", "status": "planned"},
        {"source": str(part1), "new_name": "Pin_V2.ipt", "status": "planned"},
        {"source": str(drw1), "new_name": "Joint_V2.idw", "status": "planned"},
    ]
    deps_map = {
        str(part1.resolve()): [],
        str(asm1.resolve()): [str(part1.resolve())],
        str(drw1.resolve()): [str(asm1.resolve())],
    }

    # Verify cycle detection fails loudly
    with pytest.raises(ValueError, match="Circular reference"):
        inv_file_rename.validate_reference_graph(
            asm1,
            [{"source": str(asm1.resolve()), "new_name": "A.iam"}, {"source": str(part1.resolve()), "new_name": "P.ipt"}],
            {str(asm1.resolve()): [str(part1.resolve())], str(part1.resolve()): [str(asm1.resolve())]},
        )

    out_dir = ws / "asm_v2"

    # 1. Dry-run verifies topological order: Pin.ipt -> Joint.iam -> Joint.idw
    dry = inv_file_rename.rename_copy_assembly(
        None,
        asm1,
        plans,
        out_dir,
        dry_run=True,
        workspace_root=ws,
        dependencies_override=deps_map,
    )
    assert dry["ok"] is True
    assert dry["dry_run"] is True
    assert not out_dir.exists()
    assert [Path(p).name for p in dry["topological_order"]] == ["Pin.ipt", "Joint.iam", "Joint.idw"]
    assert len(dry["reference_update_plan"]) == 2

    # 2. Live mocked execution: ComponentOccurrence.Replace on .iam + FileDescriptor.ReplaceReference on .idw
    occ_replace_log: list[tuple[str, bool]] = []
    drw_fd = MockFileDescriptor(str(asm1.resolve()), file_type=int(inv_enums.FileTypeEnum.kAssemblyFileType))
    saved_docs: list[str] = []

    def _open_copy(path_str: str, _vis: bool = False) -> Any:
        p = Path(path_str)
        ext = p.suffix.casefold()
        ps = _make_property_sets(part_number="OLD")
        if ext == ".iam":
            occ = SimpleNamespace(
                Name="Pin:1",
                Definition=SimpleNamespace(Document=SimpleNamespace(FullFileName=str(part1.resolve()))),
                Replace=lambda new_p, rep_all=True: occ_replace_log.append((new_p, rep_all)),
            )
            return SimpleNamespace(
                DocumentType=int(inv_enums.DocumentTypeEnum.kAssemblyDocumentObject),
                DisplayName=p.name,
                FullFileName=str(p),
                PropertySets=ps,
                ComponentDefinition=SimpleNamespace(Occurrences=MockComCollection([occ])),
                File=SimpleNamespace(ReferencedFileDescriptors=MockComCollection([])),
                ReferencedDocumentDescriptors=MockComCollection([]),
                Update2=lambda _a=True: True,
                Save=lambda: saved_docs.append(p.name),
                Close=lambda _skip=True: None,
            )
        if ext == ".idw":
            return SimpleNamespace(
                DocumentType=int(inv_enums.DocumentTypeEnum.kDrawingDocumentObject),
                DisplayName=p.name,
                FullFileName=str(p),
                PropertySets=ps,
                File=SimpleNamespace(ReferencedFileDescriptors=MockComCollection([drw_fd])),
                ReferencedDocumentDescriptors=MockComCollection([]),
                Update2=lambda _a=True: True,
                Save=lambda: saved_docs.append(p.name),
                Close=lambda _skip=True: None,
            )
        return SimpleNamespace(
            DocumentType=int(inv_enums.DocumentTypeEnum.kPartDocumentObject),
            DisplayName=p.name,
            FullFileName=str(p),
            PropertySets=ps,
            Update2=lambda _a=True: True,
            Save=lambda: saved_docs.append(p.name),
            Close=lambda _skip=True: None,
        )

    app = SimpleNamespace(
        SilentOperation=False,
        TransactionManager=MockTransactionManager(),
        Documents=SimpleNamespace(Count=0, Item=lambda _i: None, Open=_open_copy),
    )

    res = inv_file_rename.rename_copy_assembly(
        app,
        asm1,
        plans,
        out_dir,
        dry_run=False,
        sync_part_number=True,
        workspace_root=ws,
        dependencies_override=deps_map,
    )
    assert res["ok"] is True
    assert res["status"] == "review_required"
    assert len(occ_replace_log) == 1
    assert Path(occ_replace_log[0][0]).name == "Pin_V2.ipt"
    assert occ_replace_log[0][1] is True
    assert len(drw_fd.replace_calls) == 1
    assert Path(drw_fd.replace_calls[0]).name == "Joint_V2.iam"
    assert drw_fd.ReferenceMissing is False
    assert set(saved_docs) == {"Pin_V2.ipt", "Joint_V2.iam", "Joint_V2.idw"}
    for orig_path, orig_digest in hashes_before.items():
        assert _sha256(orig_path) == orig_digest
    assert Path(res["manifest"]).is_file()


# ---------------------------------------------------------------------------
# 3. inv_weldment Tests: Creation, Structural Profiles (mm -> cm), Cut-List & Inspection
# ---------------------------------------------------------------------------


def test_weldment_create_convert_and_all_five_profile_sections(tmp_path: Path) -> None:
    tpl_dir = tmp_path / "Templates" / "Metric"
    tpl_dir.mkdir(parents=True)
    weld_tpl = tpl_dir / "Weldment (ISO).iam"
    weld_tpl.write_bytes(b"WELDMENT-TEMPLATE")

    class MockWeldDoc:
        def __init__(self, subtype: str) -> None:
            self.DocumentType = int(inv_enums.DocumentTypeEnum.kAssemblyDocumentObject)
            self.DisplayName = "Frame.iam"
            self.FullFileName = ""
            self._subtype = subtype
            self.UnitsOfMeasure = SimpleNamespace(
                LengthUnits=int(inv_enums.UnitsTypeEnum.kMillimeterLengthUnits),
                AngleUnits=int(inv_enums.UnitsTypeEnum.kDegreeAngleUnits),
                MassUnits=int(inv_enums.UnitsTypeEnum.kKilogramMassUnits),
            )
            self.ComponentDefinition = SimpleNamespace(
                Type=int(inv_enums.ObjectTypeEnum.kWeldmentComponentDefinitionObject),
                WeldBeadMaterial=None,
            )
            self.MaterialAssets = MockComCollection([SimpleNamespace(Name="Mild Steel", DisplayName="Mild Steel")])

        @property
        def SubType(self) -> str:
            return self._subtype

        @SubType.setter
        def SubType(self, val: str) -> None:
            self._subtype = val

        @property
        def DocumentSubType(self) -> Any:
            return SimpleNamespace(DocumentSubTypeID=self._subtype)

    created_doc = MockWeldDoc(inv_enums.WELDMENT_ASSEMBLY_SUBTYPE_GUID)
    active_std_asm = MockWeldDoc(inv_enums.ASSEMBLY_SUBTYPE_GUID)
    active_std_asm.ComponentDefinition.Type = 0

    app = SimpleNamespace(
        SilentOperation=False,
        ActiveDocument=active_std_asm,
        FileOptions=SimpleNamespace(TemplatesPath=str(tmp_path / "Templates")),
        SoftwareVersion=SimpleNamespace(Major=25, Minor=0),
        Documents=SimpleNamespace(Add=lambda _dt, _tpl, _vis=True: created_doc),
    )

    # 1. Create new Weldment assembly from Weldment (ISO).iam
    doc_new, meta_new = inv_weldment.create_weldment_assembly(app, weld_bead_material="Mild Steel")
    assert meta_new["ok"] is True
    assert meta_new["is_weldment"] is True
    assert meta_new["subtype_guid"] == inv_enums.WELDMENT_ASSEMBLY_SUBTYPE_GUID
    assert meta_new["template_path"].endswith("Weldment (ISO).iam")
    assert meta_new["weld_bead_material"] == "Mild Steel"
    assert doc_new is created_doc

    # 2. Convert active standard .iam to Weldment via SubType GUID
    doc_conv, meta_conv = inv_weldment.create_weldment_assembly(app, convert_active=True)
    assert meta_conv["ok"] is True
    assert meta_conv["converted_from_assembly"] is True
    assert doc_conv.SubType == inv_enums.WELDMENT_ASSEMBLY_SUBTYPE_GUID

    # 3. Validate all 5 standard structural profile cross-sections & areas (mm^2)
    rhs = inv_weldment.compute_profile_section_geometry("rectangular_tube", {"width_mm": 60, "height_mm": 40, "wall_thickness_mm": 3})
    assert rhs["area_mm2"] == pytest.approx(60 * 40 - 54 * 34)
    assert rhs["designation"] == "RHS 60x40x3"

    pipe = inv_weldment.compute_profile_section_geometry("round_pipe", {"outer_diameter_mm": 48.3, "wall_thickness_mm": 3.2})
    assert pipe["is_circular"] is True
    assert pipe["area_mm2"] == pytest.approx(math.pi / 4.0 * (48.3**2 - 41.9**2), rel=1e-4)

    ang = inv_weldment.compute_profile_section_geometry("angle_l", {"leg_a_mm": 50, "leg_b_mm": 50, "thickness_mm": 5})
    assert ang["area_mm2"] == pytest.approx((50 + 50 - 5) * 5)

    chan = inv_weldment.compute_profile_section_geometry("channel_u", {"height_mm": 100, "flange_width_mm": 46, "web_thickness_mm": 4.5, "flange_thickness_mm": 7.6})
    assert chan["area_mm2"] == pytest.approx(100 * 4.5 + 2 * (46 - 4.5) * 7.6)

    ibeam = inv_weldment.compute_profile_section_geometry("i_beam", {"height_mm": 120, "flange_width_mm": 64, "web_thickness_mm": 4.4, "flange_thickness_mm": 6.3})
    assert ibeam["area_mm2"] == pytest.approx(2 * 64 * 6.3 + (120 - 12.6) * 4.4)

    with pytest.raises(ValueError, match="wall_thickness_mm"):
        inv_weldment.compute_profile_section_geometry("square_tube", {"width_mm": 20, "wall_thickness_mm": 10})


def test_weldment_structural_members_mm_to_cm_cut_list_and_inspection(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    tpl_dir = tmp_path / "Templates" / "Metric"
    tpl_dir.mkdir(parents=True)
    (tpl_dir / "Standard (mm).ipt").write_bytes(b"IPT-TPL")

    sketch_lines_cm: list[tuple[tuple[float, float], tuple[float, float]]] = []
    extrude_lengths_cm: list[float] = []
    placed_occurrences: list[Any] = []
    saved_part_docs: dict[str, Any] = {}

    def _make_member_part_doc() -> Any:
        props = _make_property_sets(part_number="MEM", description="Member", material="Steel CT38")

        class MockSketchLines:
            def AddByTwoPoints(self, p1: MockPoint, p2: MockPoint) -> Any:
                sketch_lines_cm.append(((p1.X, p1.Y), (p2.X, p2.Y)))
                return SimpleNamespace(StartSketchPoint=p1, EndSketchPoint=p2)

        class MockExtrudeDef:
            def SetDistanceExtent(self, dist_cm: float, _dir: int) -> None:
                extrude_lengths_cm.append(dist_cm)

        class MockExtrudes:
            def CreateExtrudeDefinition(self, _prof: Any, _op: int) -> MockExtrudeDef:
                return MockExtrudeDef()

            def Add(self, _defn: Any) -> Any:
                return SimpleNamespace(Name="Extrusion1")

        part_doc = SimpleNamespace(
            DocumentType=int(inv_enums.DocumentTypeEnum.kPartDocumentObject),
            DisplayName="Member.ipt",
            FullFileName="",
            PropertySets=props,
            UnitsOfMeasure=SimpleNamespace(
                LengthUnits=int(inv_enums.UnitsTypeEnum.kMillimeterLengthUnits),
                AngleUnits=int(inv_enums.UnitsTypeEnum.kDegreeAngleUnits),
                MassUnits=int(inv_enums.UnitsTypeEnum.kKilogramMassUnits),
            ),
            ComponentDefinition=SimpleNamespace(
                WorkPlanes=MockComCollection([SimpleNamespace(Name="YZ"), SimpleNamespace(Name="XZ"), SimpleNamespace(Name="XY")]),
                Sketches=SimpleNamespace(
                    Add=lambda _plane: SimpleNamespace(
                        Name="Sketch1",
                        SketchLines=MockSketchLines(),
                        SketchCircles=SimpleNamespace(AddByCenterRadius=lambda _c, _r: None),
                        Profiles=SimpleNamespace(AddForSolid=lambda: SimpleNamespace()),
                    )
                ),
                Features=SimpleNamespace(ExtrudeFeatures=MockExtrudes()),
                MassProperties=SimpleNamespace(Mass=2.4),
            ),
            Update2=lambda _a=True: True,
            Close=lambda _s=True: None,
        )

        def _save_as(path_str: str, _copy: bool = False) -> None:
            p = Path(path_str)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(b"IPT-MEMBER")
            part_doc.FullFileName = str(p)
            part_doc.DisplayName = p.name
            saved_part_docs[str(p)] = part_doc

        part_doc.SaveAs = _save_as
        return part_doc

    def _add_occurrence(file_path: str, matrix: MockMatrix) -> Any:
        ref_doc = saved_part_docs[str(file_path)]
        occ = SimpleNamespace(
            Name=f"{Path(file_path).stem}:1",
            Grounded=False,
            Suppressed=False,
            Transformation=matrix,
            Definition=SimpleNamespace(Document=ref_doc),
            MassProperties=SimpleNamespace(Mass=2.4),
        )
        placed_occurrences.append(occ)
        return occ

    weld_beads = MockComCollection(
        [
            SimpleNamespace(
                Name="FilletWeld1",
                BeadLength=12.5,  # 125.0 mm
                WeldInfo="Fillet 5mm",
                BeadFaces=MockComCollection([object(), object()]),
                EndFaces=MockComCollection([object()]),
                SideFaces=MockComCollection([object()]),
            )
        ]
    )
    cosmetic_welds = MockComCollection(
        [
            SimpleNamespace(
                Name="CosmeticWeld1",
                WeldInfo="Butt weld",
                Edges=MockComCollection([object()]),
                Definition=SimpleNamespace(Area=3.5),  # 350.0 mm^2
            )
        ]
    )

    weld_doc = SimpleNamespace(
        DocumentType=int(inv_enums.DocumentTypeEnum.kAssemblyDocumentObject),
        DisplayName="TableFrame.iam",
        FullFileName=str(ws / "TableFrame.iam"),
        SubType=inv_enums.WELDMENT_ASSEMBLY_SUBTYPE_GUID,
        DocumentSubType=SimpleNamespace(DocumentSubTypeID=inv_enums.WELDMENT_ASSEMBLY_SUBTYPE_GUID),
        ComponentDefinition=SimpleNamespace(
            Type=int(inv_enums.ObjectTypeEnum.kWeldmentComponentDefinitionObject),
            Occurrences=SimpleNamespace(
                Add=_add_occurrence,
                Count=0,  # dynamically read via wrapper below
                Item=lambda i: placed_occurrences[i - 1],
            ),
            Welds=SimpleNamespace(WeldBeads=weld_beads, CosmeticWelds=cosmetic_welds),
            Preparations=SimpleNamespace(Edit=lambda: None, ExitEdit=lambda: None),
            Machining=SimpleNamespace(Edit=lambda: None, ExitEdit=lambda: None),
            WeldBeadMaterial=SimpleNamespace(DisplayName="Mild Steel"),
            Features=MockComCollection(
                [SimpleNamespace(Name="ChamferPrep1", Suppressed=False, HealthStatus=int(inv_enums.HealthStatusEnum.kUpToDateHealth))]
            ),
        ),
        Update2=lambda _a=True: True,
    )

    class DynamicOccCol:
        @property
        def Count(self) -> int:
            return len(placed_occurrences)

        def Item(self, idx: int) -> Any:
            return placed_occurrences[idx - 1]

        def Add(self, fp: str, mat: MockMatrix) -> Any:
            return _add_occurrence(fp, mat)

    weld_doc.ComponentDefinition.Occurrences = DynamicOccCol()

    app = SimpleNamespace(
        SilentOperation=False,
        ActiveDocument=weld_doc,
        TransactionManager=MockTransactionManager(),
        FileOptions=SimpleNamespace(TemplatesPath=str(tmp_path / "Templates")),
        SoftwareVersion=SimpleNamespace(Major=25, Minor=0),
        Documents=SimpleNamespace(Add=lambda _dt, _tpl, _vis=False: _make_member_part_doc()),
        TransientGeometry=SimpleNamespace(
            CreatePoint2d=lambda x, y: MockPoint(x, y, 0.0),
            CreatePoint=lambda x, y, z: MockPoint(x, y, z),
            CreateVector=lambda x, y, z: MockVector(x, y, z),
            CreateMatrix=lambda: MockMatrix(),
        ),
    )

    # Create 4 frame members: 2x 500mm rails + 2x 300mm posts (RHS 40x40x3)
    segments = [
        {"start_mm": [0.0, 0.0, 0.0], "end_mm": [500.0, 0.0, 0.0], "name": "Rail_Front"},
        {"start_mm": [0.0, 300.0, 0.0], "end_mm": [500.0, 300.0, 0.0], "name": "Rail_Back"},
        {"start_mm": [0.0, 0.0, 0.0], "end_mm": [0.0, 300.0, 0.0], "name": "Post_Left"},
        {"start_mm": [500.0, 0.0, 0.0], "end_mm": [500.0, 300.0, 0.0], "name": "Post_Right"},
    ]
    res = inv_weldment.create_structural_member(
        app,
        weld_doc,
        profile_type="square_tube",
        dimensions_mm={"width_mm": 40.0, "wall_thickness_mm": 3.0},
        segments_mm=segments,
        miter_start_deg=45.0,
        miter_end_deg=45.0,
        material_name="Steel CT38",
        output_dir=ws / "members",
        workspace_root=ws,
    )
    assert res["ok"] is True
    assert res["member_count"] == 4
    assert res["total_length_mm"] == pytest.approx(1600.0)
    # Verify mm -> cm conversion on extrusion lengths (500 mm -> 50.0 cm, 300 mm -> 30.0 cm)
    assert extrude_lengths_cm == [pytest.approx(50.0), pytest.approx(50.0), pytest.approx(30.0), pytest.approx(30.0)]
    # Verify sketch half-width 20 mm -> 2.0 cm
    assert any(math.isclose(abs(p1[0]), 2.0, abs_tol=1e-6) for p1, _p2 in sketch_lines_cm)
    # Verify 4th member translation X=500 mm -> 50.0 cm in 4x4 matrix
    assert placed_occurrences[3].Transformation.GetMatrixData()[3] == pytest.approx(50.0)

    # Extract grouped cut-list: should collapse into 2 unique rows (qty=2 each)
    cut_list = inv_weldment.extract_cut_list(weld_doc, group_identical=True)
    assert cut_list["ok"] is True
    assert cut_list["unique_item_count"] == 2
    assert cut_list["total_member_count"] == 4
    assert cut_list["total_length_mm"] == pytest.approx(1600.0)
    assert [row["length_mm"] for row in cut_list["items"]] == [pytest.approx(500.0), pytest.approx(300.0)]
    assert [row["quantity"] for row in cut_list["items"]] == [2, 2]
    assert cut_list["items"][0]["miter_start_deg"] == pytest.approx(45.0)

    # Export cut-list CSV inside workspace
    csv_out = ws / "cut_list.csv"
    csv_res = inv_weldment.export_cut_list_csv(cut_list, csv_out, workspace_root=ws)
    assert csv_res["ok"] is True
    assert csv_res["row_count"] == 2
    assert len(csv_res["sha256"]) == 64
    with csv_out.open("r", encoding="utf-8-sig") as fh:
        rows = list(csv.DictReader(fh))
    assert len(rows) == 2

    # Inspect weldment: weld beads (12.5 cm -> 125.0 mm), cosmetic welds (3.5 cm^2 -> 350.0 mm^2)
    audit = inv_weldment.inspect_weldment(weld_doc)
    assert audit["ok"] is True
    assert audit["is_weldment"] is True
    assert audit["welds_available"] is True
    assert audit["preparations_available"] is True
    assert audit["machining_available"] is True
    assert audit["weld_bead_count"] == 1
    assert audit["total_weld_bead_length_mm"] == pytest.approx(125.0)
    assert audit["cosmetic_welds"][0]["area_mm2"] == pytest.approx(350.0)
    assert audit["has_structural_members"] is True


# ---------------------------------------------------------------------------
# 4. GD&T Style Options & Copy Parity Closure Tests (sw_gdt_options + sw_gdt_copy)
# ---------------------------------------------------------------------------


def _make_mock_gdt_drawing_app(tmp_path: Path) -> tuple[Any, Any, Path]:
    idw_path = tmp_path / "Bracket.idw"
    idw_path.write_bytes(b"IDW-ORIGINAL-SOURCE")

    text_style_tcvn = SimpleNamespace(Name="TCVN 2.5", Font="Arial", FontSize=0.25, Bold=False, Italic=False)
    text_style_iso = SimpleNamespace(Name="ISO 3.5", Font="ISOCPEUR", FontSize=0.35, Bold=False, Italic=False)

    leader_style_tcvn = SimpleNamespace(
        Name="TCVN Leader",
        ArrowheadType=int(inv_enums.ArrowheadTypeEnum.kFilledArrowheadType),
        ArrowheadSize=0.3,
        ArrowheadHeight=0.1,
        LineWeight=0.025,
        AllAroundSymbolDiameter=0.3,
    )
    fcf_style_tcvn = SimpleNamespace(
        Name="TCVN FCF",
        LinearUnits=int(inv_enums.UnitsTypeEnum.kMillimeterLengthUnits),
        DecimalMarkerType=int(inv_enums.DecimalMarkerTypeEnum.kCommaDecimalMarker),
        LeadingZeroDisplay=True,
        TrailingZeroDisplay=False,
        ScaleToTextHeight=True,
        Size=0.5,
        WhiteSpace=0.1,
        MergeSymbol=False,
        MergeTolerance=False,
        MergeDatum=False,
        AlignCellsVertically=True,
        AllowTolerance2=False,
        AttachLeaderToCorner=False,
        TextStyle=text_style_tcvn,
        LeaderStyle=leader_style_tcvn,
    )

    fcf_styles = MockComCollection([fcf_style_tcvn])

    def _copy_fcf(new_name: str) -> Any:
        cloned = SimpleNamespace(**{k: v for k, v in vars(fcf_style_tcvn).items() if k != "Copy"})
        cloned.Name = new_name
        fcf_styles.Add(cloned)
        return cloned

    fcf_style_tcvn.Copy = _copy_fcf

    obj_defaults = SimpleNamespace(FeatureControlFrameStyle=fcf_style_tcvn)
    std_tcvn = SimpleNamespace(
        Name="TCVN",
        InternationalStandardReference=int(inv_enums.DraftingStandardEnum.kISO_DraftingStandard),
        FirstAngleProjection=True,
        DecimalMarkerType=int(inv_enums.DecimalMarkerTypeEnum.kCommaDecimalMarker),
        LinearUnits=int(inv_enums.UnitsTypeEnum.kMillimeterLengthUnits),
        ExcludeCharacters="I,O,Q",
        ActiveObjectDefaults=obj_defaults,
    )
    std_iso = SimpleNamespace(
        Name="ISO",
        InternationalStandardReference=int(inv_enums.DraftingStandardEnum.kISO_DraftingStandard),
        FirstAngleProjection=False,
        DecimalMarkerType=int(inv_enums.DecimalMarkerTypeEnum.kPeriodDecimalMarker),
        LinearUnits=int(inv_enums.UnitsTypeEnum.kMillimeterLengthUnits),
        ExcludeCharacters="I,O,Q",
        ActiveObjectDefaults=obj_defaults,
    )

    styles_mgr = SimpleNamespace(
        ActiveStandardStyle=std_tcvn,
        StandardStyles=MockComCollection([std_tcvn, std_iso]),
        FeatureControlFrameStyles=fcf_styles,
        TextStyles=MockComCollection([text_style_tcvn, text_style_iso]),
        LeaderStyles=MockComCollection([leader_style_tcvn]),
        SurfaceTextureStyles=MockComCollection([]),
        DimensionStyles=MockComCollection([]),
    )

    def _make_sheet(name: str, *, populate: bool = False) -> Any:
        created_fcfs: list[Any] = []
        created_datums: list[Any] = []
        created_surfaces: list[Any] = []
        created_notes: list[Any] = []

        if populate:
            row1 = SimpleNamespace(
                GeometricCharacteristic=int(inv_enums.GeometricCharacteristicEnum.kPerpendicularity),
                Tolerance="\u00d80,05\u24c2",
                LowerTolerance="",
                DatumOne="A",
                DatumTwo="",
                DatumThree="",
            )
            created_fcfs.append(
                SimpleNamespace(
                    Position=MockPoint(12.0, 15.0),  # 120 mm, 150 mm
                    Leader=SimpleNamespace(
                        AllNodes=MockComCollection(
                            [SimpleNamespace(Position=MockPoint(12.0, 15.0)), SimpleNamespace(Position=MockPoint(10.0, 14.0))]
                        )
                    ),
                    FeatureControlFrameRows=MockComCollection([row1]),
                    AllAroundSymbol=False,
                    DatumIdentifier="",
                    Notes="",
                )
            )
            created_datums.append(
                SimpleNamespace(
                    Datum="A",
                    Position=MockPoint(8.0, 10.0),  # 80 mm, 100 mm
                    Leader=SimpleNamespace(
                        AllNodes=MockComCollection(
                            [SimpleNamespace(Position=MockPoint(8.0, 10.0)), SimpleNamespace(Position=MockPoint(7.0, 9.0))]
                        )
                    ),
                )
            )
            created_surfaces.append(
                SimpleNamespace(
                    Position=MockPoint(14.0, 12.0),  # 140 mm, 120 mm
                    Leader=SimpleNamespace(
                        AllNodes=MockComCollection(
                            [SimpleNamespace(Position=MockPoint(14.0, 12.0)), SimpleNamespace(Position=MockPoint(13.0, 11.0))]
                        )
                    ),
                    SurfaceTextureType=int(inv_enums.SurfaceTextureTypeEnum.kMaterialRemovalRequiredSurfaceType),
                    MaximumRoughness="1,6",
                    AllAroundSymbol=False,
                    Majority=False,
                    ProductionMethod="",
                    SamplingLength="",
                    MachiningAllowance="",
                )
            )

        class MockRowsCol(MockComCollection):
            def Add(self, char_enum: int, tol: str, ltol: str, d1: str, d2: str, d3: str) -> Any:  # type: ignore[override]
                r = SimpleNamespace(
                    GeometricCharacteristic=char_enum,
                    Tolerance=tol,
                    LowerTolerance=ltol,
                    DatumOne=d1,
                    DatumTwo=d2,
                    DatumThree=d3,
                )
                self._items.append(r)
                return r

        class MockFcfCol(MockComCollection):
            def CreateFeatureControlFrameRows(self) -> MockRowsCol:
                return MockRowsCol([])

            def Add(self, pts: Any, rows: Any, all_around: bool, datum_id: str, notes: str, *_extra: Any) -> Any:  # type: ignore[override]
                obj = SimpleNamespace(
                    LeaderPoints=pts,
                    FeatureControlFrameRows=rows,
                    AllAroundSymbol=all_around,
                    DatumIdentifier=datum_id,
                    Notes=notes,
                )
                self._items.append(obj)
                return obj

        class MockDatumCol(MockComCollection):
            def Add(self, pts: Any, label: str, *_extra: Any) -> Any:  # type: ignore[override]
                obj = SimpleNamespace(LeaderPoints=pts, Datum=label, DatumIdentifier=label, Leader=SimpleNamespace(ArrowheadType=0))
                self._items.append(obj)
                return obj

        class MockSurfaceCol(MockComCollection):
            def Add(self, pts: Any, stype: int, force_tail: bool, majority: bool, all_around: bool, max_r: str, *_rest: Any) -> Any:  # type: ignore[override]
                obj = SimpleNamespace(
                    LeaderPoints=pts,
                    SurfaceTextureType=stype,
                    MaximumRoughness=max_r,
                    AllAroundSymbol=all_around,
                    Majority=majority,
                )
                self._items.append(obj)
                return obj

        class MockLeaderNotesCol(MockComCollection):
            def Add(self, pts: Any, text: str, *_extra: Any) -> Any:  # type: ignore[override]
                obj = SimpleNamespace(LeaderPoints=pts, Text=text, Leader=SimpleNamespace(ArrowheadType=0))
                self._items.append(obj)
                return obj

        return SimpleNamespace(
            Name=name,
            DrawingViews=MockComCollection([]),
            FeatureControlFrames=MockFcfCol(created_fcfs),
            DatumIdentifierSymbols=MockDatumCol(created_datums),
            SurfaceTextureSymbols=MockSurfaceCol(created_surfaces),
            DrawingNotes=SimpleNamespace(LeaderNotes=MockLeaderNotesCol(created_notes)),
        )

    sheet1 = _make_sheet("Sheet:1", populate=True)
    sheet2 = _make_sheet("Sheet:2", populate=False)
    dwg_doc = SimpleNamespace(
        DocumentType=int(inv_enums.DocumentTypeEnum.kDrawingDocumentObject),
        DisplayName="Bracket.idw",
        FullFileName=str(idw_path),
        StylesManager=styles_mgr,
        ActiveSheet=sheet1,
        Sheets=MockComCollection([sheet1, sheet2]),
        Update2=lambda _a=True: True,
        Save=lambda: None,
        Close=lambda _s=True: None,
    )

    def _open_copy_doc(copy_path: str, _vis: bool = False) -> Any:
        copy_sheet = _make_sheet("Sheet:1", populate=False)
        return SimpleNamespace(
            DocumentType=int(inv_enums.DocumentTypeEnum.kDrawingDocumentObject),
            DisplayName=Path(copy_path).name,
            FullFileName=copy_path,
            StylesManager=styles_mgr,
            ActiveSheet=copy_sheet,
            Sheets=MockComCollection([copy_sheet]),
            Update2=lambda _a=True: True,
            Save=lambda: Path(copy_path).write_bytes(b"IDW-COPY-WITH-GDT"),
            Close=lambda _s=True: None,
        )

    app = SimpleNamespace(
        SilentOperation=False,
        ActiveDocument=dwg_doc,
        TransactionManager=MockTransactionManager(),
        Documents=SimpleNamespace(Open=_open_copy_doc),
        TransientGeometry=SimpleNamespace(CreatePoint2d=lambda x, y: MockPoint(x, y, 0.0)),
        TransientObjects=SimpleNamespace(CreateObjectCollection=lambda: MockComCollection([])),
    )
    return app, dwg_doc, idw_path


def test_gdt_options_normalization_and_style_read_configure(tmp_path: Path) -> None:
    # 1. Structured GD&T options validation (sw_gdt_options parity)
    norm = inv_gdt_annotation.normalize_gdt_options(
        {
            "zone_shape": "diameter",
            "projected_zone_mm": 12.0,
            "free_state": True,
            "reciprocity": True,
            "combination": "CZ",
        },
        characteristic="position",
        tolerance_mm=0.1,
        diameter_zone=True,
        material_condition="M",
    )
    assert norm["normalized"]["combination"] == "CZ"
    assert norm["modifier_bitmask"] & int(inv_enums.MaterialRemovalModifierEnum.kReciprocityModifier)
    assert int(inv_enums.FeatureControlFrameAdditionalSymbolsEnum.kCommonZone) in norm["additional_symbol_enums"]

    with pytest.raises(ValueError, match="Reciprocity"):
        inv_gdt_annotation.normalize_gdt_options({"reciprocity": True}, material_condition=None)

    with pytest.raises(ValueError, match="profile characteristic"):
        inv_gdt_annotation.normalize_gdt_options({"unequal_outside_mm": 0.02}, characteristic="flatness", tolerance_mm=0.1)

    # 2. Read & configure document-level GD&T style options (mm -> cm)
    app, dwg_doc, _idw = _make_mock_gdt_drawing_app(tmp_path)
    before = inv_gdt_annotation.get_gdt_style_options(app, dwg_doc)
    assert before["ok"] is True
    assert before["standard"]["first_angle_projection"] is True
    assert before["standard"]["decimal_marker"] == "comma"
    assert before["text_style"]["text_height_mm"] == pytest.approx(2.5)
    assert before["leader_style"]["arrowhead_size_mm"] == pytest.approx(3.0)
    assert before["stv_compliance"]["comma_decimal_ok"] is True

    cfg = inv_gdt_annotation.configure_gdt_style_options(
        app,
        dwg_doc,
        standard_style_name="ISO",
        first_angle_projection=True,
        decimal_marker="comma",
        text_height_mm=3.5,
        text_font="Arial",
        arrowhead_type="datum_filled",
        arrowhead_size_mm=4.0,
        fcf_size_mm=6.0,
        merge_symbol=True,
        align_cells_vertically=True,
    )
    assert cfg["ok"] is True
    after = cfg["after"]
    assert after["standard"]["name"] == "ISO"
    assert after["standard"]["first_angle_projection"] is True
    assert after["standard"]["decimal_marker"] == "comma"
    assert after["text_style"]["text_height_mm"] == pytest.approx(3.5)
    assert after["leader_style"]["arrowhead_type"] == "datum_filled"
    assert after["leader_style"]["arrowhead_size_mm"] == pytest.approx(4.0)
    assert after["fcf_style"]["size_mm"] == pytest.approx(6.0)
    assert after["fcf_style"]["merge_symbol"] is True
    # Confirm internal COM units are cm
    fcf_style = dwg_doc.StylesManager.FeatureControlFrameStyles.Item(1)
    assert fcf_style.TextStyle.FontSize == pytest.approx(0.35)
    assert fcf_style.LeaderStyle.ArrowheadSize == pytest.approx(0.4)
    assert fcf_style.Size == pytest.approx(0.6)


def test_gdt_copy_annotations_sheet_transfer_and_isolated_idw_copy(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    app, dwg_doc, idw_path = _make_mock_gdt_drawing_app(ws)
    orig_sha = _sha256(idw_path)

    # 1. Dry-run preview extracts FCF + Datum + SurfaceTexture with offset applied
    dry = inv_gdt_annotation.copy_gdt_annotations(
        app,
        dwg_doc,
        source_sheet_name="Sheet:1",
        target_sheet_name="Sheet:2",
        offset_mm=(10.0, -5.0),
        dry_run=True,
    )
    assert dry["ok"] is True
    assert dry["dry_run"] is True
    assert dry["total_planned"] == 3
    assert dry["counts"] == {
        "datums": 1,
        "feature_control_frames": 1,
        "surface_textures": 1,
        "leader_notes": 0,
    }
    # Datum was at (80, 100) mm -> offset (+10, -5) -> (90, 95) mm
    assert dry["plan"]["datums"][0]["leader_points_mm"][0] == [90.0, 95.0]
    assert dwg_doc.Sheets.Item(2).FeatureControlFrames.Count == 0

    # 2. Sheet-to-sheet transfer onto Sheet:2
    transferred = inv_gdt_annotation.copy_gdt_annotations(
        app,
        dwg_doc,
        source_sheet_name="Sheet:1",
        target_sheet_name="Sheet:2",
        offset_mm=(10.0, -5.0),
        dry_run=False,
    )
    assert transferred["ok"] is True
    assert transferred["total_copied"] == 3
    assert dwg_doc.Sheets.Item(2).FeatureControlFrames.Count == 1
    assert dwg_doc.Sheets.Item(2).DatumIdentifierSymbols.Count == 1
    assert dwg_doc.Sheets.Item(2).SurfaceTextureSymbols.Count == 1

    # 3. Isolated .idw copy mode (sw_gdt_copy parity) preserves source SHA-256
    copy_out = ws / "gdt_copies" / "Bracket_GDT_Copy.idw"
    copied = inv_gdt_annotation.copy_gdt_annotations(
        app,
        dwg_doc,
        source_sheet_name="Sheet:1",
        output_copy_path=copy_out,
        workspace_root=ws,
    )
    assert copied["ok"] is True
    assert copied["source_sha256_unchanged"] is True
    assert copy_out.is_file()
    assert _sha256(idw_path) == orig_sha


# ---------------------------------------------------------------------------
# 5. MCP Registry, Handler Smoke Tests & Zero UNKNOWN Policy Enforcement
# ---------------------------------------------------------------------------


def test_phase3b1_mcp_registry_handlers_and_zero_unknown_policy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reg = server.build_registry()
    registered = set(reg.names())

    expected_phase3b1 = {
        "inv_pack_and_go",
        "inv_export_assembly_bom",
        "inv_build_release_package",
        "inv_replace_bom_view",
        "inv_plan_file_rename",
        "inv_rename_copy_parts",
        "inv_rename_copy_assembly",
        "inv_create_weldment",
        "inv_add_structural_member",
        "inv_extract_cut_list",
        "inv_inspect_weldment",
        "inv_get_gdt_style_options",
        "inv_configure_gdt_style_options",
        "inv_copy_gdt_annotations",
    }
    assert expected_phase3b1 <= registered
    assert len(registered) == 109

    # Assert ZERO Effect.UNKNOWN across the ENTIRE 109-tool MCP registry
    unknown_tools = [
        name for name in sorted(registered) if policy.classify(name)[0] is policy.Effect.UNKNOWN
    ]
    assert unknown_tools == [], f"Unclassified tools found in policy.py: {unknown_tools}"

    # Verify static & conditional policy classifications
    assert policy.classify("inv_pack_and_go", {})[0] is policy.Effect.DESTRUCTIVE
    assert policy.classify("inv_export_assembly_bom", {})[0] is policy.Effect.WRITE
    assert policy.classify("inv_build_release_package", {})[0] is policy.Effect.WRITE
    assert policy.classify("inv_replace_bom_view", {})[0] is policy.Effect.WRITE
    assert policy.classify("inv_plan_file_rename", {})[0] is policy.Effect.READ
    assert policy.classify("inv_rename_copy_parts", {"dry_run": True})[0] is policy.Effect.READ
    assert policy.classify("inv_rename_copy_parts", {"dry_run": False})[0] is policy.Effect.WRITE
    assert policy.classify("inv_rename_copy_assembly", {"dry_run": True})[0] is policy.Effect.READ
    assert policy.classify("inv_rename_copy_assembly", {"dry_run": False})[0] is policy.Effect.WRITE
    assert policy.classify("inv_create_weldment", {})[0] is policy.Effect.WRITE
    assert policy.classify("inv_add_structural_member", {})[0] is policy.Effect.WRITE
    assert policy.classify("inv_extract_cut_list", {})[0] is policy.Effect.READ
    assert policy.classify("inv_extract_cut_list", {"csv_output_path": "cut.csv"})[0] is policy.Effect.WRITE
    assert policy.classify("inv_inspect_weldment", {})[0] is policy.Effect.READ
    assert policy.classify("inv_get_gdt_style_options", {})[0] is policy.Effect.READ
    assert policy.classify("inv_configure_gdt_style_options", {})[0] is policy.Effect.WRITE
    assert policy.classify("inv_copy_gdt_annotations", {"dry_run": True})[0] is policy.Effect.READ
    assert policy.classify("inv_copy_gdt_annotations", {"dry_run": False})[0] is policy.Effect.WRITE

    # Handler smoke tests with mocked Inventor connection
    monkeypatch.setattr(server, "default_workspace_root", lambda: tmp_path)

    # 1. inv_plan_file_rename offline entries preview
    plan_res = server.inv_plan_file_rename(
        entries=[{"path": str(tmp_path / "Gear.ipt"), "properties": {}}],
        prefix="V2_",
    )
    assert plan_res["ok"] is True
    assert plan_res["plans"][0]["new_name"] == "V2_Gear.ipt"

    # 2. inv_replace_bom_view on Major 25
    monkeypatch.setattr(
        server,
        "connect_inventor",
        lambda allow_launch=False: SimpleNamespace(SoftwareVersion=SimpleNamespace(Major=25, Minor=0)),
    )
    bom_rep = server.inv_replace_bom_view()
    assert bom_rep["ok"] is False and bom_rep["skipped"] is True and bom_rep["status"] == "capability_gap"

    # 3. inv_get_gdt_style_options & inv_copy_gdt_annotations dry_run
    gdt_app, _dwg_doc, _idw = _make_mock_gdt_drawing_app(tmp_path)
    monkeypatch.setattr(server, "connect_inventor", lambda allow_launch=False: gdt_app)
    opts = server.inv_get_gdt_style_options()
    assert opts["ok"] is True and opts["standard"]["first_angle_projection"] is True
    copy_dry = server.inv_copy_gdt_annotations(source_sheet_name="Sheet:1", target_sheet_name="Sheet:2", dry_run=True)
    assert copy_dry["ok"] is True and copy_dry["total_planned"] == 3
