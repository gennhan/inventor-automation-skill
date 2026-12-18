"""Regression tests for Inventor 2021 (Major 25) COM crash hotfix.

Verifies:
1. Defensive COM teardown in ``silent_operation`` and ``inventor_transaction`` so a crashed/disconnected
   Inventor RPC server never masks the root-cause exception with secondary teardown errors.
2. Non-transactional, non-SilentOperation drawing template loading and sheet configuration
   (reverse-order ``Sheet.Delete``, explicit plain ``int`` enum casting, and no-op guards).
3. Non-transactional ``StylesManager`` switches in ``inv_gdt_annotation.configure_gdt_style_options``
   and ``inv_drawing.sync_sheet_names``.
4. Exact Inventor 2021 TypeLib ``DrawingSheetSizeEnum`` and ``PageOrientationTypeEnum`` constants.
"""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import inv_connect  # noqa: E402
import inv_delivery  # noqa: E402
import inv_drawing  # noqa: E402
import inv_drawing_package  # noqa: E402
import inv_drawing_review  # noqa: E402
import inv_enums  # noqa: E402
import inv_gdt_annotation  # noqa: E402
import inv_standard_parts  # noqa: E402


# ---------------------------------------------------------------------------
# 1. Defensive COM Teardown (silent_operation & inventor_transaction)
# ---------------------------------------------------------------------------


def test_silent_operation_does_not_mask_root_exception_on_rpc_teardown_failure() -> None:
    class _CrashingApp:
        def __init__(self) -> None:
            self._silent = False
            self.crashed = False

        @property
        def SilentOperation(self) -> bool:
            return self._silent

        @SilentOperation.setter
        def SilentOperation(self, value: bool) -> None:
            if self.crashed:
                raise OSError(-2147023174, "The RPC server is unavailable.")
            self._silent = bool(value)

    app = _CrashingApp()
    with pytest.raises(RuntimeError, match="Root COM crash -2147023170"):
        with inv_connect.silent_operation(app):
            assert app.SilentOperation is True
            app.crashed = True
            raise RuntimeError("Root COM crash -2147023170")


def test_inventor_transaction_does_not_mask_root_exception_on_abort_failure() -> None:
    class _BrokenTxn:
        def Abort(self) -> None:
            raise AttributeError("StartTransaction.Abort")

        def End(self) -> None:
            pass

    app = SimpleNamespace(
        TransactionManager=SimpleNamespace(StartTransaction=lambda _d, _n: _BrokenTxn())
    )
    with pytest.raises(RuntimeError, match="Original RPC failure"):
        with inv_connect.inventor_transaction(app, object(), "Failing Op"):
            raise RuntimeError("Original RPC failure")

    # Also handle a dead proxy whose getattr(txn, "Abort") itself raises COM error
    class _DeadProxy:
        def __getattr__(self, item: str) -> Any:
            raise OSError(-2147023174, "The RPC server is unavailable.")

    dead_app = SimpleNamespace(
        TransactionManager=SimpleNamespace(StartTransaction=lambda _d, _n: _DeadProxy())
    )
    with pytest.raises(ValueError, match="Root cause preserved"):
        with inv_connect.inventor_transaction(dead_app, object(), "Dead Proxy Op"):
            raise ValueError("Root cause preserved")


# ---------------------------------------------------------------------------
# 2. Non-Transactional Drawing Template Load & Sheet Configuration
# ---------------------------------------------------------------------------


class _StrictSheetCollection:
    """1-based COM sheet collection recording deletion order and enforcing reverse-safe indices."""

    def __init__(self, sheets: list[Any], delete_log: list[str]) -> None:
        self._items = list(sheets)
        self._delete_log = delete_log

    @property
    def Count(self) -> int:
        return len(self._items)

    def Item(self, index: int) -> Any:
        if index < 1 or index > len(self._items):
            raise IndexError(f"1-based index {index} out of range for count={len(self._items)}")
        return self._items[index - 1]

    def remove(self, sheet: Any) -> None:
        self._delete_log.append(sheet.Name)
        self._items.remove(sheet)


class _StrictMockSheet:
    def __init__(
        self,
        name: str,
        size: int,
        orientation: int,
        width_cm: float,
        height_cm: float,
        border_name: str,
        tb_name: str,
        collection_ref: list[_StrictSheetCollection],
        event_log: list[tuple[str, Any]],
    ) -> None:
        self.Name = name
        self._size = size
        self._orientation = orientation
        self.Width = width_cm
        self.Height = height_cm
        self.Border = SimpleNamespace(Name=border_name, Definition=SimpleNamespace(Name=border_name))
        self.TitleBlock = SimpleNamespace(Name=tb_name, Definition=SimpleNamespace(Name=tb_name))
        self.DrawingViews = SimpleNamespace(Count=0, Item=lambda _i: None)
        self._col_ref = collection_ref
        self._event_log = event_log
        self.size_assignments: list[Any] = []
        self.orientation_assignments: list[Any] = []
        self.activated = False

    @property
    def Size(self) -> int:
        return self._size

    @Size.setter
    def Size(self, value: Any) -> None:
        # Must be plain Python int (not IntEnum subclass)
        assert type(value) is int, f"Expected plain int for Sheet.Size, got {type(value)}"
        self.size_assignments.append(value)
        self._event_log.append(("set_size", value))
        self._size = value

    @property
    def Orientation(self) -> int:
        return self._orientation

    @Orientation.setter
    def Orientation(self, value: Any) -> None:
        assert type(value) is int, f"Expected plain int for Sheet.Orientation, got {type(value)}"
        self.orientation_assignments.append(value)
        self._event_log.append(("set_orientation", value))
        self._orientation = value

    def Activate(self) -> None:
        self.activated = True
        self._event_log.append(("activate", self.Name))

    def Delete(self, retain_dependent_views: bool = False) -> None:
        self._event_log.append(("delete", self.Name))
        self._col_ref[0].remove(self)


def _make_drawing_crash_regression_app(tmp_path: Path) -> tuple[Any, dict[str, Any]]:
    tpl = tmp_path / "TTCN-Arial - Inventor 2021.idw"
    tpl.write_bytes(b"idw-template")

    state: dict[str, Any] = {
        "transactions_started": [],
        "silent_during_add": [],
        "delete_order": [],
        "events": [],
    }

    class _MockDocuments:
        def __init__(self, app_ref: Any) -> None:
            self._app = app_ref
            self.Count = 0

        def Add(self, doc_type: int, template_path: str, create_visible: bool) -> Any:
            state["silent_during_add"].append(bool(self._app.SilentOperation))
            col_box: list[_StrictSheetCollection] = []
            sheets = [
                _StrictMockSheet("Danh ke:1", 9996, 10242, 42.0, 29.7, "KV", "Danh muc bang ke DK", col_box, state["events"]),
                _StrictMockSheet("Bang ke:2", 9997, 10243, 21.0, 29.7, "KV", "KTM BK", col_box, state["events"]),
                _StrictMockSheet("Ban ve lap-A3:3", 9996, 10242, 42.0, 29.7, "KV", "KTM BL", col_box, state["events"]),
                _StrictMockSheet("Ban ve nguyen ly-A3:4", 9996, 10242, 42.0, 29.7, "KV", "Ban ve nguyen ly BS", col_box, state["events"]),
                _StrictMockSheet("BVCT-A4:5", 9997, 10243, 21.0, 29.7, "KV", "KTM", col_box, state["events"]),
            ]
            col = _StrictSheetCollection(sheets, state["delete_order"])
            col_box.append(col)
            std = SimpleNamespace(
                Name="TCVN",
                FirstAngleProjection=True,
                DecimalMarkerType=int(inv_enums.DecimalMarkerTypeEnum.kCommaDecimalMarker),
            )
            doc = SimpleNamespace(
                DocumentType=int(inv_enums.DocumentTypeEnum.kDrawingDocumentObject),
                DisplayName="Drawing1.idw",
                FullFileName="",
                Sheets=col,
                ActiveSheet=sheets[4],
                StylesManager=SimpleNamespace(
                    ActiveStandardStyle=std,
                    StandardStyles=SimpleNamespace(Count=1, Item=lambda _i: std),
                ),
            )
            state["doc"] = doc
            state["bvct_sheet"] = sheets[4]
            return doc

    class _MockApp:
        def __init__(self) -> None:
            self.SilentOperation = False
            self.FileOptions = SimpleNamespace(TemplatesPath=str(tmp_path))
            self.Documents = _MockDocuments(self)
            self.TransactionManager = SimpleNamespace(
                StartTransaction=self._start_txn,
            )

        def _start_txn(self, _doc: Any, name: str) -> Any:
            state["transactions_started"].append(name)
            return SimpleNamespace(End=lambda: None, Abort=lambda: None)

    return _MockApp(), state


def test_create_drawing_sheet_config_no_transaction_no_silent_reverse_delete_and_int_cast(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("INV_DRAWING_TEMPLATE", raising=False)
    app, state = _make_drawing_crash_regression_app(tmp_path)

    # Resize BVCT-A4:5 (A4 Portrait) -> A3 Landscape
    _doc, res = inv_drawing.create_drawing_from_template(
        app,
        template_path=tmp_path / "TTCN-Arial - Inventor 2021.idw",
        sheet_preset="BVCT",
        sheet_size="A3",
        orientation="landscape",
        prune_unused_sheets=True,
        auto_name_sheet=False,
    )
    assert res["ok"] is True
    assert state["transactions_started"] == [], (
        f"Sheet configuration must NOT start API transactions: {state['transactions_started']}"
    )
    assert state["silent_during_add"] == [False], "Documents.Add for .idw must NOT set SilentOperation=True"
    assert app.SilentOperation is False

    # Reverse deletion order: 4 -> 3 -> 2 -> 1 (skipping BVCT-A4:5 at index 5)
    assert state["delete_order"] == [
        "Ban ve nguyen ly-A3:4",
        "Ban ve lap-A3:3",
        "Bang ke:2",
        "Danh ke:1",
    ]
    assert res["remaining_sheet_count"] == 1
    bvct = state["bvct_sheet"]
    assert bvct.activated is True
    assert bvct.size_assignments == [int(inv_enums.DrawingSheetSizeEnum.kA3DrawingSheetSize)]
    assert bvct.orientation_assignments == [int(inv_enums.PageOrientationTypeEnum.kLandscapePageOrientation)]


def test_create_drawing_skips_noop_size_and_orientation_assignments(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("INV_DRAWING_TEMPLATE", raising=False)
    app, state = _make_drawing_crash_regression_app(tmp_path)

    # Requesting A4 Portrait when BVCT-A4:5 is ALREADY A4 Portrait must skip Size/Orientation setters
    _doc, res = inv_drawing.create_drawing_from_template(
        app,
        template_path=tmp_path / "TTCN-Arial - Inventor 2021.idw",
        sheet_preset="BVCT",
        sheet_size="A4",
        orientation="portrait",
        prune_unused_sheets=True,
        auto_name_sheet=False,
    )
    assert res["ok"] is True
    bvct = state["bvct_sheet"]
    assert bvct.size_assignments == []
    assert bvct.orientation_assignments == []
    assert state["transactions_started"] == []


# ---------------------------------------------------------------------------
# 3. Non-Transactional StylesManager Switch in inv_gdt_annotation
# ---------------------------------------------------------------------------


def test_configure_gdt_style_options_runs_outside_transaction() -> None:
    started_txns: list[str] = []

    class _MockStyleCol:
        def __init__(self, items: list[Any]) -> None:
            self._items = items

        @property
        def Count(self) -> int:
            return len(self._items)

        def Item(self, idx: int) -> Any:
            return self._items[idx - 1]

    tcvn_std = SimpleNamespace(
        Name="TCVN",
        FirstAngleProjection=True,
        DecimalMarkerType=int(inv_enums.DecimalMarkerTypeEnum.kCommaDecimalMarker),
        ActiveObjectDefaults=SimpleNamespace(FeatureControlFrameStyle=None),
    )
    iso_std = SimpleNamespace(
        Name="ISO",
        FirstAngleProjection=False,
        DecimalMarkerType=int(inv_enums.DecimalMarkerTypeEnum.kPeriodDecimalMarker),
        ActiveObjectDefaults=SimpleNamespace(FeatureControlFrameStyle=None),
    )
    styles_mgr = SimpleNamespace(
        ActiveStandardStyle=iso_std,
        StandardStyles=_MockStyleCol([iso_std, tcvn_std]),
        FeatureControlFrameStyles=_MockStyleCol([]),
        TextStyles=_MockStyleCol([]),
        LeaderStyles=_MockStyleCol([]),
    )
    doc = SimpleNamespace(
        DocumentType=int(inv_enums.DocumentTypeEnum.kDrawingDocumentObject),
        DisplayName="Test.idw",
        StylesManager=styles_mgr,
    )
    app = SimpleNamespace(
        ActiveDocument=doc,
        TransactionManager=SimpleNamespace(
            StartTransaction=lambda _d, name: started_txns.append(name) or SimpleNamespace(End=lambda: None, Abort=lambda: None)
        ),
    )

    res = inv_gdt_annotation.configure_gdt_style_options(
        app,
        doc,
        standard_style_name="TCVN",
        first_angle_projection=True,
        decimal_marker="comma",
    )
    assert res["ok"] is True
    assert styles_mgr.ActiveStandardStyle is tcvn_std
    assert started_txns == [], f"StylesManager switch must NOT run inside a transaction: {started_txns}"


# ---------------------------------------------------------------------------
# 4. Inventor 2021 TypeLib DrawingSheetSizeEnum / PageOrientationTypeEnum Check
# ---------------------------------------------------------------------------


def test_drawing_sheet_size_and_orientation_enums_match_inventor_2021_typelib() -> None:
    assert int(inv_enums.DrawingSheetSizeEnum.kDefaultDrawingSheetSize) == 9985
    assert int(inv_enums.DrawingSheetSizeEnum.kCustomDrawingSheetSize) == 9986
    assert int(inv_enums.DrawingSheetSizeEnum.kA0DrawingSheetSize) == 9993
    assert int(inv_enums.DrawingSheetSizeEnum.kA1DrawingSheetSize) == 9994
    assert int(inv_enums.DrawingSheetSizeEnum.kA2DrawingSheetSize) == 9995
    assert int(inv_enums.DrawingSheetSizeEnum.kA3DrawingSheetSize) == 9996
    assert int(inv_enums.DrawingSheetSizeEnum.kA4DrawingSheetSize) == 9997
    assert int(inv_enums.PageOrientationTypeEnum.kDefaultPageOrientation) == 10241
    assert int(inv_enums.PageOrientationTypeEnum.kLandscapePageOrientation) == 10242
    assert int(inv_enums.PageOrientationTypeEnum.kPortraitPageOrientation) == 10243


# ---------------------------------------------------------------------------
# 5. Live Inventor 2021 Block-1 Findings Regressions
# ---------------------------------------------------------------------------


class _NonIterableComCollection:
    """Strictly 1-based COM collection that forbids Python iteration (mirrors late-bound COM)."""

    def __init__(self, items: list[Any]) -> None:
        self._items = list(items)

    @property
    def Count(self) -> int:
        return len(self._items)

    def Item(self, index: int) -> Any:
        if index < 1 or index > len(self._items):
            raise IndexError(f"1-based COM index {index} out of range (Count={len(self._items)})")
        return self._items[index - 1]

    def __iter__(self) -> Any:
        raise TypeError("Late-bound Inventor COM collection is not directly iterable; use Count + Item(i).")


def _make_box_cm(lo: tuple[float, float, float], hi: tuple[float, float, float]) -> Any:
    return SimpleNamespace(
        MinPoint=SimpleNamespace(X=lo[0], Y=lo[1], Z=lo[2]),
        MaxPoint=SimpleNamespace(X=hi[0], Y=hi[1], Z=hi[2]),
    )


class TestBlock1LiveFindingsRegression:
    def test_infer_model_size_mm_from_non_iterable_surface_bodies(self) -> None:
        # PartDocument where ComponentDefinition.RangeBox is absent (live Inventor 2021 PartComponentDefinition)
        # and SurfaceBodies is a strictly 1-based, non-iterable COM collection in cm.
        body1 = SimpleNamespace(IsSolid=True, RangeBox=_make_box_cm((-5.0, -2.0, 0.0), (5.0, 2.0, 1.5)))
        body2 = SimpleNamespace(IsSolid=True, RangeBox=_make_box_cm((0.0, -3.0, 0.5), (7.0, 3.0, 2.5)))
        # Union in cm: [-5..7] x [-3..3] x [0..2.5] -> [12.0, 6.0, 2.5] cm -> [120.0, 60.0, 25.0] mm
        part_doc = SimpleNamespace(
            DocumentType=int(inv_enums.DocumentTypeEnum.kPartDocumentObject),
            ComponentDefinition=SimpleNamespace(
                SurfaceBodies=_NonIterableComCollection([body1, body2]),
            ),
        )
        dims = inv_drawing._infer_model_size_mm(part_doc)
        assert dims == pytest.approx([120.0, 60.0, 25.0])

    def test_infer_model_size_mm_from_assembly_occurrences_and_invalid_sentinel_fallback(self) -> None:
        # Sentinel uninitialized RangeBox (+1e30..-1e30) on comp_def must be ignored so Occurrences are unioned.
        occ1 = SimpleNamespace(Suppressed=False, RangeBox=_make_box_cm((0.0, 0.0, 0.0), (10.0, 5.0, 2.0)))
        occ2 = SimpleNamespace(Suppressed=False, RangeBox=_make_box_cm((5.0, -2.5, 0.0), (15.0, 2.5, 4.0)))
        occ_suppressed = SimpleNamespace(
            Suppressed=True,
            RangeBox=_make_box_cm((-500.0, -500.0, -500.0), (500.0, 500.0, 500.0)),
        )
        asm_doc = SimpleNamespace(
            DocumentType=int(inv_enums.DocumentTypeEnum.kAssemblyDocumentObject),
            ComponentDefinition=SimpleNamespace(
                RangeBox=_make_box_cm((1e30, 1e30, 1e30), (-1e30, -1e30, -1e30)),
                SurfaceBodies=_NonIterableComCollection([]),
                Occurrences=_NonIterableComCollection([occ1, occ2, occ_suppressed]),
            ),
        )
        # Union of occ1 + occ2 in cm: [0..15] x [-2.5..5] x [0..4] -> [150.0, 75.0, 40.0] mm
        dims = inv_drawing._infer_model_size_mm(asm_doc)
        assert dims == pytest.approx([150.0, 75.0, 40.0])

    def test_infer_model_size_mm_from_comp_def_rangebox_and_precise_rangebox(self) -> None:
        direct_doc = SimpleNamespace(
            ComponentDefinition=SimpleNamespace(
                RangeBox=_make_box_cm((-4.0, -2.5, -1.0), (4.0, 2.5, 1.0)),
            )
        )
        assert inv_drawing._infer_model_size_mm(direct_doc) == pytest.approx([80.0, 50.0, 20.0])

        precise_doc = SimpleNamespace(
            ComponentDefinition=SimpleNamespace(
                RangeBox=None,
                SurfaceBodies=_NonIterableComCollection([]),
                PreciseRangeBox=_make_box_cm((0.0, 0.0, 0.0), (6.5, 3.2, 1.8)),
            )
        )
        assert inv_drawing._infer_model_size_mm(precise_doc) == pytest.approx([65.0, 32.0, 18.0])

    def test_add_technical_requirements_note_deletes_tcvn_2263_boilerplate_in_reverse_outside_txn(
        self,
    ) -> None:
        events: list[tuple[str, Any]] = []
        in_txn = {"active": False}

        class _MockGeneralNote:
            def __init__(self, note_id: str, text: str, parent_col: Any) -> None:
                self.note_id = note_id
                self.Text = text
                self.FormattedText = text
                self._parent = parent_col

            def Delete(self) -> None:
                assert not in_txn["active"], "Boilerplate GeneralNote.Delete() must run outside API transactions"
                events.append(("delete", self.note_id))
                self._parent._items.remove(self)

        class _MockGeneralNotesCollection:
            def __init__(self) -> None:
                self._items: list[_MockGeneralNote] = []

            @property
            def Count(self) -> int:
                return len(self._items)

            def Item(self, index: int) -> Any:
                if index < 1 or index > len(self._items):
                    raise IndexError(index)
                return self._items[index - 1]

            def __iter__(self) -> Any:
                raise TypeError("GeneralNotes COM collection is not directly iterable")

            def AddFitted(self, pos: Any, formatted_text: str, text_style: Any = None) -> Any:
                events.append(("add_fitted", {"pos": (pos.X, pos.Y), "style": getattr(text_style, "Name", None)}))
                plain = formatted_text.replace("<Br/>", "\n")
                note = _MockGeneralNote("new_yckt", plain, self)
                note.FormattedText = formatted_text
                self._items.append(note)
                return note

        notes_col = _MockGeneralNotesCollection()
        notes_col._items.extend(
            [
                _MockGeneralNote(
                    "tpl_boilerplate_1",
                    "*-Kích thước theo phôi;1. Làm cùn cạnh sắc.2. Dung sai các kích thước còn lại cấp 12 theo TCVN 2263-1:2007-mk;3. Sơn 2 lớp 2 thành phần màu xanh quân sự.",
                    notes_col,
                ),
                _MockGeneralNote("unrelated_note_2", "Mạ kẽm điện phân 8 um.", notes_col),
                _MockGeneralNote(
                    "prev_yckt_3",
                    "YÊU CẦU KỸ THUẬT\n1. Dung sai chung theo ISO 2768-mK.",
                    notes_col,
                ),
            ]
        )

        class _Txn:
            def End(self) -> None:
                in_txn["active"] = False
                events.append(("txn_end", None))

            def Abort(self) -> None:
                in_txn["active"] = False
                events.append(("txn_abort", None))

        def _start_txn(_doc: Any, name: str) -> Any:
            in_txn["active"] = True
            events.append(("txn_start", name))
            return _Txn()

        yckt_style = SimpleNamespace(Name="TCVN 2.5 (YCKT)")
        ddoc = SimpleNamespace(
            StylesManager=SimpleNamespace(
                TextStyles=SimpleNamespace(Count=1, Item=lambda _k: yckt_style),
            )
        )
        sheet = SimpleNamespace(
            Parent=ddoc,
            Size=int(inv_enums.DrawingSheetSizeEnum.kA3DrawingSheetSize),
            Orientation=int(inv_enums.PageOrientationTypeEnum.kLandscapePageOrientation),
            TitleBlock=SimpleNamespace(
                RangeBox=SimpleNamespace(
                    MinPoint=SimpleNamespace(X=22.5, Y=0.5),
                    MaxPoint=SimpleNamespace(X=41.5, Y=6.0),
                )
            ),
            DrawingNotes=SimpleNamespace(GeneralNotes=notes_col),
        )
        app = SimpleNamespace(
            TransientGeometry=SimpleNamespace(CreatePoint2d=lambda x, y: SimpleNamespace(X=x, Y=y)),
            TransactionManager=SimpleNamespace(StartTransaction=_start_txn),
        )

        res = inv_drawing.add_technical_requirements_note(
            app,
            sheet,
            lines=["Làm cùn cạnh sắc 0,5x45°."],
            drawing_doc=ddoc,
        )
        assert res["ok"] is True
        assert res["replace_existing_boilerplate"] is True
        assert res["removed_boilerplate_count"] == 2

        # Verify reverse deletion order (index 3 then index 1) strictly before txn_start
        delete_events = [e for e in events if e[0] == "delete"]
        assert delete_events == [("delete", "prev_yckt_3"), ("delete", "tpl_boilerplate_1")]
        first_txn_idx = next(i for i, e in enumerate(events) if e[0] == "txn_start")
        last_delete_idx = max(i for i, e in enumerate(events) if e[0] == "delete")
        assert last_delete_idx < first_txn_idx

        # Unrelated note preserved; old boilerplate & ISO 2768-mK replaced; TCVN 2263-1:2007-mk note present
        assert notes_col.Count == 2
        remaining_texts = [notes_col.Item(i).Text for i in range(1, notes_col.Count + 1)]
        assert "Mạ kẽm điện phân 8 um." in remaining_texts
        assert not any("ISO 2768-MK" in t.upper() for t in remaining_texts)
        assert not any("KÍCH THƯỚC THEO PHÔI" in t.upper() for t in remaining_texts)
        assert any("Dung sai các kích thước còn lại cấp 12 theo TCVN 2263-1:2007-mk." in t for t in remaining_texts)

        # Calling with replace_existing_boilerplate=False preserves existing notes
        res_keep = inv_drawing.add_technical_requirements_note(
            app,
            sheet,
            lines=["Kiểm tra độ kín."],
            replace_existing_boilerplate=False,
            drawing_doc=ddoc,
        )
        assert res_keep["ok"] is True
        assert res_keep["removed_boilerplate_count"] == 0
        assert notes_col.Count == 3

    def test_gdt_leader_points_deduplicate_target_point_on_first_or_last(self) -> None:
        # Exact live-run Block-1 case: target_point_mm already matches leader_points_mm[0]
        pts_first = inv_gdt_annotation._normalize_leader_points_mm(
            leader_points_mm=[[140.0, 140.0], [140.0, 126.0]],
            target_point_mm=[140.0, 140.0],
        )
        assert pts_first == [(140.0, 140.0), (140.0, 126.0)]

        # Within 1e-6 mm tolerance on first point
        pts_tol = inv_gdt_annotation._normalize_leader_points_mm(
            leader_points_mm=[[140.0000004, 140.0], [140.0, 126.0]],
            target_point_mm=[140.0, 140.0],
        )
        assert len(pts_tol) == 2
        assert pts_tol[1] == (140.0, 126.0)

        # Matching last point
        pts_last = inv_gdt_annotation._normalize_leader_points_mm(
            leader_points_mm=[[120.0, 165.0], [100.0, 150.0]],
            target_point_mm=[100.0, 150.0],
        )
        assert pts_last == [(120.0, 165.0), (100.0, 150.0)]

        # Distinct target point with single anchor point appends cleanly (2 points)
        pts_distinct = inv_gdt_annotation._normalize_leader_points_mm(
            leader_points_mm=[[140.0, 126.0]],
            target_point_mm=[140.0, 140.0],
        )
        assert pts_distinct == [(140.0, 126.0), (140.0, 140.0)]

        # End-to-end through add_leader_note with Inventor ObjectCollection check
        created_cols: list[list[tuple[float, float]]] = []

        class _ObjCol:
            def __init__(self) -> None:
                self._items: list[Any] = []

            def Add(self, item: Any) -> None:
                self._items.append(item)

            @property
            def Count(self) -> int:
                return len(self._items)

            def Item(self, idx: int) -> Any:
                return self._items[idx - 1]

        def _add_leader_note(col: _ObjCol, _text: str) -> Any:
            created_cols.append([(col.Item(i).X, col.Item(i).Y) for i in range(1, col.Count + 1)])
            return SimpleNamespace(Text="R2", Leader=SimpleNamespace(ArrowheadType=0))

        sheet = SimpleNamespace(
            Name="BVCT:1",
            DrawingViews=SimpleNamespace(Count=0),
            DrawingNotes=SimpleNamespace(LeaderNotes=SimpleNamespace(Add=_add_leader_note)),
        )
        dwg_doc = SimpleNamespace(
            DocumentType=int(inv_enums.DocumentTypeEnum.kDrawingDocumentObject),
            ActiveSheet=sheet,
            StylesManager=SimpleNamespace(
                TextStyles=SimpleNamespace(Count=0),
                DimensionStyles=SimpleNamespace(Count=0),
            ),
        )
        app = SimpleNamespace(
            ActiveDocument=dwg_doc,
            TransientObjects=SimpleNamespace(CreateObjectCollection=_ObjCol),
            TransientGeometry=SimpleNamespace(CreatePoint2d=lambda x, y: SimpleNamespace(X=x, Y=y)),
            TransactionManager=None,
        )

        res = inv_gdt_annotation.add_leader_note(
            app,
            dwg_doc,
            text="R2",
            leader_points_mm=[[140.0, 140.0], [140.0, 126.0]],
            target_point_mm=[140.0, 140.0],
        )
        assert res["ok"] is True
        assert res["leader_points_mm"] == [[140.0, 140.0], [140.0, 126.0]]
        assert res["leader_points_cm"] == [[14.0, 14.0], [14.0, 12.6]]
        assert created_cols == [[(14.0, 14.0), (14.0, 12.6)]]


# ---------------------------------------------------------------------------
# 6. Consolidated Live Inventor 2021 (Major 25) Block 1/2/3 Hotfix Regressions
# ---------------------------------------------------------------------------


class _StrictComObjCollection:
    """1-based Inventor ObjectCollection mock."""

    def __init__(self) -> None:
        self._items: list[Any] = []

    def Add(self, item: Any) -> None:
        self._items.append(item)

    @property
    def Count(self) -> int:
        return len(self._items)

    def Item(self, idx: int) -> Any:
        if idx < 1 or idx > len(self._items):
            raise IndexError(idx)
        return self._items[idx - 1]

    def __iter__(self) -> Any:
        raise TypeError("COM ObjectCollection is not directly iterable")


class _StrictSketchPoint:
    def __init__(self, x_cm: float, y_cm: float) -> None:
        self.Geometry = SimpleNamespace(X=float(x_cm), Y=float(y_cm))


class _StrictStandardPartFixture:
    """Strict mock simulating Inventor 2021 COM WorkPlane unwrapping, SketchPoint stitching & SurfaceBodies."""

    def __init__(self, *, produce_body: bool = True) -> None:
        self.produce_body = produce_body
        self.sketches_created: list[Any] = []
        self.arc_calls: list[tuple[Any, Any, Any]] = []
        self.line_calls: list[tuple[Any, Any]] = []
        self.saved_paths: list[str] = []
        self.raw_planes = [
            SimpleNamespace(Name="YZ Plane", _is_raw_com_plane=True),
            SimpleNamespace(Name="XZ Plane", _is_raw_com_plane=True),
            SimpleNamespace(Name="XY Plane", _is_raw_com_plane=True),
        ]
        self.raw_axes = [
            SimpleNamespace(Name="X Axis", _is_raw_com_axis=True),
            SimpleNamespace(Name="Y Axis", _is_raw_com_axis=True),
            SimpleNamespace(Name="Z Axis", _is_raw_com_axis=True),
        ]
        self._bodies: list[Any] = []

        fixture = self

        class _MockSketchLines:
            def AddByTwoPoints(self, p1: Any, p2: Any) -> Any:
                fixture.line_calls.append((p1, p2))
                sp = p1 if isinstance(p1, _StrictSketchPoint) else _StrictSketchPoint(p1.X, p1.Y)
                ep = p2 if isinstance(p2, _StrictSketchPoint) else _StrictSketchPoint(p2.X, p2.Y)
                return SimpleNamespace(StartSketchPoint=sp, EndSketchPoint=ep, Centerline=False, Construction=False)

            def AddAsTwoPointRectangle(self, p1: Any, p2: Any) -> Any:
                return SimpleNamespace(Count=4)

        class _MockSketchArcs:
            def AddByThreePoints(self, p1: Any, p2: Any, p3: Any) -> Any:
                fixture.arc_calls.append((p1, p2, p3))
                sp = p1 if isinstance(p1, _StrictSketchPoint) else _StrictSketchPoint(p1.X, p1.Y)
                ep = p3 if isinstance(p3, _StrictSketchPoint) else _StrictSketchPoint(p3.X, p3.Y)
                # Deliberately return Start/End in swapped order on CW arcs to test geometric matching
                return SimpleNamespace(StartSketchPoint=ep, EndSketchPoint=sp)

        class _MockSketchSplines:
            def Add(self, fit_pts: _StrictComObjCollection, _method: int) -> Any:
                first = fit_pts.Item(1)
                last = fit_pts.Item(fit_pts.Count)
                return SimpleNamespace(
                    StartSketchPoint=_StrictSketchPoint(first.X, first.Y),
                    EndSketchPoint=_StrictSketchPoint(last.X, last.Y),
                )

        class _MockSketchCircles:
            def AddByCenterRadius(self, center: Any, radius_cm: float) -> Any:
                assert radius_cm > 0
                return SimpleNamespace(CenterSketchPoint=_StrictSketchPoint(center.X, center.Y), Radius=radius_cm)

        class _MockSketches:
            def Add(self, plane: Any) -> Any:
                if isinstance(plane, (tuple, list, dict)) or not getattr(plane, "_is_raw_com_plane", False):
                    raise TypeError("The Python instance can not be converted to a COM object")
                sk = SimpleNamespace(
                    Name="Sketch",
                    SketchLines=_MockSketchLines(),
                    SketchArcs=_MockSketchArcs(),
                    SketchSplines=_MockSketchSplines(),
                    SketchCircles=_MockSketchCircles(),
                    Profiles=SimpleNamespace(AddForSolid=lambda: SimpleNamespace(_is_profile=True)),
                )
                fixture.sketches_created.append(sk)
                return sk

        def _make_feature(name: str) -> Any:
            if fixture.produce_body and not fixture._bodies:
                fixture._bodies.append(
                    SimpleNamespace(
                        IsSolid=True,
                        RangeBox=_make_box_cm((-3.0, -3.0, 0.0), (3.0, 3.0, 2.0)),
                    )
                )
            return SimpleNamespace(Name=name, HealthStatus=11777, Suppressed=False)

        class _MockExtrudeFeatures:
            def CreateExtrudeDefinition(self, profile: Any, operation: int) -> Any:
                assert getattr(profile, "_is_profile", False)
                return SimpleNamespace(
                    operation=operation,
                    SetDistanceExtent=lambda dist, direction: None,
                    SetThroughAllExtent=lambda direction: None,
                )

            def Add(self, _ext_def: Any) -> Any:
                return _make_feature("Extrude1")

        class _MockCircularPatternFeatures:
            def CreateDefinition(self, parent_col: Any, axis: Any, *_args: Any) -> Any:
                if not getattr(axis, "_is_raw_com_axis", False):
                    raise TypeError("Axis must be a raw COM WorkAxis")
                return SimpleNamespace(ComputeType=0, PositioningMethod=0)

            def AddByDefinition(self, _pdef: Any) -> Any:
                return _make_feature("CircPat1")

        class _MockCoilFeatures:
            def AddByRevolutionAndHeight(self, *_args: Any) -> Any:
                return _make_feature("Coil1")

            def AddByPitchAndHeight(self, *_args: Any) -> Any:
                return _make_feature("Coil1")

            def AddByPitchAndRevolution(self, *_args: Any) -> Any:
                return _make_feature("Coil1")

        class _BodyCollection:
            @property
            def Count(self) -> int:
                return len(fixture._bodies)

            def Item(self, idx: int) -> Any:
                return fixture._bodies[idx - 1]

        self.comp_def = SimpleNamespace(
            WorkPlanes=_NonIterableComCollection(self.raw_planes),
            WorkAxes=_NonIterableComCollection(self.raw_axes),
            Sketches=_MockSketches(),
            Features=SimpleNamespace(
                ExtrudeFeatures=_MockExtrudeFeatures(),
                CircularPatternFeatures=_MockCircularPatternFeatures(),
                CoilFeatures=_MockCoilFeatures(),
            ),
            SurfaceBodies=_BodyCollection(),
            MassProperties=SimpleNamespace(Volume=12.5, Mass=0.1, Area=20.0),
        )
        self.part_doc = SimpleNamespace(
            DocumentType=int(inv_enums.DocumentTypeEnum.kPartDocumentObject),
            DisplayName="TestPart.ipt",
            FullFileName="",
            ComponentDefinition=self.comp_def,
            UnitsOfMeasure=SimpleNamespace(
                LengthUnits=int(inv_enums.UnitsTypeEnum.kMillimeterLengthUnits),
                AngleUnits=int(inv_enums.UnitsTypeEnum.kDegreeAngleUnits),
                MassUnits=int(inv_enums.UnitsTypeEnum.kKilogramMassUnits),
            ),
            Update2=lambda accept=True: True,
            SaveAs=lambda path, copy=False: fixture.saved_paths.append(str(path)),
        )
        self.app = SimpleNamespace(
            SilentOperation=False,
            ActiveDocument=self.part_doc,
            ActiveView=SimpleNamespace(Fit=lambda: None),
            TransientGeometry=SimpleNamespace(
                CreatePoint2d=lambda x, y: SimpleNamespace(X=float(x), Y=float(y))
            ),
            TransientObjects=SimpleNamespace(CreateObjectCollection=_StrictComObjCollection),
            TransactionManager=SimpleNamespace(
                StartTransaction=lambda _d, _n: SimpleNamespace(End=lambda: None, Abort=lambda: None)
            ),
        )


class TestBlock123LiveHotfixRegressions:
    # --- 1. Block 3: inv_standard_parts plane unwrapping, SketchPoint stitching & SurfaceBodies check ---

    def test_standard_parts_unwrap_work_plane_tuple_and_dict_for_gear_spring_sprocket(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Spur gear: inv_part.resolve_sketch_plane natively returns (WorkPlane, label) tuple
        gear_fx = _StrictStandardPartFixture(produce_body=True)
        gear_res = inv_standard_parts.create_spur_gear(
            gear_fx.app,
            inv_standard_parts.SpurGearSpec(module_mm=2.0, teeth=20, face_width_mm=15.0),
            doc=gear_fx.part_doc,
            plane_name="XY Plane",
        )
        assert gear_res["ok"] is True
        assert gear_res["verification"]["surface_body_count"] == 1
        # Verify tip arc received shared SketchPoints from left/right splines
        assert len(gear_fx.arc_calls) == 1
        assert isinstance(gear_fx.arc_calls[0][0], _StrictSketchPoint)
        assert isinstance(gear_fx.arc_calls[0][2], _StrictSketchPoint)

        # Helical spring: test dict wrapper unwrapping as well
        spring_fx = _StrictStandardPartFixture(produce_body=True)
        monkeypatch.setattr(
            inv_standard_parts,
            "resolve_sketch_plane",
            lambda cd, _name: {"work_plane": (cd.WorkPlanes.Item(2), "XZ Plane")},
        )
        spring_res = inv_standard_parts.create_helical_spring(
            spring_fx.app,
            inv_standard_parts.HelicalSpringSpec(
                wire_diameter_mm=3.0,
                mean_diameter_mm=24.0,
                free_length_mm=60.0,
                total_coils=8.0,
            ),
            doc=spring_fx.part_doc,
            plane_name="XZ Plane",
        )
        assert spring_res["ok"] is True
        assert spring_res["verification"]["surface_body_count"] == 1

        # Roller sprocket: restore real tuple-returning resolve_sketch_plane & verify non-crossed arc stitching
        monkeypatch.setattr(
            inv_standard_parts,
            "resolve_sketch_plane",
            lambda cd, _name: (cd.WorkPlanes.Item(3), "XY Plane"),
        )
        sprocket_fx = _StrictStandardPartFixture(produce_body=True)
        sprocket_res = inv_standard_parts.create_roller_sprocket(
            sprocket_fx.app,
            inv_standard_parts.SprocketSpec(
                chain_pitch_mm=12.7,
                roller_diameter_mm=8.51,
                teeth=18,
                thickness_mm=7.0,
            ),
            doc=sprocket_fx.part_doc,
            plane_name="XY Plane",
        )
        assert sprocket_res["ok"] is True
        assert sprocket_res["verification"]["surface_body_count"] == 1
        # First line in pocket sketch connects top seat edge (+y) to upper tip (+y), never crossed to -y
        seg_u_p1, seg_u_p2 = sprocket_fx.line_calls[0]
        assert isinstance(seg_u_p1, _StrictSketchPoint)
        assert seg_u_p1.Geometry.Y > 0.0 and seg_u_p2.Y > 0.0
        seg_l_p1, seg_l_p2 = sprocket_fx.line_calls[1]
        assert isinstance(seg_l_p1, _StrictSketchPoint)
        assert seg_l_p1.Geometry.Y < 0.0 and seg_l_p2.Y < 0.0
        # Closing chord stitches the two SketchPoint ends of seg_u and seg_l
        close_p1, close_p2 = sprocket_fx.line_calls[2]
        assert isinstance(close_p1, _StrictSketchPoint)
        assert isinstance(close_p2, _StrictSketchPoint)

    def test_standard_parts_refuse_to_save_when_surface_bodies_count_is_zero(
        self, tmp_path: Path
    ) -> None:
        empty_fx = _StrictStandardPartFixture(produce_body=False)
        out_ipt = tmp_path / "empty_gear.ipt"
        with pytest.raises(RuntimeError, match="0 SurfaceBodies"):
            inv_standard_parts.create_spur_gear(
                empty_fx.app,
                inv_standard_parts.SpurGearSpec(module_mm=2.0, teeth=18, face_width_mm=12.0),
                doc=empty_fx.part_doc,
                output_path=out_ipt,
                workspace_root=tmp_path,
            )
        assert empty_fx.saved_paths == []
        assert not out_ipt.exists()

    # --- 2. Block 2: inv_drawing_package.add_parts_list COM arguments & no custom transaction ---

    def test_add_parts_list_runs_outside_transaction_with_plain_int_enums_and_e_invalidarg_fallback(
        self,
    ) -> None:
        assert int(inv_enums.PartsListLevelEnum.kStructured) == 46593
        assert int(inv_enums.PartsListLevelEnum.kFirstLevelComponents) == 46593
        assert int(inv_enums.PartsListLevelEnum.kPartsOnly) == 46594
        assert int(inv_enums.PartsListLevelEnum.kStructuredAllLevels) == 46595
        assert int(inv_enums.NumberingSchemeEnum.kNumericNumbering) == 61185
        assert int(inv_enums.NumberingSchemeEnum.kLowercaseAlphaNumbering) == 61186
        assert int(inv_enums.NumberingSchemeEnum.kUppercaseAlphaNumbering) == 61187

        started_txns: list[str] = []
        add_attempts: list[tuple[Any, ...]] = []

        class _StrictPartsLists:
            def __init__(self) -> None:
                self._items: list[Any] = []

            @property
            def Count(self) -> int:
                return len(self._items)

            def Item(self, idx: int) -> Any:
                return self._items[idx - 1]

            def Add(self, *args: Any) -> Any:
                add_attempts.append(args)
                assert started_txns == [], f"PartsLists.Add must run outside custom transactions: {started_txns}"
                assert len(args) >= 2
                pt = args[1]
                assert pt.X == pytest.approx(23.5) and pt.Y == pytest.approx(6.0)
                if len(args) >= 3:
                    assert type(args[2]) is int, f"Level must be plain int, got {type(args[2])}"
                # Simulate Inventor 2021 rejecting kStructured (46593) when BOM is AllLevels
                if len(args) >= 3 and args[2] == 46593:
                    raise OSError(-2147024809, "The parameter is incorrect.")
                # Reject optional NumberingScheme Variant if passed alongside structured level
                if len(args) >= 4:
                    raise OSError(-2147024809, "The parameter is incorrect.")
                pl = SimpleNamespace(Name="PartsList1")
                self._items.append(pl)
                return pl

        bom = SimpleNamespace(StructuredViewEnabled=True, StructuredViewFirstLevelOnly=False)
        asm_doc = SimpleNamespace(
            DocumentType=int(inv_enums.DocumentTypeEnum.kAssemblyDocumentObject),
            ComponentDefinition=SimpleNamespace(BOM=bom),
        )
        front_view = SimpleNamespace(
            Name="Front",
            ReferencedDocumentDescriptor=SimpleNamespace(ReferencedDocument=asm_doc),
        )
        pl_col = _StrictPartsLists()
        sheet = SimpleNamespace(
            Name="Ban ve lap-A3:3",
            Width=42.0,
            Height=29.7,
            TitleBlock=SimpleNamespace(
                Name="KTM BL",
                Definition=SimpleNamespace(Name="KTM BL"),
                RangeBox=_make_box_cm((23.0, 0.5, 0.0), (41.5, 6.0, 0.0)),
            ),
            DrawingViews=_NonIterableComCollection([front_view]),
            PartsLists=pl_col,
        )
        dwg_doc = SimpleNamespace(
            DocumentType=int(inv_enums.DocumentTypeEnum.kDrawingDocumentObject),
            ActiveSheet=sheet,
            Sheets=_NonIterableComCollection([sheet]),
        )
        app = SimpleNamespace(
            ActiveDocument=dwg_doc,
            TransientGeometry=SimpleNamespace(CreatePoint2d=lambda x, y: SimpleNamespace(X=float(x), Y=float(y))),
            TransactionManager=SimpleNamespace(
                StartTransaction=lambda _d, name: started_txns.append(name) or SimpleNamespace(End=lambda: None, Abort=lambda: None)
            ),
        )

        res = inv_drawing_package.add_parts_list(
            app,
            dwg_doc,
            "Front",
            position_mm=[235.0, 60.0],
            level="structured",
            format_tcvn=False,
        )
        assert res["ok"] is True
        assert started_txns == []
        assert pl_col.Count == 1
        assert res["level_enum"] == int(inv_enums.PartsListLevelEnum.kStructuredAllLevels)
        assert res["position_cm"] == [23.5, 6.0]
        # First attempt aligned directly to 46595 (AllLevels) with 3 args (no conflicting NumberingScheme)
        assert len(add_attempts[0]) == 3
        assert add_attempts[0][2] == 46595

    # --- 3. Block 2: inv_drawing_package.add_auto_balloons GeometryIntent first entry ---

    def test_add_auto_balloons_binds_visible_curve_geometry_intent_as_first_leader_point(
        self,
    ) -> None:
        intent_calls: list[tuple[Any, Any]] = []
        balloon_leader_records: list[list[Any]] = []

        occ_shaft = SimpleNamespace(Name="Shaft:1")
        occ_gear = SimpleNamespace(Name="Gear:1")

        # Shaft has a hidden curve first, then a visible curve -> must skip hidden and use visible
        hidden_shaft_curve = SimpleNamespace(
            curve_id="shaft_hidden",
            ModelGeometry=SimpleNamespace(ContainingOccurrence=occ_shaft),
            Segments=_NonIterableComCollection([SimpleNamespace(Visible=True, HiddenLine=True)]),
            MidPoint=SimpleNamespace(X=5.0, Y=12.0),
        )
        visible_shaft_curve = SimpleNamespace(
            curve_id="shaft_visible",
            ModelGeometry=SimpleNamespace(ContainingOccurrence=occ_shaft),
            Segments=_NonIterableComCollection([SimpleNamespace(Visible=True, HiddenLine=False)]),
            MidPoint=SimpleNamespace(X=6.5, Y=14.0),
        )
        # Gear curve is a circle (MidPoint=None, StartPoint=None) using Evaluator2D
        circle_gear_curve = SimpleNamespace(
            curve_id="gear_circle",
            ModelGeometry=SimpleNamespace(ContainingOccurrence=occ_gear),
            Segments=_NonIterableComCollection([SimpleNamespace(Visible=True, HiddenLine=False)]),
            MidPoint=None,
            StartPoint=None,
            EndPoint=None,
            Evaluator2D=SimpleNamespace(
                GetParamExtents=lambda: (0.0, 6.283185),
                GetPointAtParam=lambda _params: (8.2, 10.5),
            ),
        )

        class _StrictBalloons:
            def Add(self, leader_pts: _StrictComObjCollection) -> Any:
                items = [leader_pts.Item(i) for i in range(1, leader_pts.Count + 1)]
                # Enforce Inventor 2021 live requirement: first entry MUST be GeometryIntent, NOT bare Point2d
                if not getattr(items[0], "_is_geometry_intent", False):
                    raise OSError(-2147024809, "E_INVALIDARG: First LeaderPoint must be GeometryIntent")
                balloon_leader_records.append(items)
                b_idx = len(balloon_leader_records)
                return SimpleNamespace(
                    SetBalloonType=lambda _bt: None,
                    BalloonValueSets=_NonIterableComCollection([SimpleNamespace(ItemNumber=str(b_idx))]),
                )

        def _create_geometry_intent(curve: Any, pt: Any = None) -> Any:
            if not (hasattr(pt, "X") and hasattr(pt, "Y")):
                raise OSError(-2147024809, "Expected Point2d attach point on curve")
            intent_calls.append((curve.curve_id, (pt.X, pt.Y)))
            return SimpleNamespace(_is_geometry_intent=True, Geometry=curve, PointOnSheet=pt)

        front_view = SimpleNamespace(
            Name="Front",
            Left=4.0,
            Top=18.0,
            Width=8.0,
            Height=10.0,
            DrawingCurves=_NonIterableComCollection([hidden_shaft_curve, visible_shaft_curve, circle_gear_curve]),
        )
        sheet = SimpleNamespace(
            Name="Ban ve lap-A3:3",
            DrawingViews=_NonIterableComCollection([front_view]),
            CreateGeometryIntent=_create_geometry_intent,
            Balloons=_StrictBalloons(),
        )
        dwg_doc = SimpleNamespace(
            DocumentType=int(inv_enums.DocumentTypeEnum.kDrawingDocumentObject),
            ActiveSheet=sheet,
            Sheets=_NonIterableComCollection([sheet]),
        )
        app = SimpleNamespace(
            ActiveDocument=dwg_doc,
            TransientObjects=SimpleNamespace(CreateObjectCollection=_StrictComObjCollection),
            TransientGeometry=SimpleNamespace(CreatePoint2d=lambda x, y: SimpleNamespace(X=float(x), Y=float(y))),
            TransactionManager=None,
        )

        res = inv_drawing_package.add_auto_balloons(app, dwg_doc, "Front", placement_side="right")
        assert res["ok"] is True
        assert res["balloon_count"] == 2
        assert res["warnings"] == []
        # Hidden curve was skipped; visible shaft curve and circular gear curve bound via (curve, attach_pt_cm)
        assert intent_calls == [("shaft_visible", (6.5, 14.0)), ("gear_circle", (8.2, 10.5))]
        assert len(balloon_leader_records) == 2
        for rec in balloon_leader_records:
            assert getattr(rec[0], "_is_geometry_intent", False) is True
            assert hasattr(rec[1], "X") and hasattr(rec[1], "Y")

    # --- 4. Block 2 minor: inv_delivery.collect_assembly_bom mass_kg ---

    def test_collect_assembly_bom_reads_component_mass_kg_from_bom_view_and_fallback(self) -> None:
        # Path A: Native BOM.BOMViews (extract_assembly_bom returns unit_mass_kg)
        part_def = SimpleNamespace(
            Document=SimpleNamespace(
                FullFileName=r"C:\CAD\shaft.ipt",
                DisplayName="shaft.ipt",
                PropertySets=_NonIterableComCollection([]),
            ),
            MassProperties=SimpleNamespace(Mass=1.425),
        )
        bom_row = SimpleNamespace(
            ItemNumber="1",
            ItemQuantity=2,
            TotalQuantity=2,
            BOMStructure=int(inv_enums.BOMStructureEnum.kNormalBOMStructure),
            ComponentDefinitions=_NonIterableComCollection([part_def]),
            ChildRows=_NonIterableComCollection([]),
        )
        structured_view = SimpleNamespace(
            Name="Structured",
            ViewType=int(inv_enums.BOMViewTypeEnum.kStructuredBOMViewType),
            BOMRows=_NonIterableComCollection([bom_row]),
        )
        asm_with_bom = SimpleNamespace(
            DocumentType=int(inv_enums.DocumentTypeEnum.kAssemblyDocumentObject),
            DisplayName="Asm1.iam",
            ComponentDefinition=SimpleNamespace(
                BOM=SimpleNamespace(
                    StructuredViewEnabled=True,
                    StructuredViewFirstLevelOnly=False,
                    BOMViews=_NonIterableComCollection([structured_view]),
                )
            ),
        )
        rows_bom = inv_delivery.collect_assembly_bom(asm_with_bom)
        assert len(rows_bom) == 1
        assert rows_bom[0]["mass_kg"] == pytest.approx(1.425)

        # Path B: Fallback ComponentOccurrences aggregation (no BOMViews)
        occ_def = SimpleNamespace(
            Document=SimpleNamespace(
                FullFileName=r"C:\CAD\gear.ipt",
                DisplayName="gear.ipt",
                PropertySets=_NonIterableComCollection([]),
            ),
            MassProperties=SimpleNamespace(Mass=0.875),
        )
        occ = SimpleNamespace(
            Name="Gear:1",
            BOMStructure=int(inv_enums.BOMStructureEnum.kNormalBOMStructure),
            Definition=occ_def,
        )
        asm_fallback = SimpleNamespace(
            DocumentType=int(inv_enums.DocumentTypeEnum.kAssemblyDocumentObject),
            DisplayName="Asm2.iam",
            ComponentDefinition=SimpleNamespace(
                BOM=SimpleNamespace(BOMViews=_NonIterableComCollection([])),
                Occurrences=_NonIterableComCollection([occ]),
            ),
        )
        rows_fb = inv_delivery.collect_assembly_bom(asm_fallback)
        assert len(rows_fb) == 1
        assert rows_fb[0]["mass_kg"] == pytest.approx(0.875)

    # --- 5a. Block 1 polish: inv_drawing.auto_layout_standard_views isometric scale snap ---

    def test_auto_layout_standard_views_snaps_isometric_scale_to_stv_c02_standard(self) -> None:
        created_base_views: list[dict[str, Any]] = []

        class _MockDrawingViews:
            def __init__(self) -> None:
                self._items: list[Any] = []

            @property
            def Count(self) -> int:
                return len(self._items)

            def Item(self, idx: int) -> Any:
                return self._items[idx - 1]

            def AddBaseView(
                self,
                model_doc: Any,
                pos: Any,
                scale: float,
                orient: int,
                style: int,
            ) -> Any:
                rec = {"scale": float(scale), "orient": int(orient), "pos_cm": (pos.X, pos.Y)}
                created_base_views.append(rec)
                v = SimpleNamespace(
                    Name=f"VIEW{len(self._items) + 1}",
                    Scale=float(scale),
                    Center=pos,
                    Left=pos.X - 2.0,
                    Top=pos.Y + 2.0,
                    Width=4.0,
                    Height=4.0,
                    ViewOrientation=int(orient),
                    ViewStyle=int(style),
                )
                self._items.append(v)
                return v

            def AddProjectedView(self, parent_view: Any, pos: Any, style: int) -> Any:
                v = SimpleNamespace(
                    Name=f"VIEW{len(self._items) + 1}",
                    Scale=parent_view.Scale,
                    Center=pos,
                    Left=pos.X - 2.0,
                    Top=pos.Y + 2.0,
                    Width=4.0,
                    Height=4.0,
                    ViewStyle=int(style),
                )
                self._items.append(v)
                return v

        sheet = SimpleNamespace(
            Name="BVCT-A3:1",
            Size=int(inv_enums.DrawingSheetSizeEnum.kA3DrawingSheetSize),
            Orientation=int(inv_enums.PageOrientationTypeEnum.kLandscapePageOrientation),
            DrawingViews=_MockDrawingViews(),
        )
        model_doc = SimpleNamespace(
            DocumentType=int(inv_enums.DocumentTypeEnum.kPartDocumentObject),
            ComponentDefinition=SimpleNamespace(
                RangeBox=_make_box_cm((0.0, 0.0, 0.0), (8.0, 6.0, 4.0)),  # 80x60x40 mm -> fits 1:1 on A3
            ),
        )
        app = SimpleNamespace(
            TransientGeometry=SimpleNamespace(CreatePoint2d=lambda x, y: SimpleNamespace(X=float(x), Y=float(y))),
            TransactionManager=None,
        )

        res = inv_drawing.auto_layout_standard_views(
            app,
            sheet,
            model_doc,
            paper_size="A3",
            orientation="landscape",
            include_top=True,
            include_side=True,
            include_isometric=True,
            allow_extended_scales=False,
            auto_name_sheet=False,
        )
        assert res["ok"] is True
        # Front fits at 1:1 (1.0), raw iso 0.8 must snap to standard STV C02 1:2 (0.5)
        front_rec = next(v for v in res["views"] if v["role"] == "front")
        iso_rec = next(v for v in res["views"] if v["role"] == "isometric")
        assert front_rec["scale"] == pytest.approx(1.0)
        assert iso_rec["scale"] == pytest.approx(0.5)
        assert res["layout"]["views_by_role"]["isometric"]["scale"] == pytest.approx(0.5)
        assert res["layout"]["views_by_role"]["isometric"]["scale_label"] == "1:2"
        assert created_base_views[1]["scale"] == pytest.approx(0.5)

    # --- 5b. Block 1 polish: inv_gdt_annotation.add_datum_identifier LeaderNote fallback shift ---

    def test_add_datum_identifier_leader_note_fallback_shifts_anchor_downward_when_y_end_lt_y_start(
        self,
    ) -> None:
        recorded_cols: list[list[tuple[float, float]]] = []

        def _add_leader_note(col: _StrictComObjCollection, text: str) -> Any:
            pts = [(col.Item(i).X, col.Item(i).Y) for i in range(1, col.Count + 1)]
            recorded_cols.append(pts)
            return SimpleNamespace(Text=text, Leader=SimpleNamespace(ArrowheadType=0))

        # Major 25 sheet: NO DatumIdentifierSymbols, NO FeatureControlFrames -> LeaderNote fallback
        sheet = SimpleNamespace(
            Name="BVCT:1",
            DrawingViews=_NonIterableComCollection([]),
            DrawingNotes=SimpleNamespace(LeaderNotes=SimpleNamespace(Add=_add_leader_note)),
        )
        dwg_doc = SimpleNamespace(
            DocumentType=int(inv_enums.DocumentTypeEnum.kDrawingDocumentObject),
            ActiveSheet=sheet,
            StylesManager=SimpleNamespace(),
        )
        app = SimpleNamespace(
            ActiveDocument=dwg_doc,
            TransientObjects=SimpleNamespace(CreateObjectCollection=_StrictComObjCollection),
            TransientGeometry=SimpleNamespace(CreatePoint2d=lambda x, y: SimpleNamespace(X=float(x), Y=float(y))),
            TransactionManager=None,
        )

        # y_end (126.0) < y_start (140.0): [A] text anchor must shift downward by 4.0 mm -> 136.0 mm (13.6 cm)
        res_down = inv_gdt_annotation.add_datum_identifier(
            app,
            dwg_doc,
            datum_label="A",
            target_point_mm=[140.0, 140.0],
            leader_points_mm=[[140.0, 140.0], [140.0, 126.0]],
        )
        assert res_down["ok"] is True
        assert res_down["method_used"] == "Sheet.DrawingNotes.LeaderNotes.Add(DatumFallback)"
        assert res_down["leader_points_mm"] == [[140.0, 136.0], [140.0, 126.0]]
        assert res_down["leader_points_cm"] == [[14.0, 13.6], [14.0, 12.6]]
        assert recorded_cols[0] == [(14.0, 13.6), (14.0, 12.6)]

        # y_end (154.0) >= y_start (140.0): anchor must NOT be shifted
        res_up = inv_gdt_annotation.add_datum_identifier(
            app,
            dwg_doc,
            datum_label="B",
            leader_points_mm=[[140.0, 140.0], [140.0, 154.0]],
        )
        assert res_up["ok"] is True
        assert res_up["leader_points_mm"] == [[140.0, 140.0], [140.0, 154.0]]
        assert recorded_cols[1] == [(14.0, 14.0), (14.0, 15.4)]

    # --- 5c. Block 1 polish: inv_drawing_review.audit_pdf_document Vietnamese diacritic filter ---

    def test_audit_pdf_document_ignores_combining_diacritic_and_tiny_accent_spans_but_flags_real_overlaps(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        pdf_file = tmp_path / "vietnamese_test.pdf"
        pdf_file.write_bytes(b"%PDF-1.4\n%%EOF\n")

        class _MockPage:
            def __init__(self, spans: list[dict[str, Any]]) -> None:
                self.rect = SimpleNamespace(width=841.89, height=595.28)
                self._spans = spans

            def get_text(self, mode: str) -> dict[str, Any]:
                assert mode == "dict"
                return {"blocks": [{"lines": [{"spans": self._spans}]}]}

            def get_drawings(self) -> list[Any]:
                return []

            def get_images(self) -> list[Any]:
                return []

        class _MockDoc:
            def __init__(self, spans: list[dict[str, Any]]) -> None:
                self._pages = [_MockPage(spans)]

            def __enter__(self) -> "_MockDoc":
                return self

            def __exit__(self, *_exc: Any) -> bool:
                return False

            def __len__(self) -> int:
                return len(self._pages)

            def __iter__(self) -> Any:
                return iter(self._pages)

        # Case 1: Vietnamese text overlapping separate combining acute (\u0301) and tiny (< 3.0 pt^2) accent span
        diacritic_spans = [
            {"text": "ĐỘ NHÁM BỀ MẶT", "bbox": [100.0, 100.0, 180.0, 112.0], "font": "ArialMT", "size": 9.0},
            {"text": "\u0301", "bbox": [110.0, 99.0, 114.0, 104.0], "font": "ArialMT", "size": 9.0},  # Mn mark
            {"text": "\u0302\u0301", "bbox": [120.0, 99.0, 124.0, 104.0], "font": "ArialMT", "size": 9.0},  # stacked Mn
            {"text": "´", "bbox": [130.0, 99.5, 132.0, 101.5], "font": "ArialMT", "size": 9.0},  # Sk modifier
            {"text": "^", "bbox": [140.0, 100.0, 141.5, 101.5], "font": "ArialMT", "size": 9.0},  # 2.25 pt^2 < 3.0
        ]
        monkeypatch.setattr(
            inv_drawing_review,
            "_try_import_fitz",
            lambda: SimpleNamespace(open=lambda _p: _MockDoc(diacritic_spans)),
        )
        audit_clean = inv_drawing_review.audit_pdf_document(pdf_file)
        assert audit_clean["ok"] is True
        assert audit_clean["overlaps"] == []

        # Case 2: Real multi-character overlapping dimension/label spans MUST still be detected
        real_overlap_spans = [
            {"text": "Ø25 H7", "bbox": [100.0, 100.0, 140.0, 110.0], "font": "ArialMT", "size": 9.0},
            {"text": "120 ±0,1", "bbox": [125.0, 102.0, 170.0, 112.0], "font": "ArialMT", "size": 9.0},
        ]
        monkeypatch.setattr(
            inv_drawing_review,
            "_try_import_fitz",
            lambda: SimpleNamespace(open=lambda _p: _MockDoc(real_overlap_spans)),
        )
        audit_overlap = inv_drawing_review.audit_pdf_document(pdf_file)
        assert len(audit_overlap["overlaps"]) == 1
        assert audit_overlap["overlaps"][0]["first_text"] == "Ø25 H7"
        assert audit_overlap["overlaps"][0]["second_text"] == "120 ±0,1"
