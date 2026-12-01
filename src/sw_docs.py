"""文件解析共用 helper。

所有需要「依路徑取得文件 COM 物件」的 tool 都應該走這裡，避免各模組各自
處理 ActiveDoc／重新開檔的邏輯而拿到錯的文件。

策略：
1. `SldWorks::GetOpenDocumentByName` 找到就回傳（可接受完整路徑或檔名）。
2. 找不到且 allow_open=True 時，用 `OpenDoc6` 開啟（silent）。
3. 兩者都失敗則拋 SWFileError，訊息帶上 SolidWorks 回報的錯誤碼說明。
"""

from __future__ import annotations

import logging
import os

import pythoncom
import win32com.client

from errors import SWError, SWFileError
from sw_connection import SWConnection
from sw_constants import (
    OPEN_ERRORS,
    OPEN_WARNINGS,
    SW_OPEN_SILENT,
    describe,
    document_type_of,
)

logger = logging.getLogger(__name__)


def _byref_int(value: int = 0):
    return win32com.client.VARIANT(pythoncom.VT_BYREF | pythoncom.VT_I4, value)


def find_open_document(app, file_path: str):
    """只查已開啟文件，不開檔。找不到回傳 None。"""
    candidates = [file_path, os.path.basename(file_path)]
    for name in candidates:
        if not name:
            continue
        try:
            doc = app.GetOpenDocumentByName(name)
        except Exception as exc:  # late-binding 下可能不支援，退回原邏輯
            logger.debug("GetOpenDocumentByName(%s) 失敗: %s", name, exc)
            doc = None
        if doc is not None:
            return doc
    return None


def open_document_by_path(app, file_path: str):
    """用 OpenDoc6 開啟文件，回傳 (doc, errors, warnings)。"""
    doc_type = document_type_of(file_path)
    if doc_type is None:
        raise SWFileError(
            f"不支援的檔案格式: {os.path.splitext(file_path)[1]}（需為 .sldprt/.sldasm/.slddrw）"
        )
    if not os.path.exists(file_path):
        raise SWFileError(f"檔案不存在: {file_path}")

    errors = _byref_int()
    warnings = _byref_int()
    try:
        doc = app.OpenDoc6(file_path, doc_type, SW_OPEN_SILENT, "", errors, warnings)
    except Exception as exc:
        raise SWError(f"OpenDoc6 呼叫失敗: {file_path}: {exc}") from exc

    return doc, int(errors.value or 0), int(warnings.value or 0)


def _doc_value(doc, name: str):
    value = getattr(doc, name, None)
    return value() if callable(value) else value


def activate_document(app, doc):
    """把指定文件設為作用中文件；部分寫入 API 只操作 ActiveDoc。"""
    active = getattr(app, "ActiveDoc", None)
    target_path = str(_doc_value(doc, "GetPathName") or "")
    active_path = str(_doc_value(active, "GetPathName") or "") if active is not None else ""
    if target_path and active_path and os.path.normcase(target_path) == os.path.normcase(active_path):
        return doc

    title = str(_doc_value(doc, "GetTitle") or os.path.basename(target_path))
    if not title:
        raise SWError("無法取得文件標題，不能設為作用中文件")
    errors = _byref_int()
    try:
        activated = app.ActivateDoc3(title, False, 0, errors)
    except Exception as exc:
        raise SWError(f"ActivateDoc3 呼叫失敗: {title}: {exc}") from exc
    if activated is None or int(errors.value or 0) != 0:
        raise SWError(
            f"無法啟用文件 {title!r}（ActivateDoc3 錯誤碼 {int(errors.value or 0)}）"
        )
    return doc


def resolve_document(
    file_path: str | None = None,
    *,
    allow_open: bool = True,
    fallback_to_active: bool = False,
    activate: bool = True,
):
    """取得文件 COM 物件。

    參數：
        file_path: 文件完整路徑或檔名；None 表示取目前作用中的文件。
        allow_open: 找不到已開啟文件時是否自動開檔。
        fallback_to_active: 只給 file_path 這條路徑取不到、但 allow_open 也失敗時，
            是否退回 ActiveDoc（僅供舊行為相容，新程式不建議使用）。
        activate: 指定 file_path 時是否用 ActivateDoc3 設為作用中文件。寫入類
            API 多半只操作 ActiveDoc，因此預設為 True。

    回傳 dict：doc、path、source（"open"/"active"）、errors、warnings。
    失敗時拋 SWFileError / SWError。
    """
    sw = SWConnection.get_instance()
    app = sw.get_app()

    if not file_path:
        doc = app.ActiveDoc
        if doc is None:
            raise SWFileError("目前沒有開啟的文件")
        return _result(doc, "active")

    normalized = os.path.abspath(file_path)
    doc = find_open_document(app, normalized)
    if doc is not None:
        if activate:
            doc = activate_document(app, doc)
        return _result(doc, "open")

    if not allow_open:
        raise SWFileError(f"文件未開啟: {file_path}（allow_open=False）")

    doc, errors, warnings = open_document_by_path(app, normalized)
    if doc is None:
        detail = describe(errors, OPEN_ERRORS)
        raise SWFileError(f"開啟文件失敗: {file_path}（錯誤碼 {errors}: {detail}）")

    if warnings:
        logger.warning(
            "開啟 %s 有警告（%s: %s）", file_path, warnings, describe(warnings, OPEN_WARNINGS)
        )

    if activate:
        doc = activate_document(app, doc)
    result = _result(doc, "open")
    result["errors"] = errors
    result["warnings"] = warnings
    return result


def _result(doc, source: str) -> dict:
    path = None
    try:
        path = doc.GetPathName
    except Exception:
        logger.debug("取得文件路徑失敗", exc_info=True)
    return {
        "doc": doc,
        "path": path,
        "source": source,
        "errors": 0,
        "warnings": 0,
    }
