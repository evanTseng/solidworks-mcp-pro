"""測試文件解析 helper（T0-2 / T0-3），不需要真正的 SolidWorks。"""

import os
from unittest.mock import MagicMock, patch

import pytest

try:
    import sw_docs
    from sw_constants import (
        OPEN_ERRORS,
        SW_DOC_ASSEMBLY,
        SW_DOC_DRAWING,
        SW_DOC_PART,
        describe,
        document_type_of,
    )
    from errors import SWFileError

    HAS_PYWIN32 = True
except ImportError:
    HAS_PYWIN32 = False

pytestmark = pytest.mark.skipif(
    not HAS_PYWIN32, reason="需要 pywin32（僅在 SW 主機上可用）"
)


@pytest.fixture
def app():
    """Mock 的 SldWorks Application。"""
    return MagicMock()


@pytest.fixture
def patch_connection(app):
    conn = MagicMock()
    conn.get_app.return_value = app
    with patch.object(sw_docs.SWConnection, "get_instance", return_value=conn):
        yield conn


# --- sw_constants ---


@pytest.mark.parametrize(
    "path,expected",
    [
        ("C:/x/a.sldprt", SW_DOC_PART),
        ("C:/x/a.SLDASM", SW_DOC_ASSEMBLY),
        ("C:/x/a.slddrw", SW_DOC_DRAWING),
        ("C:/x/a.step", None),
        ("noext", None),
    ],
)
def test_document_type_of(path, expected):
    assert document_type_of(path) == expected


def test_describe_known_and_unknown():
    assert describe(0, OPEN_ERRORS) == "無錯誤"
    assert describe(999, OPEN_ERRORS) == "未知代碼 999"


# --- resolve_document ---


def test_returns_active_doc_when_no_path(app, patch_connection):
    active = MagicMock()
    active.GetPathName = "C:/x/active.sldprt"
    app.ActiveDoc = active

    result = sw_docs.resolve_document(None)

    assert result["doc"] is active
    assert result["source"] == "active"
    app.OpenDoc6.assert_not_called()


def test_raises_when_no_active_doc(app, patch_connection):
    app.ActiveDoc = None
    with pytest.raises(SWFileError, match="沒有開啟的文件"):
        sw_docs.resolve_document(None)


def test_uses_already_open_document(app, patch_connection, tmp_path):
    f = tmp_path / "part.sldprt"
    f.write_text("x")
    doc = MagicMock()
    doc.GetPathName = str(f)
    doc.GetTitle = "part.sldprt"
    app.ActiveDoc = None
    app.GetOpenDocumentByName.side_effect = lambda name: doc if name == str(f) else None
    app.ActivateDoc3.return_value = doc

    result = sw_docs.resolve_document(str(f))

    assert result["doc"] is doc
    assert result["source"] == "open"
    app.ActivateDoc3.assert_called_once()
    assert app.ActivateDoc3.call_args.args[:3] == ("part.sldprt", False, 0)
    app.OpenDoc6.assert_not_called()


def test_explicit_path_can_skip_activation(app, patch_connection, tmp_path):
    f = tmp_path / "part.sldprt"
    f.write_text("x")
    doc = MagicMock()
    doc.GetPathName = str(f)
    app.GetOpenDocumentByName.return_value = doc

    result = sw_docs.resolve_document(str(f), activate=False)

    assert result["doc"] is doc
    app.ActivateDoc3.assert_not_called()


def test_falls_back_to_basename_lookup(app, patch_connection, tmp_path):
    """完整路徑查不到時，應再用檔名查一次。"""
    f = tmp_path / "part.sldprt"
    f.write_text("x")
    doc = MagicMock()
    doc.GetPathName = str(f)
    app.GetOpenDocumentByName.side_effect = (
        lambda name: doc if name == "part.sldprt" else None
    )

    result = sw_docs.resolve_document(str(f))

    assert result["doc"] is doc
    assert app.GetOpenDocumentByName.call_count == 2


def test_opens_document_when_not_open(app, patch_connection, tmp_path):
    f = tmp_path / "new.sldprt"
    f.write_text("x")
    doc = MagicMock()
    doc.GetPathName = str(f)
    app.GetOpenDocumentByName.return_value = None
    app.OpenDoc6.return_value = doc

    result = sw_docs.resolve_document(str(f))

    assert result["doc"] is doc
    assert result["source"] == "open"
    args = app.OpenDoc6.call_args[0]
    assert args[0] == str(f)
    assert args[1] == SW_DOC_PART
    assert args[2] == 1  # swOpenDocOptions_Silent
    assert args[3] == ""


def test_allow_open_false_raises_when_closed(app, patch_connection, tmp_path):
    f = tmp_path / "closed.sldprt"
    f.write_text("x")
    app.GetOpenDocumentByName.return_value = None

    with pytest.raises(SWFileError, match="文件未開啟"):
        sw_docs.resolve_document(str(f), allow_open=False)
    app.OpenDoc6.assert_not_called()


def test_missing_file_raises(app, patch_connection, tmp_path):
    app.GetOpenDocumentByName.return_value = None
    with pytest.raises(SWFileError, match="檔案不存在"):
        sw_docs.resolve_document(str(tmp_path / "nope.sldprt"))


def test_unsupported_extension_raises(app, patch_connection, tmp_path):
    f = tmp_path / "a.step"
    f.write_text("x")
    app.GetOpenDocumentByName.return_value = None
    with pytest.raises(SWFileError, match="不支援的檔案格式"):
        sw_docs.resolve_document(str(f))


def test_open_failure_reports_error_code(app, patch_connection, tmp_path):
    f = tmp_path / "locked.sldprt"
    f.write_text("x")
    app.GetOpenDocumentByName.return_value = None

    def fake_open(path, doc_type, options, config, errors, warnings):
        errors.value = 4
        return None

    app.OpenDoc6.side_effect = fake_open

    with pytest.raises(SWFileError) as exc:
        sw_docs.resolve_document(str(f))

    message = str(exc.value)
    assert "錯誤碼 4" in message
    assert "鎖定" in message


def test_get_open_document_by_name_exception_is_tolerated(app, patch_connection, tmp_path):
    """late-binding 不支援時應吞掉例外，繼續走開檔流程。"""
    f = tmp_path / "p.sldprt"
    f.write_text("x")
    doc = MagicMock()
    doc.GetPathName = str(f)
    app.GetOpenDocumentByName.side_effect = Exception("not supported")
    app.OpenDoc6.return_value = doc

    result = sw_docs.resolve_document(str(f))

    assert result["doc"] is doc


def test_find_open_document_returns_none_when_absent(app):
    app.GetOpenDocumentByName.return_value = None
    assert sw_docs.find_open_document(app, r"C:\x\a.sldprt") is None
