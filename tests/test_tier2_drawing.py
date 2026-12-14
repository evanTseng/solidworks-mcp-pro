"""測試 Tier 2 繪圖補齊工具（sheet_ops / symbols / notes / table_ops /
views_extra / balloons），不需要真正的 SolidWorks。

重點在驗證 late-binding 的陷阱已正確處理：
- `GetCurrentSheet` 回傳 None 時要退回 `GetSheetNames`
- `ISheet::Name` 讀不到，必須用 `GetName()`
- 插入式 API 回傳 None 但成功，必須用計數器 delta 判定
- `sheet.GetViews` 是快照，建立視圖後要重取
- 失敗要回報警告而不是假裝成功
"""

import asyncio
import json
from typing import Any
from unittest.mock import MagicMock

import pytest

try:
    from tools import balloons, notes, sheet_ops, symbols, table_ops, views_extra

    HAS_PYWIN32 = True
except ImportError:
    HAS_PYWIN32 = False

pytestmark = pytest.mark.skipif(
    not HAS_PYWIN32, reason="需要 pywin32（僅在 SW 主機上可用）"
)


def _payload(doc, path="C:/tmp/d.slddrw"):
    return {
        "doc": doc,
        "path": path,
        "source": "open",
        "errors": 0,
        "warnings": 0,
    }


def _make_doc(sheet_names=("Sheet1",), views=()):
    """組一個最小可用的假工程圖；GetCurrentSheet 一律回 None（實機行為）。"""
    doc = MagicMock()
    doc.GetType = 3  # SW_DOC_DRAWING
    doc.GetPathName = "C:/tmp/d.slddrw"
    doc.GetSheetNames = list(sheet_names)
    doc.GetCurrentSheet.return_value = None  # 實測 late binding 就是 None

    class _Sheet:
        """用真實類別而非 MagicMock：GetName 是方法、Name 讀不到。"""

        def __init__(self, name, view_list):
            self._name = name
            self.Name = None  # 實測讀不到
            self.GetViews = list(view_list)

        def GetName(self):
            return self._name

        def __repr__(self):
            return f"<FakeSheet {self._name}>"

    sheet = _Sheet(sheet_names[0], views)

    def fake_sheet(name):
        return sheet if name in sheet_names else None

    doc.Sheet.side_effect = fake_sheet
    doc.fake_sheet_obj = sheet
    return doc


class _FakeView:
    """IView 替身：計數器是屬性數值（實機 late binding 就是這樣讀的）。"""

    def __init__(self, name, ann=0, note_count=0, edges=()):
        self.Name = name
        self.Type = 4
        # 計數器存實際值，透過 property 讀出（模擬 COM 的屬性語意）
        self.counts: dict[str, Any] = {
            "GetAnnotationCount": ann,
            "GetMultiJogLeaderCount": 0,
            "GetNoteCount": note_count,
            "GetCenterMarkCount": 0,
            "GetCenterLineCount": 0,
            "GetDatumTagCount": 0,
            "GetDatumTargetSymCount": 0,
            "GetWeldSymbolCount": 0,
            "GetSFSymbolCount": 0,
            "GetGTolCount": 0,
            "GetDatumOriginCount": 0,
            "GetSurfaceFinishCount": 0,
            "GetHoleTableCount": 0,
            "GetBreakOutSectionCount": 0,
        }
        self.GetNotes = []
        self.GetEdges = list(edges)
        self.selected: list[Any] = []
        self.SelectEntity = self._select_entity

    def _select_entity(self, entity, append=False):
        self.selected.append((entity, append))
        return True

    def __getattr__(self, item):
        """把 counts 中的計數器當成屬性讀出（COM 就是屬性）。"""
        counts = self.__dict__.get("counts")
        if counts and item in counts:
            value = counts[item]
            return value() if callable(value) else value
        raise AttributeError(item)

    def __repr__(self):
        return f"<FakeView {self.Name}>"


def _make_view(name, ann=0, note_count=0, edges=()):
    return _FakeView(name, ann=ann, note_count=note_count, edges=edges)


# --------------------------------------------------------------------------
# 圖頁解析：GetCurrentSheet 陷阱
# --------------------------------------------------------------------------


def test_sheet_ops_resolve_sheet_survives_none_current_sheet(monkeypatch):
    doc = _make_doc()
    monkeypatch.setattr(sheet_ops, "resolve_document", lambda *a, **k: _payload(doc))
    sheet, name = sheet_ops._resolve_sheet(doc, None)
    assert name == "Sheet1"
    assert sheet is doc.fake_sheet_obj


def test_revision_table_uses_2024_signature(monkeypatch):
    doc = _make_doc()
    bound_sheet = MagicMock()
    bound_sheet.InsertRevisionTable2.return_value = MagicMock()
    monkeypatch.setattr(sheet_ops, "resolve_document", lambda *a, **k: _payload(doc))
    monkeypatch.setattr(sheet_ops, "_sheet_interface", lambda value: bound_sheet)

    result = sheet_ops._set_sheet_properties(
        None, None, None, None, None, None, True, "bottom_right", True
    )

    bound_sheet.InsertRevisionTable2.assert_called_once_with(
        True, 0.0, 0.0, 4, "", 1, True
    )
    assert "插入修訂表（bottom_right）" in result["changes"]


def test_title_block_builds_from_selected_sheet_notes(monkeypatch):
    doc = _make_doc()
    sheet_view = MagicMock()
    sheet_view.Type = 1
    note_a = MagicMock()
    note_b = MagicMock()
    note_a.GetText.return_value = "DRAWN BY"
    note_b.GetText.return_value = "CHECKED BY"
    sheet_view.GetNotes = [note_a, note_b]
    doc.fake_sheet_obj.GetViews = [sheet_view]

    bound_sheet = MagicMock()
    bound_sheet.GetTitleBlock.return_value = None
    bound_sheet.InsertTitleBlock.return_value = MagicMock()
    monkeypatch.setattr(sheet_ops, "resolve_document", lambda *a, **k: _payload(doc))
    monkeypatch.setattr(sheet_ops, "_sheet_interface", lambda value: bound_sheet)
    monkeypatch.setattr(sheet_ops, "bind_varray", lambda notes: ("notes", len(notes)))

    result = sheet_ops._set_sheet_properties(
        None, None, None, None, None, "*", False, None, True
    )

    bound_sheet.InsertTitleBlock.assert_called_once_with(("notes", 2))
    assert "建立標題欄（2 個註記）" in result["changes"]


def test_views_extra_sheet_survives_none_current_sheet(monkeypatch):
    doc = _make_doc()
    monkeypatch.setattr(
        views_extra, "resolve_document", lambda *a, **k: _payload(doc)
    )
    assert views_extra._sheet(doc) is doc.fake_sheet_obj


def test_balloons_sheet_survives_none_current_sheet(monkeypatch):
    doc = _make_doc()
    monkeypatch.setattr(balloons, "resolve_document", lambda *a, **k: _payload(doc))
    assert balloons._sheet(doc) is doc.fake_sheet_obj


def test_table_ops_insert_uses_sheet_names(monkeypatch):
    doc = _make_doc()
    table = MagicMock()
    table.Title = "一般表格"
    table.RowCount = 2
    table.ColumnCount = 2
    doc.Extension.InsertGeneralTableAnnotation.return_value = table
    monkeypatch.setattr(table_ops, "resolve_document", lambda *a, **k: _payload(doc))
    table_ops._REGISTRY.clear()

    result = table_ops._insert_general_table(None, 0.1, 0.1, 2, 2, None, "")
    assert result["registered"] is True
    table_ops._REGISTRY.clear()


def test_views_extra_sheet_name_uses_getname(monkeypatch):
    """`ISheet::Name` 讀不到，必須改用 `GetName()`。"""
    view = _make_view("Drawing View1", ann=2)
    doc = _make_doc(views=[view])
    monkeypatch.setattr(
        views_extra, "resolve_document", lambda *a, **k: _payload(doc)
    )
    result = views_extra._list_views_detail(None)
    assert result["sheet"] == "Sheet1"


def test_views_extra_rejects_unknown_sheet():
    doc = _make_doc()
    with pytest.raises(Exception):
        views_extra._sheet(doc, "NoSuchSheet")


# --------------------------------------------------------------------------
# views_extra：輔助視圖需要多條邊線
# --------------------------------------------------------------------------


def test_auxiliary_view_selects_multiple_edges(monkeypatch):
    """實測只選 1 條邊線會靜默失敗，因此預設要選多條。"""
    view = _make_view("Drawing View1", edges=["e0", "e1", "e2", "e3"])
    doc = _make_doc(views=[view])
    monkeypatch.setattr(
        views_extra, "resolve_document", lambda *a, **k: _payload(doc)
    )

    created = _make_view("工程視圖1")
    doc.CreateAuxiliaryViewAt2.return_value = created

    # 模擬實機：建立視圖後再取 Sheet(name) 才會看到新視圖（快照語意）
    sheet_obj = doc.fake_sheet_obj
    original_call = doc.Sheet.side_effect
    state = {"calls": 0}

    def refreshed(name):
        sheet = original_call(name)
        state["calls"] += 1
        if sheet is not None and state["calls"] > 1:
            sheet_obj.GetViews = [view, created]
        return sheet

    doc.Sheet.side_effect = refreshed

    result = views_extra._create_auxiliary_view(
        None, "Drawing View1", 0, 0.3, 0.3, 0.0, "aux", False
    )
    assert result["edges_selected"] == 3
    assert len(view.selected) == 3
    assert result["created"] is True
    assert result["new_view"] == "工程視圖1"
    assert result["views_before"] == 1
    assert result["views_after"] == 2


def test_auxiliary_view_reports_failure_honestly(monkeypatch):
    view = _make_view("Drawing View1", edges=["e0"])
    doc = _make_doc(views=[view])
    doc.CreateAuxiliaryViewAt2.return_value = None
    monkeypatch.setattr(
        views_extra, "resolve_document", lambda *a, **k: _payload(doc)
    )

    result = views_extra._create_auxiliary_view(
        None, "Drawing View1", 0, 0.3, 0.3, 0.0, "aux", False
    )
    assert result["created"] is False
    assert any("未建立" in w for w in result["warnings"])


def test_auxiliary_view_rejects_out_of_range_edge(monkeypatch):
    view = _make_view("Drawing View1", edges=["e0"])
    doc = _make_doc(views=[view])
    monkeypatch.setattr(
        views_extra, "resolve_document", lambda *a, **k: _payload(doc)
    )
    result = views_extra._create_auxiliary_view(
        None, "Drawing View1", 99, 0.3, 0.3, 0.0, "aux", False
    )
    assert any("超出範圍" in w for w in result["warnings"])


def test_break_view_uses_iview_insert_break_with_view_relative_positions(monkeypatch):
    """IDrawingDoc::InsertBreak* 在 SW 2024 不產生中斷線；改用 IView::InsertBreak，
    位置要換算成相對視圖中心。"""
    view = _make_view("Drawing View1")
    doc = _make_doc(views=[view])
    drawing = MagicMock()
    drawing.ActivateView.return_value = True
    bound_view = MagicMock()
    bound_view.Position = (0.20, 0.15)
    bound_view.GetOutline.return_value = (0.10, 0.12, 0.30, 0.18)
    state = {"inserted": False}
    bound_view.GetBreakLines.side_effect = lambda: [MagicMock()] if state["inserted"] else []
    bound_view.InsertBreak.side_effect = lambda *a: state.__setitem__("inserted", True)

    monkeypatch.setattr(views_extra, "resolve_document", lambda *a, **k: _payload(doc))
    monkeypatch.setattr(views_extra, "_drawing_interface", lambda value: drawing)
    monkeypatch.setattr(views_extra, "_view_interface", lambda value: bound_view)
    monkeypatch.setattr(views_extra, "_select_by_id", lambda *a, **k: True)
    monkeypatch.setattr(views_extra, "bind", lambda obj, interface: obj)
    monkeypatch.setattr(views_extra, "gen_module", lambda: MagicMock())

    result = views_extra._create_break_view(
        None, "vertical", [], [0.22, 0.18], "Drawing View1"
    )

    orientation, first, second, style = bound_view.InsertBreak.call_args.args
    assert orientation == views_extra.BREAK_ORIENTATIONS["vertical"] == 2
    assert first == pytest.approx(-0.02)
    assert second == pytest.approx(0.02)
    assert style == views_extra.BREAK_STYLE_ZIGZAG
    drawing.InsertBreakVertical.assert_not_called()
    assert result["view_broken"] is True
    assert result["warnings"] == []


def test_break_view_warns_when_positions_outside_outline(monkeypatch):
    view = _make_view("Drawing View1")
    doc = _make_doc(views=[view])
    drawing = MagicMock()
    drawing.ActivateView.return_value = True
    bound_view = MagicMock()
    bound_view.Position = (0.20, 0.15)
    bound_view.GetOutline.return_value = (0.10, 0.12, 0.30, 0.18)
    bound_view.GetBreakLines.return_value = []

    monkeypatch.setattr(views_extra, "resolve_document", lambda *a, **k: _payload(doc))
    monkeypatch.setattr(views_extra, "_drawing_interface", lambda value: drawing)
    monkeypatch.setattr(views_extra, "_view_interface", lambda value: bound_view)
    monkeypatch.setattr(views_extra, "_select_by_id", lambda *a, **k: True)
    monkeypatch.setattr(views_extra, "bind", lambda obj, interface: obj)
    monkeypatch.setattr(views_extra, "gen_module", lambda: MagicMock())

    result = views_extra._create_break_view(
        None, "horizontal", [0.01, 0.02], [], "Drawing View1"
    )

    assert result["view_broken"] is False
    assert any("外框" in w for w in result["warnings"])


def test_crop_builds_profile_and_calls_crop2_signature(monkeypatch):
    view = _make_view("Drawing View1")
    doc = _make_doc(views=[view])
    drawing = MagicMock()
    bound_view = MagicMock()
    bound_view.Crop2.return_value = 1
    profile = {"points": [[0.0, 0.0, 0.0]] * 3, "segments": 3}

    monkeypatch.setattr(views_extra, "resolve_document", lambda *a, **k: _payload(doc))
    monkeypatch.setattr(views_extra, "_drawing_interface", lambda value: drawing)
    monkeypatch.setattr(views_extra, "_view_interface", lambda value: bound_view)
    monkeypatch.setattr(views_extra, "_create_closed_profile", lambda *a, **k: profile)

    points = [[0.0, 0.0], [0.02, 0.0], [0.01, 0.01]]
    result = views_extra._crop_view(None, "Drawing View1", 2, True, points)

    bound_view.Crop2.assert_called_once_with(False, False, 2)
    assert result["cropped"] is True
    assert result["profile_segments"] == 3


def test_breakout_builds_profile_before_creating_section(monkeypatch):
    view = _make_view("Drawing View1")
    doc = _make_doc(views=[view])
    drawing = MagicMock()
    counts = {"n": 0}
    view.counts["GetBreakOutSectionCount"] = lambda: counts["n"]
    drawing.CreateBreakOutSection.side_effect = lambda depth: counts.__setitem__("n", 1) or True

    monkeypatch.setattr(views_extra, "resolve_document", lambda *a, **k: _payload(doc))
    monkeypatch.setattr(views_extra, "_drawing_interface", lambda value: drawing)
    monkeypatch.setattr(
        views_extra,
        "_create_closed_profile",
        lambda *a, **k: {"points": [[0.0, 0.0, 0.0]] * 3, "segments": 3},
    )

    result = views_extra._create_break_out_section(
        None, "Drawing View1", 0.02, [[0, 0], [0.01, 0], [0, 0.01]]
    )

    drawing.CreateBreakOutSection.assert_called_once_with(0.02)
    assert result["created"] is True
    assert result["sections_after"] == 1


# --------------------------------------------------------------------------
# symbols：插入 API 回傳 None 但成功，必須靠計數器判定
# --------------------------------------------------------------------------


def test_datum_tag_success_detected_by_counter(monkeypatch):
    """`InsertDatumTag()` 回傳 None 但實際成功，必須看 GetDatumTagCount。"""
    view = _make_view("Drawing View1", edges=["e0", "e1"])
    counters = {"n": 0}

    def bump(*_a, **_k):
        counters["n"] += 1
        return None

    view.counts["GetDatumTagCount"] = lambda: counters["n"]
    doc = _make_doc(views=[view])
    doc.InsertDatumTag.side_effect = bump
    monkeypatch.setattr(symbols, "resolve_document", lambda *a, **k: _payload(doc))
    monkeypatch.setattr(symbols, "_drawing_interface", lambda value: value)

    result = symbols._datum_and_gtol(None, "Drawing View1", ["A", "B"], "")
    assert result["datum_tags_added"] == 2
    assert result["datum_tags_before"] == 0
    assert result["datum_tags_after"] == 2


def test_center_marks_warns_without_circular_edges(monkeypatch):
    """沒有圓邊線時中心符號建不起來，要回報警告而不是假裝成功。"""
    view = _make_view("Drawing View1", edges=["e0"])
    view.counts["GetCenterMarkCount"] = 0
    doc = _make_doc(views=[view])
    monkeypatch.setattr(symbols, "resolve_document", lambda *a, **k: _payload(doc))
    monkeypatch.setattr(symbols, "_drawing_interface", lambda value: value)

    result = symbols._center_marks_and_lines(None, "Drawing View1", 4)
    assert result["total_center_marks_added"] == 0
    # 警告掛在單一視圖的結果裡
    assert result["views"][0]["warnings"]


def test_center_lines_use_early_bound_drawing_interface(monkeypatch):
    edges = []
    for _ in range(2):
        edge = MagicMock()
        curve = MagicMock()
        curve.IsCircle = True
        edge.GetCurve = curve
        edges.append(edge)
    view = _make_view("Drawing View1", edges=edges)
    doc = _make_doc(views=[view])
    counters = {"marks": 0, "lines": 0}
    view.counts["GetCenterMarkCount"] = lambda: counters["marks"]
    view.counts["GetCenterLineCount"] = lambda: counters["lines"]
    doc.InsertCenterMark3.side_effect = lambda *a: counters.__setitem__("marks", 2)
    doc.InsertCenterLine2.side_effect = lambda: counters.__setitem__("lines", 1)

    monkeypatch.setattr(symbols, "resolve_document", lambda *a, **k: _payload(doc))
    monkeypatch.setattr(symbols, "_drawing_interface", lambda value: value)

    result = symbols._center_marks_and_lines(None, "Drawing View1", 4)

    doc.InsertCenterLine2.assert_called_once_with()
    assert result["total_center_marks_added"] == 2
    assert result["total_center_lines_added"] == 1


def test_gtol_uses_complete_set_frame_signature(monkeypatch):
    view = _make_view("Drawing View1", edges=["e0"])
    doc = _make_doc(views=[view])
    count = {"n": 0}
    view.counts["GetGTolCount"] = lambda: count["n"]
    gtol = MagicMock()

    def new_gtol():
        count["n"] = 1
        return gtol

    doc.NewGtol.side_effect = new_gtol
    monkeypatch.setattr(symbols, "resolve_document", lambda *a, **k: _payload(doc))
    monkeypatch.setattr(symbols, "_drawing_interface", lambda value: value)

    result = symbols._datum_and_gtol(None, "Drawing View1", [], "0.1|A")

    gtol.SetFrameValues2.assert_called_once_with(1, "0.1|A", "", "", "", "")
    assert result["gtol_created"] is True


def test_weld_symbol_uses_documented_argument_order(monkeypatch):
    view = _make_view("Drawing View1", edges=["e0"])
    doc = _make_doc(views=[view])
    count = {"n": 0}
    view.counts["GetWeldSymbolCount"] = lambda: count["n"]
    doc.InsertWeldSymbol.side_effect = lambda *a: count.__setitem__("n", 1)
    monkeypatch.setattr(symbols, "resolve_document", lambda *a, **k: _payload(doc))
    monkeypatch.setattr(symbols, "_drawing_interface", lambda value: value)

    result = symbols._surface_finish_and_weld(
        None, "Drawing View1", None, "horizontal", "fillet", "3", "20"
    )

    args = doc.InsertWeldSymbol.call_args.args
    assert args[:3] == ("3", "fillet", "20")
    assert result["weld_created"] is True


# --------------------------------------------------------------------------
# notes：GetNoteCount delta 跨所有視圖
# --------------------------------------------------------------------------


def test_note_created_detected_across_views(monkeypatch):
    """實測註記可能落在別的視圖，必須跨所有視圖比對 GetNoteCount。"""
    v1 = _make_view("Drawing View1", note_count=0)
    v2 = _make_view("Drawing View2", note_count=0)
    counts = {"Drawing View1": 0, "Drawing View2": 0}

    for v in (v1, v2):
        v.counts["GetNoteCount"] = (lambda n: (lambda: counts[n]))(v.Name)

    doc = _make_doc(views=[v1, v2])
    doc.CreateText2.return_value = None
    doc.NewNote.return_value = None

    def insert(*_a, **_k):
        counts["Drawing View2"] += 1
        return None

    doc.InsertNewNote2.side_effect = insert
    monkeypatch.setattr(notes, "resolve_document", lambda *a, **k: _payload(doc))
    monkeypatch.setattr(notes, "_drawing_interface", lambda value: value)

    result = notes._add_note(None, "TEST", 0.1, 0.1, 0.0, 0.0, False, "Drawing View1")
    assert result["created"] is True


def test_note_create_text_uses_requested_position(monkeypatch):
    view = _make_view("Drawing View1", note_count=0)
    doc = _make_doc(views=[view])
    note = MagicMock()
    doc.CreateText2.return_value = note
    monkeypatch.setattr(notes, "resolve_document", lambda *a, **k: _payload(doc))
    monkeypatch.setattr(notes, "_drawing_interface", lambda value: value)

    result = notes._add_note(None, "TEST", 0.1, 0.2, 0.0, 0.0, False, None)

    doc.CreateText2.assert_called_once_with("TEST", 0.1, 0.2, 0.0, 0.0035, 0.0)
    assert result["created"] is True
    assert result["positioned"] is True


def test_note_reports_not_created_when_counts_unchanged(monkeypatch):
    v1 = _make_view("Drawing View1", note_count=0)
    doc = _make_doc(views=[v1])
    doc.CreateText2.return_value = None
    doc.NewNote.return_value = None
    doc.InsertNewNote2.return_value = None
    monkeypatch.setattr(notes, "resolve_document", lambda *a, **k: _payload(doc))
    monkeypatch.setattr(notes, "_drawing_interface", lambda value: value)

    result = notes._add_note(None, "TEST", 0.1, 0.1, 0.0, 0.0, False, "Drawing View1")
    assert result["created"] is False
    assert any("GetNoteCount" in w for w in result["warnings"])


def test_revision_symbol_uses_early_bound_interface_and_counter(monkeypatch):
    view = _make_view("Drawing View1", ann=0)
    doc = _make_doc(views=[view])
    count = {"n": 0}
    view.counts["GetAnnotationCount"] = lambda: count["n"]
    doc.InsertRevisionSymbol.side_effect = lambda *a: count.__setitem__("n", count["n"] + 1)
    monkeypatch.setattr(notes, "resolve_document", lambda *a, **k: _payload(doc))
    monkeypatch.setattr(notes, "_drawing_interface", lambda value: value)

    result = notes._add_revision_symbol(None, "Drawing View1", 2, 0.1, 0.1, 0.01)

    assert doc.InsertRevisionSymbol.call_count == 2
    assert result["created"] == 2
    assert result["annotations_after"] == 2


def test_multi_jog_leader_uses_counter_when_return_is_none(monkeypatch):
    view = _make_view("Drawing View1", ann=0, edges=["e0"])
    doc = _make_doc(views=[view])
    count = {"n": 0}
    view.counts["GetMultiJogLeaderCount"] = lambda: count["n"]
    doc.InsertMultiJogLeader3.side_effect = lambda *a: count.__setitem__("n", 1)
    monkeypatch.setattr(notes, "resolve_document", lambda *a, **k: _payload(doc))
    monkeypatch.setattr(notes, "_drawing_interface", lambda value: value)
    monkeypatch.setattr(notes, "_math_points", lambda points: tuple(tuple(p) for p in points))

    points = [[0.0, 0.0], [0.01, 0.01], [0.02, 0.01]]
    result = notes._add_multi_jog_leader(None, "Drawing View1", points)

    assert result["created"] is True
    assert result["points"][0] == [0.0, 0.0, 0.0]
    assert result["annotations_after"] == 1


# --------------------------------------------------------------------------
# balloons
# --------------------------------------------------------------------------


def test_stacked_balloon_reports_counter_delta(monkeypatch):
    view = _make_view("Drawing View1", ann=6, edges=["e0", "e1", "e2"])
    doc = _make_doc(views=[view])
    state = {"ann": 6}
    view.counts["GetAnnotationCount"] = lambda: state["ann"]

    doc.Extension.CreateStackedBalloonOptions.return_value = None

    def insert(*_a, **_k):
        state["ann"] = 7
        return None

    doc.Extension.InsertStackedBalloon.side_effect = insert
    monkeypatch.setattr(balloons, "resolve_document", lambda *a, **k: _payload(doc))
    monkeypatch.setattr(balloons, "_extension_interface", lambda value: value.Extension)

    result = balloons._add_stacked_balloon(
        None, "Drawing View1", [0, 1, 2], "circular", "2char", "", "", 3, False
    )
    assert result["notes_before"] == 6
    assert result["notes_after"] == 7
    assert result["created"] is True
    assert result["edges_selected"] == 3
    # options 取不到時必須誠實告知已退化
    assert any("InsertStackedBalloon" in w for w in result["warnings"])


def test_stacked_balloon_uses_early_bound_options(monkeypatch):
    view = _make_view("Drawing View1", ann=0, edges=["e0"])
    doc = _make_doc(views=[view])
    count = {"n": 0}
    view.counts["GetAnnotationCount"] = lambda: count["n"]
    options = MagicMock()
    doc.Extension.CreateStackedBalloonOptions.return_value = options
    doc.Extension.InsertStackedBalloon2.side_effect = lambda value: count.__setitem__("n", 1)

    monkeypatch.setattr(balloons, "resolve_document", lambda *a, **k: _payload(doc))
    monkeypatch.setattr(balloons, "_extension_interface", lambda value: value.Extension)
    monkeypatch.setattr(balloons, "bind", lambda obj, interface: obj)
    monkeypatch.setattr(balloons, "gen_module", lambda: MagicMock())

    result = balloons._add_stacked_balloon(
        None, "Drawing View1", [0], "square", "user", "A", "B", 2, True
    )

    assert options.Style == 11
    assert options.Size == 6
    assert options.UpperTextContent == 0
    assert options.LowerTextContent == 0
    doc.Extension.InsertStackedBalloon2.assert_called_once_with(options)
    assert result["created"] is True


def test_stacked_balloon_rejects_all_out_of_range(monkeypatch):
    view = _make_view("Drawing View1", ann=0, edges=["e0"])
    doc = _make_doc(views=[view])
    monkeypatch.setattr(balloons, "resolve_document", lambda *a, **k: _payload(doc))
    monkeypatch.setattr(balloons, "_extension_interface", lambda value: value.Extension)

    with pytest.raises(Exception):
        balloons._add_stacked_balloon(
            None, "Drawing View1", [5, 9], "circular", "2char", "", "", 3, False
        )


def test_list_balloons_warns_when_notes_are_not_enumerable(monkeypatch):
    """視圖未公開 GetNotes 結果時要回報列舉限制。"""
    view = _make_view("Drawing View1", ann=1)
    doc = _make_doc(views=[view])
    monkeypatch.setattr(balloons, "resolve_document", lambda *a, **k: _payload(doc))
    monkeypatch.setattr(balloons, "_view_interface", lambda value: value)
    monkeypatch.setattr(balloons, "_note_interface", lambda value: value)

    result = balloons._list_balloons(None)
    assert result["balloon_count"] == 0
    assert any("未找到可列舉的氣球" in w for w in result["warnings"])


def test_balloon_style_lookup_rejects_bad_name():
    with pytest.raises(Exception):
        balloons._lookup(balloons.BALLOON_STYLES, "hexagonal", "style")
    assert balloons._lookup(balloons.BALLOON_STYLES, 4, "style") == 4


# --------------------------------------------------------------------------
# table_ops
# --------------------------------------------------------------------------


def test_table_registry_is_keyed_by_path_not_object_identity():
    """每次 resolve_document 都回新包裝，因此不能用 id(doc) 當 key。"""
    doc1 = MagicMock()
    doc1.GetPathName = "C:/tmp/a.slddrw"
    doc2 = _make_doc()
    doc2.GetPathName = "C:/tmp/a.slddrw"
    table = MagicMock()

    table_ops._REGISTRY.clear()
    table_ops._register(doc1, "Sheet1", table)
    found = table_ops._tables(doc2)
    assert found
    assert found[0][1] is table
    table_ops._REGISTRY.clear()


def test_export_rejects_unknown_format():
    with pytest.raises(Exception):
        table_ops._export_table(None, "C:/tmp/out.xyz", "parquet")


def test_sort_bom_requires_bom_table(monkeypatch):
    view = _make_view("Drawing View1")
    doc = _make_doc(views=[view])
    doc.GetTitle = "d.slddrw"
    monkeypatch.setattr(table_ops, "resolve_document", lambda *a, **k: _payload(doc))
    table_ops._REGISTRY.clear()

    class _PlainTable:
        """沒有 GetBomTableSortData 的一般表格（MagicMock 會被誤判成 BOM）。"""

        Title = "一般表格"
        RowCount = 2
        ColumnCount = 2

    table_ops._register(doc, "Drawing View1", _PlainTable())

    with pytest.raises(Exception) as excinfo:
        table_ops._sort_bom_table(None, 0, 1, True, "numeric")
    assert "BOM" in str(excinfo.value)
    table_ops._REGISTRY.clear()


# --------------------------------------------------------------------------
# sheet_ops：紙張尺寸
# --------------------------------------------------------------------------


def test_known_paper_sizes_match_verified_values():
    """尺寸出自 ISheet::GetSize 實測，不是文件上的名目值。"""
    assert sheet_ops._VERIFIED_SIZES[6] == ("A4", 297.0, 210.0)
    assert sheet_ops._VERIFIED_SIZES[7] == ("A4", 210.0, 297.0)
    assert sheet_ops._VERIFIED_SIZES[8] == ("A3", 420.0, 297.0)
    assert sheet_ops._VERIFIED_SIZES[9] == ("A2", 594.0, 420.0)
    assert sheet_ops._VERIFIED_SIZES[10] == ("A1", 841.0, 594.0)
    assert sheet_ops._VERIFIED_SIZES[11] == ("A0", 1189.0, 841.0)


def test_scale_mode_lookup():
    assert sheet_ops.SCALE_MODES["sheet"] == 0
    assert sheet_ops.SCALE_MODES["custom"] == 2


# --------------------------------------------------------------------------
# 工具註冊
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "module,expected",
    [
        (symbols, 4),
        (notes, 5),
        (table_ops, 4),
        (views_extra, 5),
        (balloons, 3),
    ],
)
def test_register_tools_adds_expected_counts(module, expected):
    captured = {}
    mcp = MagicMock()

    def capture(*a, **k):
        def deco(fn):
            captured[fn.__name__] = fn
            return fn

        return deco

    mcp.tool.side_effect = capture
    module.register_tools(mcp, MagicMock())
    assert len(captured) == expected


def test_handler_returns_json_string(monkeypatch):
    """handler 回傳值必須是 JSON 字串（MCP 傳輸要求）。"""
    view = _make_view("Drawing View1", ann=0)
    doc = _make_doc(views=[view])
    monkeypatch.setattr(
        views_extra, "resolve_document", lambda *a, **k: _payload(doc)
    )

    captured = {}
    mcp = MagicMock()

    def capture(*a, **k):
        def deco(fn):
            captured[fn.__name__] = fn
            return fn

        return deco

    mcp.tool.side_effect = capture
    class _InlineSW:
        """把 execute 直接轉成同步呼叫，模擬 SWConnection 的行為。"""

        async def execute(self, func, *a, timeout=None, **kw):
            return func(*a, **kw)

    views_extra.register_tools(mcp, _InlineSW())

    fn = captured["list_views_detail"]
    out = asyncio.run(fn())
    assert isinstance(out, str)
    assert json.loads(out)["view_count"] == 1
