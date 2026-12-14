"""回歸測試：圖紙大小代碼與視圖比例（不需 SolidWorks）。

2026-12-14 真機（SW 2024 SP05）實測：
- swDwgPaperSizes_e：6 = A4 橫 297×210、7 = A4 直、8 = A3 420×297、
  9 = A2 594×420、10 = A1 841×594、11 = A0 1189×841。
  舊對照表把 A3 寫成 9（create_drawing 建出 A2）或 6（set_sheet_properties 設成 A4）。
- `IView.ScaleRatio = (1, n)` 不報錯也不生效；要 `UseSheetScale = False` 再設 `ScaleDecimal`。
- `ISheet.SetSize` 在同一張圖頁連續呼叫時會隔一次失敗（回 False、尺寸不變）。
"""

from unittest.mock import MagicMock, patch

import pytest

try:
    from tools import drawing, sheet_ops

    HAS_DEPS = True
except ImportError:
    HAS_DEPS = False

pytestmark = pytest.mark.skipif(not HAS_DEPS, reason="需要 mcp/pywin32 依賴")

from errors import SWError  # noqa: E402


# --------------------------------------------------------------------------
# 紙張代碼
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "paper, code",
    [("A4", 6), ("A4V", 7), ("A3", 8), ("A2", 9), ("A1", 10), ("A0", 11)],
)
def test_create_drawing_uses_measured_paper_codes(paper, code):
    with patch("tools.drawing.SWConnection") as MockSW:
        app = MagicMock()
        app.NewDocument.return_value = MagicMock(GetTitle="Draw1")
        MockSW.get_instance.return_value.get_app.return_value = app

        drawing._create_drawing("C:/t.drwdot", paper)

    assert app.NewDocument.call_args[0][1] == code


def test_create_drawing_unknown_paper_falls_back_to_a3_code():
    with patch("tools.drawing.SWConnection") as MockSW, \
            patch("tools.drawing.config.DEFAULT_PAPER_SIZE", "A3"):
        app = MagicMock()
        app.NewDocument.return_value = MagicMock(GetTitle="Draw1")
        MockSW.get_instance.return_value.get_app.return_value = app

        drawing._create_drawing("C:/t.drwdot", "LETTER")

    assert app.NewDocument.call_args[0][1] == 8


def test_drawing_and_sheet_ops_agree_on_paper_codes():
    for name, code in drawing.SW_DRAWING_PAPER_SIZE.items():
        assert sheet_ops.PAPER_SIZES[name] == code, name


def test_layout_sizes_match_paper_codes():
    """版面計算用的 mm 尺寸要和代碼實測尺寸一致。"""
    for name, code in drawing.SW_DRAWING_PAPER_SIZE.items():
        _, w, h = sheet_ops._VERIFIED_SIZES[code]
        assert drawing.PAPER_SIZE_MM[name] == (w, h), name


class _FlakySheet:
    """模擬實機 SetSize：成功的下一次一定失敗，且尺寸不變。"""

    def __init__(self, code):
        self.code = code
        self.calls = []
        self._fail_next = False
        self.GetViews = []

    def SetSize(self, code, width, height):
        self.calls.append(code)
        if self._fail_next:
            self._fail_next = False
            return False
        self.code = code
        self._fail_next = True
        return True


def _run_set_paper(monkeypatch, sheet, paper):
    doc = MagicMock()
    doc.GetType = 3
    doc.GetCurrentSheet.return_value = None
    monkeypatch.setattr(
        sheet_ops, "resolve_document",
        lambda *a, **k: {"doc": doc, "path": "C:/d.slddrw", "source": "open"},
    )
    monkeypatch.setattr(sheet_ops, "_resolve_sheet", lambda d, n: (sheet, "Sheet1"))
    monkeypatch.setattr(
        sheet_ops, "_read_paper_size",
        lambda s: {"code": s.code, "name": None, "width_mm": None, "height_mm": None},
    )
    return sheet_ops._set_sheet_properties(
        None, None, None, None, paper, None, False, None, True,
    )


def test_set_sheet_size_retries_after_flaky_false(monkeypatch):
    sheet = _FlakySheet(code=9)
    sheet._fail_next = True  # 上一次呼叫成功過

    result = _run_set_paper(monkeypatch, sheet, "A3")

    assert sheet.code == 8
    assert sheet.calls == [8, 8]
    assert result["warnings"] == []
    assert any("A3" in change for change in result["changes"])


def test_set_sheet_size_already_target_needs_no_retry(monkeypatch):
    sheet = _FlakySheet(code=8)
    sheet._fail_next = True

    result = _run_set_paper(monkeypatch, sheet, "A3")

    assert sheet.calls == [8]
    assert result["warnings"] == []


def test_set_sheet_size_reports_failure_after_attempts(monkeypatch):
    class _Rejecting(_FlakySheet):
        def SetSize(self, code, width, height):
            self.calls.append(code)
            return False

    sheet = _Rejecting(code=9)
    result = _run_set_paper(monkeypatch, sheet, "A3")

    assert len(sheet.calls) == sheet_ops._SET_SIZE_ATTEMPTS
    assert result["changes"] == []
    assert "圖紙大小設定失敗" in result["warnings"][0]


# --------------------------------------------------------------------------
# 圖頁比例讀回
# --------------------------------------------------------------------------


class _ScaledSheet:
    """GetProperties2 第 3、4 碼是圖頁比例；GetViews 只有模型視圖（實機行為）。"""

    def __init__(self, sheet_ratio, view_ratios):
        self.GetProperties2 = (8.0, 13.0, *sheet_ratio, 0.0, 0.42, 0.297, 1.0)
        self.GetViews = [MagicMock(ScaleRatio=r) for r in view_ratios]


def test_sheet_scale_reads_get_properties2_not_first_view():
    sheet = _ScaledSheet((1.0, 5.0), [(1.0, 2.0)])
    assert sheet_ops._sheet_scale(sheet) == {"ratio": [1.0, 5.0], "decimal": 0.2}


def test_sheet_scale_falls_back_to_view_when_properties_missing():
    sheet = _ScaledSheet((1.0, 1.0), [(1.0, 2.0)])
    sheet.GetProperties2 = None
    assert sheet_ops._sheet_scale(sheet)["ratio"] == [1.0, 2.0]


def test_set_sheet_scale_not_misreported_when_view_has_own_scale(monkeypatch):
    sheet = _ScaledSheet((1.0, 2.0), [(1.0, 4.0)])

    def set_scale(num, den, *args):
        sheet.GetProperties2 = (8.0, 13.0, num, den, 0.0, 0.42, 0.297, 1.0)
        return True

    sheet.SetScale = set_scale
    doc = MagicMock()
    doc.GetType = 3
    doc.GetCurrentSheet.return_value = None
    monkeypatch.setattr(
        sheet_ops, "resolve_document",
        lambda *a, **k: {"doc": doc, "path": "C:/d.slddrw", "source": "open"},
    )
    monkeypatch.setattr(sheet_ops, "_resolve_sheet", lambda d, n: (sheet, "Sheet1"))
    monkeypatch.setattr(sheet_ops, "_read_paper_size", lambda s: {"code": 8})

    result = sheet_ops._set_sheet_properties(
        None, None, 1, 5, None, None, False, None, True,
    )

    assert result["warnings"] == []
    assert result["changes"] == ["比例設為 1:5"]


# --------------------------------------------------------------------------
# 視圖比例
# --------------------------------------------------------------------------


class _FakeView:
    """模擬實機 IView：只有 UseSheetScale=False 後設 ScaleDecimal 才會改變比例。"""

    def __init__(self, honour_scale=True):
        self.UseSheetScale = True
        self._ratio = (1.0, 1.0)
        self._honour = honour_scale

    @property
    def ScaleDecimal(self):
        return self._ratio[0] / self._ratio[1]

    @ScaleDecimal.setter
    def ScaleDecimal(self, value):
        if self._honour and self.UseSheetScale is False:
            self._ratio = (1.0, round(1.0 / value, 6))

    @property
    def ScaleRatio(self):
        return self._ratio

    @ScaleRatio.setter
    def ScaleRatio(self, value):
        pass  # 實機：賦值無效

    def SetDisplayMode3(self, *args):
        return True


def _run_standard_views(views, scale):
    created = iter(views)
    with patch("tools.drawing.SWConnection") as MockSW:
        doc = MagicMock()
        doc.CreateDrawViewFromModelView3.side_effect = lambda *a: next(created)
        MockSW.get_instance.return_value.get_app.return_value.ActiveDoc = doc
        return drawing._insert_standard_views(
            "C:/p.sldprt", ["front", "top"], scale, "A3",
        )


def test_insert_standard_views_applies_scale_via_scale_decimal():
    views = [_FakeView(), _FakeView()]

    result = _run_standard_views(views, 2.0)

    assert [v.ScaleRatio for v in views] == [(1.0, 2.0), (1.0, 2.0)]
    assert all(v.UseSheetScale is False for v in views)
    assert [v["scale"] for v in result["views"]] == ["1:2", "1:2"]
    assert result["warnings"] == []


def test_insert_standard_views_warns_when_scale_not_applied():
    views = [_FakeView(honour_scale=False), _FakeView()]

    result = _run_standard_views(views, 5.0)

    assert len(result["warnings"]) == 1
    assert "front" in result["warnings"][0]


def test_insert_standard_views_without_scale_leaves_sheet_scale():
    views = [_FakeView(), _FakeView()]

    result = _run_standard_views(views, None)

    assert all(v.UseSheetScale is True for v in views)
    assert result["warnings"] == []
    assert "scale" not in result["views"][0]


def test_insert_standard_views_rejects_non_positive_scale():
    with pytest.raises(SWError):
        drawing._insert_standard_views("C:/p.sldprt", ["front"], 0, "A3")


def test_apply_view_scale_sets_sheet_scale_off_then_decimal():
    view = _FakeView()
    assert drawing._apply_view_scale(view, 4) == (1.0, 4.0)
    assert view.UseSheetScale is False
