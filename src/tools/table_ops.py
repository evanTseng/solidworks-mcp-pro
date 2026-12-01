"""Tier 2.8 / 2.9：表格匯出與 BOM 表排序。

實測簽章（SW 2024 SP05，`pythoncom.LoadTypeLib` 探測）：
- `IBomTableAnnotation::SaveAsExcel(BSTR path, BOOL overwrite, BOOL includeHidden)`
- `ITableAnnotation::SaveAsPDF(BSTR path)`
- `ITableAnnotation::SaveAsText(BSTR path, BSTR separator)`
- `ITableAnnotation::SaveAsTemplate(BSTR path)`
- `IBomTableAnnotation::Sort(VARIANT / BomTableSortData)`
- `IBomTableAnnotation::GetBomTableSortData` —— 屬性，取出 `IBomTableSortData`
- `IBomTableSortData::ColumnIndex(I4)` / `Ascending(I4, BOOL)` / `SortMethod`

注意 `GetBomTableSortData` 在 late-binding 下是**屬性**，要用 `safe_get`。
"""

from __future__ import annotations

import json
import logging
import os
from typing import Any

from mcp.server.fastmcp import FastMCP

from errors import SWError, ToolError
from sw_binding import bind, gen_module
from sw_connection import SWConnection
from sw_constants import SW_DOC_DRAWING
from sw_docs import resolve_document
from tools.query_common import safe_call, safe_get, to_list

logger = logging.getLogger(__name__)


# 匯出格式 → (方法名, 副檔名)
EXPORT_FORMATS = {
    "excel": ("SaveAsExcel", ".xlsx"),
    "xlsx": ("SaveAsExcel", ".xlsx"),
    "pdf": ("SaveAsPDF", ".pdf"),
    "text": ("SaveAsText", ".txt"),
    "txt": ("SaveAsText", ".txt"),
    "csv": ("SaveAsText", ".csv"),
    "template": ("SaveAsTemplate", ".sldtbt"),
}

# swBomTableSortMethod_e 近似值
SORT_METHODS = {"literal": 0, "numeric": 1}

# 已插入／已定位的表格；key 為文件路徑（大小寫不敏感），因為 SW 2024
# 無法從文件反查表格物件，且每次 resolve_document 都會拿到新的包裝物件。
_REGISTRY: dict[str, list[tuple[str, Any]]] = {}


def _key(path: str) -> str:
    return os.path.normcase(os.path.abspath(path))


def _registry_key(doc: Any) -> str:
    """取文件在 _REGISTRY 中的鍵（以路徑為準，取不到或非字串就退回空字串）。"""
    path = safe_get(doc, "GetPathName", default="") or ""
    return _key(path) if isinstance(path, str) and path else ""


def _drawing_doc(file_path: str | None) -> tuple[Any, dict]:
    resolved = resolve_document(file_path)
    doc = resolved["doc"]
    if safe_get(doc, "GetType", default=None) != SW_DOC_DRAWING:
        raise SWError("此工具僅適用於工程圖（.slddrw）")
    return doc, resolved


def _views(doc: Any) -> list[Any]:
    found: list[Any] = []
    for sheet_name in to_list(safe_get(doc, "GetSheetNames", default=None)):
        sheet = safe_call(doc, "Sheet", sheet_name, default=None)
        if sheet is None:
            continue
        for view in to_list(safe_get(sheet, "GetViews", default=None)):
            if safe_get(view, "Type", default=None) == 1:
                continue
            found.append(view)
    return found


def _tables(doc: Any) -> list[tuple[str, Any]]:
    """收集工程圖中的表格註記，回傳 [(view_name, table), ...]。

    實測（SW 2024 SP05）結果：一般表格／BOM 表**不會**出現在
    `IView::GetTableAnnotations`、`IView::GetFirstTableAnnotation`、
    `IModelDoc2::GetFirstAnnotation` 或 `ISheet::GetBomTable` 之中
    （`GetBomTable` 只回傳無法使用的 CDispatch 殼）。因此改走
    `_REGISTRY`：由本模組插入表格時記錄物件，供後續匯出／排序使用。
    """
    collected: list[tuple[str, Any]] = []
    for view in _views(doc):
        view_name = safe_get(view, "Name", default="?")
        for table in to_list(safe_get(view, "GetTableAnnotations", default=None)):
            collected.append((view_name, table))
        first = safe_call(view, "GetFirstTableAnnotation", default=None)
        walked = 0
        while first is not None and walked < 50:
            collected.append((view_name, first))
            first = safe_call(first, "GetNext", default=None)
            walked += 1
    collected.extend(_REGISTRY.get(_registry_key(doc), []))
    # 去除重複（同一物件可能被多條路徑取到）
    unique: list[tuple[str, Any]] = []
    seen = set()
    for view_name, table in collected:
        key = getattr(table, "_oleobj_", None)
        key = repr(key) if key is not None else id(table)
        if key in seen:
            continue
        seen.add(key)
        unique.append((view_name, table))
    return unique


def _table_title(table: Any) -> str:
    for attr in ("Title", "Name", "GetTitle"):
        value = safe_get(table, attr, default=None)
        if isinstance(value, str) and value:
            return value
    return ""


def _is_bom(table: Any) -> bool:
    """判斷表格是否為 BOM 表（具有 SaveAsExcel / GetBomTableSortData）。"""
    return safe_get(table, "GetBomTableSortData", default="__missing__") != "__missing__"


def _as(table: Any, interface_name: str) -> Any:
    """把表格轉成指定 early-bound 介面；非 COM 物件（測試替身）原樣回傳。

    `IView::InsertBomTable4` 回傳 `IBomTableAnnotation`，它沒有 RowCount／
    SaveAsText；這些在 `ITableAnnotation`，要再 QueryInterface 一次。
    """
    try:
        return bind(table, getattr(gen_module(), interface_name))
    except Exception:  # noqa: BLE001
        return table


def _member(obj: Any, name: str, *args: Any) -> Any:
    """呼叫 early-bound 方法或讀 late-bound 屬性（兩種綁定下型態不同）。"""
    value = getattr(obj, name)
    return value(*args) if callable(value) else value


def _column_values(grid: Any, column: int, limit: int = 50) -> list[str] | None:
    """讀出某一欄的顯示文字，供排序前後比對。"""
    try:
        rows = int(_member(grid, "RowCount") or 0)
        return [str(_member(grid, "Text", row, int(column))) for row in range(min(rows, limit))]
    except Exception:  # noqa: BLE001
        return None


def _register(doc: Any, view_name: str, table: Any) -> None:
    if table is None:
        return
    bucket = _REGISTRY.setdefault(_registry_key(doc), [])
    bucket.append((view_name, table))


def _export_table(
    file_path: str | None,
    output_path: str,
    export_format: str,
    table_index: int,
    overwrite: bool,
    separator: str,
) -> dict:
    doc, resolved = _drawing_doc(file_path)
    key = export_format.lower()
    spec = EXPORT_FORMATS.get(key)
    if spec is None:
        raise SWError(
            f"不支援的格式 {export_format!r}；可用：{', '.join(sorted(EXPORT_FORMATS))}"
        )
    method, default_ext = spec

    tables = _tables(doc)
    if not tables:
        raise SWError("工程圖中找不到任何表格（BOM、孔表或一般表格）")
    if table_index < 0 or table_index >= len(tables):
        raise SWError(
            f"table_index 超出範圍：共 {len(tables)} 個表格，"
            f"索引須為 0..{len(tables) - 1}"
        )

    view_name, table = tables[table_index]
    target = output_path
    if not os.path.splitext(target)[1]:
        target += default_ext
    if os.path.exists(target) and not overwrite:
        raise SWError(f"目標檔已存在且未允許覆寫：{target}")

    warnings: list[str] = []
    is_bom = _is_bom(table)
    if method == "SaveAsExcel" and not is_bom:
        warnings.append("目標表格不是 BOM 表，SaveAsExcel 可能失敗")

    created = False
    try:
        if method == "SaveAsExcel":
            # IBomTableAnnotation::SaveAsExcel(FileName, IncludeHidden, IncludeFileImages)
            created = bool(_as(table, "IBomTableAnnotation").SaveAsExcel(target, False, False))
        elif method == "SaveAsPDF":
            created = bool(_as(table, "ITableAnnotation").SaveAsPDF(target))
        elif method == "SaveAsText":
            created = bool(_as(table, "ITableAnnotation").SaveAsText(target, separator or "\t"))
        else:  # SaveAsTemplate
            created = bool(_as(table, "ITableAnnotation").SaveAsTemplate(target))
    except Exception as exc:  # noqa: BLE001
        warnings.append(f"{method} 失敗：{getattr(exc, 'args', ['?'])[0]}")

    exists = os.path.exists(target)
    return {
        "file_path": resolved["path"],
        "view": view_name,
        "table_index": table_index,
        "table_title": _table_title(table),
        "is_bom": is_bom,
        "format": key,
        "method": method,
        "output_path": target,
        "file_created": exists or created,
        "file_size": os.path.getsize(target) if exists else 0,
        "warnings": warnings,
        "source": resolved["source"],
    }


def _sort_bom_table(
    file_path: str | None,
    table_index: int,
    column_index: int,
    ascending: bool,
    sort_method: str,
) -> dict:
    doc, resolved = _drawing_doc(file_path)
    tables = _tables(doc)
    boms = [(i, vn, t) for i, (vn, t) in enumerate(tables) if _is_bom(t)]
    if not boms:
        raise SWError("工程圖中找不到 BOM 表")

    position, view_name, table = boms[0]
    if table_index and 0 <= table_index < len(tables):
        view_name, table = tables[table_index]
        position = table_index
        if not _is_bom(table):
            raise SWError(f"table_index {table_index} 不是 BOM 表")

    method_name = sort_method.lower()
    if method_name not in SORT_METHODS:
        raise SWError(
            f"不支援的 sort_method {sort_method!r}；可用：{', '.join(SORT_METHODS)}"
        )

    warnings: list[str] = []
    bom = _as(table, "IBomTableAnnotation")
    grid = _as(table, "ITableAnnotation")
    rows_before = int(safe_get(grid, "RowCount", default=0) or 0)
    values_before = _column_values(grid, column_index)

    applied = False
    try:
        # early-bound 下 GetBomTableSortData 是方法；late-bound 下是屬性
        raw = _member(bom, "GetBomTableSortData")
        if raw is None:
            raise SWError("GetBomTableSortData 取不到 IBomTableSortData")
        sort_data = _as(raw, "IBomTableSortData")
        # SortOrderIndex 0 = 主要排序鍵
        sort_data.SetColumnIndex(0, int(column_index))
        sort_data.SetAscending(0, bool(ascending))
        sort_data.SortMethod = SORT_METHODS[method_name]
        applied = bool(bom.Sort(sort_data))
    except Exception as exc:  # noqa: BLE001
        warnings.append(f"Sort 失敗：{getattr(exc, 'args', ['?'])[0]}")

    rows_after = int(safe_get(grid, "RowCount", default=0) or 0)
    values_after = _column_values(grid, column_index)
    if not applied and not warnings:
        warnings.append("Sort 未回傳成功")

    return {
        "file_path": resolved["path"],
        "view": view_name,
        "table_index": position,
        "table_title": _table_title(grid),
        "column_index": column_index,
        "ascending": ascending,
        "sort_method": method_name,
        "rows_before": rows_before,
        "rows_after": rows_after,
        "column_values_before": values_before,
        "column_values_after": values_after,
        "applied": applied,
        "warnings": warnings,
        "source": resolved["source"],
    }


def _list_tables(file_path: str | None) -> dict:
    doc, resolved = _drawing_doc(file_path)
    tables = _tables(doc)
    items = []
    for index, (view_name, table) in enumerate(tables):
        grid = _as(table, "ITableAnnotation")
        items.append(
            {
                "index": index,
                "view": view_name,
                "title": _table_title(grid),
                "is_bom": _is_bom(table),
                "rows": safe_get(grid, "RowCount", default=None),
                "columns": safe_get(grid, "ColumnCount", default=None),
            }
        )
    return {
        "file_path": resolved["path"],
        "table_count": len(items),
        "tables": items,
        "source": resolved["source"],
    }


def _insert_general_table(
    file_path: str | None,
    x: float,
    y: float,
    rows: int,
    columns: int,
    template: str,
    title: str,
) -> dict:
    """插入一般表格並登記，以便後續 export_table 使用。"""
    doc, resolved = _drawing_doc(file_path)
    ext = safe_get(doc, "Extension", default=None)
    if ext is None:
        raise SWError("取不到 ModelDocExtension")

    warnings: list[str] = []
    table = None
    try:
        # InsertGeneralTableAnnotation(BOOL, R8, R8, I4, BSTR, I4, I4) 共 7 參數
        table = ext.InsertGeneralTableAnnotation(
            False, float(x), float(y), 0, template or "", int(rows), int(columns)
        )
    except Exception as exc:  # noqa: BLE001
        warnings.append(
            f"InsertGeneralTableAnnotation 失敗：{getattr(exc, 'args', ['?'])[0]}"
        )

    if table is None:
        raise SWError(
            "InsertGeneralTableAnnotation 未回傳表格物件"
            + (f"：{warnings[0]}" if warnings else "")
        )

    # GetCurrentSheet 在 SW 2024 late binding 下回傳 None，改由 GetSheetNames 取
    names = to_list(safe_get(doc, "GetSheetNames", default=None))
    view_name = str(names[0]) if names else ""
    _register(doc, view_name, table)
    if title:
        safe_call(table, "SetTitle", title, default=None)

    return {
        "file_path": resolved["path"],
        "title": safe_get(table, "Title", default=None),
        "rows": safe_get(table, "RowCount", default=None),
        "columns": safe_get(table, "ColumnCount", default=None),
        "registered": True,
        "warnings": warnings,
        "source": resolved["source"],
    }


def register_tools(mcp: FastMCP, sw: SWConnection) -> None:
    async def _dispatch(func, *args, timeout: float | None = None, **kwargs):
        try:
            return await sw.execute(func, *args, timeout=timeout, **kwargs)
        except SWError as exc:
            raise ToolError(str(exc)) from exc

    @mcp.tool()
    async def list_tables(file_path: str | None = None) -> str:
        """列出工程圖中所有表格（BOM、孔表、一般表格）與其列欄數。

        Args:
            file_path: 工程圖路徑；省略則用作用中文件。

        Returns:
            JSON 字串，含表格清單、是否為 BOM 表、列數與欄數。
        """
        result = await _dispatch(_list_tables, file_path, timeout=120)
        return json.dumps(result, ensure_ascii=False)

    @mcp.tool()
    async def insert_general_table(
        file_path: str | None = None,
        x: float = 0.2,
        y: float = 0.2,
        rows: int = 3,
        columns: int = 3,
        template: str = "",
        title: str = "",
    ) -> str:
        """在工程圖上插入一般表格，並登記供 export_table 匯出。

        座標單位為公尺（圖頁原點為左下角）。SW 2024 無法從已存在的工程圖
        反查表格物件，因此只有由本工具插入的表格才能被 export_table 匯出。

        Args:
            file_path: 工程圖路徑；省略則用作用中文件。
            x: 表格左上角 X 座標（公尺）。
            y: 表格左上角 Y 座標（公尺）。
            rows: 列數。
            columns: 欄數。
            template: 表格範本路徑，留空使用預設。
            title: 表格標題，留空則不設定。

        Returns:
            JSON 字串，含表格標題、列數與欄數。
        """
        result = await _dispatch(
            _insert_general_table,
            file_path,
            x,
            y,
            rows,
            columns,
            template,
            title,
            timeout=120,
        )
        return json.dumps(result, ensure_ascii=False)

    @mcp.tool()
    async def export_table(
        file_path: str | None = None,
        output_path: str = "",
        export_format: str = "excel",
        table_index: int = 0,
        overwrite: bool = True,
        separator: str = "\t",
    ) -> str:
        """將工程圖表格匯出為 Excel / PDF / 文字 / 範本。

        Args:
            file_path: 工程圖路徑；省略則用作用中文件。
            output_path: 輸出檔路徑（無副檔名會自動補）。
            export_format: excel / pdf / text / csv / template。
            table_index: 表格索引（先用 list_tables 查）。
            overwrite: 目標檔存在時是否覆寫。
            separator: text / csv 格式的分隔字元。

        Returns:
            JSON 字串，含輸出路徑、檔案大小與警告。
        """
        if not output_path:
            raise ToolError("export_table 需要 output_path")
        result = await _dispatch(
            _export_table,
            file_path,
            output_path,
            export_format,
            table_index,
            overwrite,
            separator,
            timeout=120,
        )
        return json.dumps(result, ensure_ascii=False)

    @mcp.tool()
    async def sort_bom_table(
        file_path: str | None = None,
        table_index: int = 0,
        column_index: int = 0,
        ascending: bool = True,
        sort_method: str = "numeric",
    ) -> str:
        """依指定欄位排序 BOM 表。

        Args:
            file_path: 工程圖路徑；省略則用作用中文件。
            table_index: BOM 表索引（先用 list_tables 查）。
            column_index: 排序列索引（0 開始）。
            ascending: True 遞增、False 遞減。
            sort_method: numeric 或 literal。

        Returns:
            JSON 字串，含排序前後列數、是否套用成功與警告。
        """
        result = await _dispatch(
            _sort_bom_table,
            file_path,
            table_index,
            column_index,
            ascending,
            sort_method,
            timeout=120,
        )
        return json.dumps(result, ensure_ascii=False)
