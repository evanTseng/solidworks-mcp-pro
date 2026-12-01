"""測試 export 的截圖模式判斷邏輯（不需要 SolidWorks）。"""

from pathlib import Path
from unittest.mock import MagicMock

import pytest

try:
    from tools import export as export_module
    from tools.export import (
        should_use_base64,
        STANDARD_VIEWS,
        DEFAULT_VIEWS,
        validate_views,
    )
    HAS_DEPS = True
except ImportError:
    HAS_DEPS = False

pytestmark = pytest.mark.skipif(
    not HAS_DEPS, reason="需要 pywin32（僅在 SW 主機上可用）"
)

MAX_SIZE = 1 * 1024 * 1024  # 1MB


def test_auto_mode_small_file_uses_base64():
    """auto 模式下，小檔案應用 base64。"""
    assert should_use_base64("auto", 500 * 1024, MAX_SIZE) is True


def test_auto_mode_large_file_uses_smb():
    """auto 模式下，大檔案應用 SMB。"""
    assert should_use_base64("auto", 2 * 1024 * 1024, MAX_SIZE) is False


def test_auto_mode_exact_boundary():
    """auto 模式下，剛好等於上限應用 base64。"""
    assert should_use_base64("auto", MAX_SIZE, MAX_SIZE) is True


def test_forced_base64_overrides_auto():
    """強制 base64 模式應忽略檔案大小。"""
    assert should_use_base64("base64", 2 * 1024 * 1024, MAX_SIZE) is True


def test_forced_smb_overrides_auto():
    """強制 smb 模式應忽略檔案大小。"""
    assert should_use_base64("smb", 100, MAX_SIZE) is False


class TestStandardViews:

    def test_all_nine_views_present(self):
        expected = {"front", "back", "top", "bottom", "left", "right",
                    "isometric", "dimetric", "trimetric"}
        assert set(STANDARD_VIEWS.keys()) == expected

    def test_enum_values_are_unique(self):
        values = list(STANDARD_VIEWS.values())
        assert len(values) == len(set(values))

    def test_enum_values_range(self):
        for name, val in STANDARD_VIEWS.items():
            assert 1 <= val <= 9, f"{name} has invalid enum value {val}"


class TestDefaultViews:

    def test_default_views_are_valid(self):
        for v in DEFAULT_VIEWS:
            assert v in STANDARD_VIEWS

    def test_default_views_count(self):
        assert len(DEFAULT_VIEWS) == 4


class TestValidateViews:

    def test_all_valid(self):
        valid, invalid = validate_views(["front", "top", "isometric"])
        assert valid == ["front", "top", "isometric"]
        assert invalid == []

    def test_mixed_valid_invalid(self):
        valid, invalid = validate_views(["front", "diagonal", "top"])
        assert valid == ["front", "top"]
        assert invalid == ["diagonal"]

    def test_all_invalid(self):
        valid, invalid = validate_views(["xxx", "yyy"])
        assert valid == []
        assert invalid == ["xxx", "yyy"]

    def test_empty_list(self):
        valid, invalid = validate_views([])
        assert valid == []
        assert invalid == []

    def test_case_insensitive(self):
        valid, invalid = validate_views(["Front", "TOP", "Isometric"])
        assert valid == ["front", "top", "isometric"]
        assert invalid == []

    def test_deduplication(self):
        valid, invalid = validate_views(["front", "front", "top"])
        assert valid == ["front", "top"]
        assert invalid == []

    def test_whitespace_trimmed(self):
        valid, invalid = validate_views(["  front  ", "top"])
        assert valid == ["front", "top"]
        assert invalid == []


def test_save_as_pdf_uses_early_bound_signature(monkeypatch, tmp_path):
    doc = MagicMock()
    doc.GetType = 3
    raw_extension = MagicMock()
    doc.Extension = raw_extension
    extension = MagicMock()
    raw_app = MagicMock()
    app = MagicMock()
    pdf_data = MagicMock()
    app.GetExportFileData.return_value = pdf_data
    conn = MagicMock()
    conn.get_active_doc.return_value = doc
    conn.get_app.return_value = raw_app
    target = tmp_path / "drawing.pdf"

    def save_as(path, *_args):
        Path(path).write_bytes(b"pdf")
        return (True, 0, 0)

    extension.SaveAs3.side_effect = save_as
    monkeypatch.setattr(
        export_module.SWConnection, "get_instance", staticmethod(lambda: conn)
    )
    monkeypatch.setattr(export_module, "gen_module", lambda: MagicMock())
    monkeypatch.setattr(
        export_module,
        "bind",
        lambda obj, interface: extension if obj is raw_extension else app,
    )

    result = export_module._save_as_pdf(str(target))

    assert result["status"] == "saved"
    assert result["size_bytes"] == 3
    assert result["api"] == "SaveAs3"
    args = extension.SaveAs3.call_args.args
    assert args[:4] == (str(target), 0, 1, pdf_data)
    assert len(args) == 7


def test_save_as_pdf_rejects_non_drawing(monkeypatch, tmp_path):
    doc = MagicMock()
    doc.GetType = 1
    conn = MagicMock()
    conn.get_active_doc.return_value = doc
    monkeypatch.setattr(
        export_module.SWConnection, "get_instance", staticmethod(lambda: conn)
    )
    with pytest.raises(export_module.SWError, match="僅適用於工程圖"):
        export_module._save_as_pdf(str(tmp_path / "bad.pdf"))


def test_ensure_shaded_sets_shaded_with_edges_view_mode(monkeypatch):
    """swViewDisplayMode_e: 2 是移除隱藏線，5 才是著色+邊線（SW 2024 swconst.tlb）。"""
    bound = MagicMock()
    model_view = MagicMock()
    monkeypatch.setattr(export_module, "gen_module", lambda: MagicMock())
    monkeypatch.setattr(
        export_module,
        "bind",
        lambda obj, interface: model_view if obj is bound.ActiveView else bound,
    )

    assert export_module._ensure_shaded(MagicMock()) is bound
    assert model_view.DisplayMode == export_module.SW_VIEW_DISPLAY_SHADED_WITH_EDGES == 5

    model_view.DisplayMode = 0
    export_module._ensure_shaded(MagicMock(), arr=[1.0] * 16)
    assert model_view.DisplayMode == 5
