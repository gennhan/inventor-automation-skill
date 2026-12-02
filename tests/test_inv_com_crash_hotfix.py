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
import inv_drawing  # noqa: E402
import inv_enums  # noqa: E402
import inv_gdt_annotation  # noqa: E402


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

        # Unrelated note preserved; zero TCVN 2263-1 text remains; ISO 2768-mK note present
        assert notes_col.Count == 2
        remaining_texts = [notes_col.Item(i).Text for i in range(1, notes_col.Count + 1)]
        assert "Mạ kẽm điện phân 8 um." in remaining_texts
        assert not any("TCVN 2263" in t.upper() for t in remaining_texts)
        assert any("ISO 2768-mK" in t for t in remaining_texts)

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
