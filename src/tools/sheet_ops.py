"""Tier 2.1：圖頁屬性（比例／大小／標題欄／修訂表）。

這個模組只做「圖頁層級」的設定，不動視圖與標註。所有 COM 操作都在
`sw.execute()` 派送的函式內執行。

late-binding 注意事項（實測 SW 2024 SP05）：
- `ISheet::SetScale`、`SetSize`、`InsertTitleBlock`、`InsertRevisionTable2`、
  `SetProperties2` 都是真正的方法，參數全為 by-value，不需 VARIANT。
- `IDrawingDoc::ActivateSheet` 必須先切到目標圖頁，否則 `ISheet` 的設定
  會套用到目前作用中的圖頁。
"""

from __future__ import annotations

import json
import logging
from typing import Any

from mcp.server.fastmcp import FastMCP

try:
    import pythoncom
    import win32com.client
except ImportError:  # pragma: no cover - 非 SW 主機
    pythoncom = None
    win32com = None

from errors import SWError, ToolError
from sw_binding import bind, bind_varray, gen_module
from sw_connection import SWConnection
from sw_constants import SW_DOC_DRAWING
from sw_docs import resolve_document
from tools.query_common import rnd, safe_call, safe_get, safe_get_or_call, to_list

logger = logging.getLogger(__name__)


# swDwgPaperSizes_e：實測 SW 2024 SP05 的圖紙大小代碼與實際尺寸（mm）。
# 2026-12-14 以 NewDocument 與 ISheet::SetSize 逐一建立後用 GetSize 讀回確認
# 6～11；其餘沿用列舉順序。
PAPER_SIZES = {
    "A": 1,       # 215.9 × 279.4
    "B": 2,       # 431.8 × 279.4（未實測，沿用列舉順序）
    "C": 3,       # 558.8 × 431.8
    "D": 4,       # 863.6 × 558.8（未實測）
    "E": 5,       # 1117.6 × 863.6
    "A4": 6,      # 297.0 × 210.0（橫放）
    "A4V": 7,     # 210.0 × 297.0（直放）
    "A3": 8,      # 420.0 × 297.0
    "A2": 9,      # 594.0 × 420.0
    "A1": 10,     # 841.0 × 594.0
    "A0": 11,     # 1189.0 × 841.0
}

# 實測確認的代碼 → (名稱, 寬 mm, 高 mm)，用於設定後驗證
_VERIFIED_SIZES = {
    1: ("A", 215.9, 279.4),
    2: ("B", 431.8, 279.4),
    3: ("C", 558.8, 431.8),
    5: ("E", 1117.6, 863.6),
    6: ("A4", 297.0, 210.0),
    7: ("A4", 210.0, 297.0),
    8: ("A3", 420.0, 297.0),
    9: ("A2", 594.0, 420.0),
    10: ("A1", 841.0, 594.0),
    11: ("A0", 1189.0, 841.0),
}

# ISheet::SetSize 實測會「隔一次失敗」：同一張圖頁上連續呼叫時，成功的下一次
# 必定回 False 且尺寸不變，再呼叫一次就成功。因此最多嘗試這麼多次。
_SET_SIZE_ATTEMPTS = 3

# swDwgTemplateViewScale_e / swSheetScaleMode_e：圖頁比例模式
SCALE_MODES = {
    "sheet": 0,      # 使用圖頁比例
    "view": 1,       # 使用視圖比例
    "custom": 2,     # 自訂
}

REVISION_ANCHORS = {
    "top_left": 1,
    "top_right": 2,
    "bottom_left": 3,
    "bottom_right": 4,
}


def _sheet_interface(sheet: Any) -> Any:
    module = gen_module()
    return bind(sheet, module.ISheet)


def _sheet_notes(sheet: Any) -> list[Any]:
    """列出圖紙視圖上的註記，供 InsertTitleBlock(INote[]) 使用。"""
    for view in to_list(safe_get(sheet, "GetViews", default=None)):
        if safe_get(view, "Type", default=None) != 1:
            continue
        notes = safe_get(view, "GetNotes", default=None)
        if notes is None or callable(notes):
            notes = safe_call(view, "GetNotes", default=None)
        return to_list(notes)
    return []


def _resolve_sheet(doc: Any, sheet_name: str | None) -> tuple[Any, str]:
    """取得 ISheet 物件並切換為作用中圖頁。"""
    names = to_list(safe_get(doc, "GetSheetNames", default=None))
    if not names:
        raise SWError("無法取得圖頁清單")

    if sheet_name is None:
        # 未指定時使用作用中圖頁
        active = safe_call(doc, "GetCurrentSheet", default=None)
        name = safe_get_or_call(active, "GetName", default=None) if active else None
        name = str(name) if name else str(names[0])
    else:
        name = str(sheet_name)
        if name not in [str(n) for n in names]:
            raise SWError(
                f"找不到圖頁 {name!r}；現有圖頁：{', '.join(str(n) for n in names)}"
            )

    if not safe_call(doc, "ActivateSheet", name, default=False):
        logger.debug("ActivateSheet(%r) 回傳 False，仍繼續嘗試", name)

    sheet = safe_call(doc, "Sheet", name, default=None)
    if sheet is None:
        raise SWError(f"無法取得圖頁物件：{name!r}")
    return sheet, name


def _sheet_scale(sheet: Any) -> dict | None:
    """讀圖頁比例。

    實測 SW 2024 SP05：`ISheet::GetProperties2` 回傳
    `(paperSize, templateIn, scale1, scale2, firstAngle, width, height, ...)`，
    第 3、4 碼就是圖頁比例，`SetScale` 後立即反映。舊做法拿 `GetViews` 第一個
    視圖的 ScaleRatio，但 `ISheet::GetViews` 只回模型視圖；視圖自訂比例
    （UseSheetScale=False）時會讀到視圖比例而誤判。
    """
    props = to_list(safe_get(sheet, "GetProperties2", default=None))
    if len(props) >= 4:
        try:
            num, den = float(props[2]), float(props[3])
        except (TypeError, ValueError):
            num = den = 0.0
        if num > 0 and den > 0:
            return {"ratio": [num, den], "decimal": rnd(num / den, 6)}
    # 退回舊做法：沿用圖頁比例的視圖
    for view in to_list(safe_get(sheet, "GetViews", default=None)):
        ratio = to_list(safe_get(view, "ScaleRatio", default=None))
        if len(ratio) >= 2:
            num, den = float(ratio[0]), float(ratio[1])
            return {
                "ratio": [num, den],
                "decimal": rnd(num / den, 6) if den else None,
            }
    return None


def _sheet_state(doc: Any, sheet: Any) -> dict:
    """讀回圖頁目前的實際狀態，作為設定後的驗證。"""
    # 圖紙尺寸要用 ISheet::GetSize（兩個 byref double），
    # ISheet::GetProperties 的前兩個值不是寬高。
    return {
        "name": safe_get_or_call(sheet, "GetName", default=None),
        "sheet_format": safe_get(sheet, "GetSheetFormatName", default=None),
        "paper_size": _read_paper_size(sheet),
        "scale": _sheet_scale(sheet),
    }


def _anchor_views(doc: Any) -> list[Any]:
    """取得可當錨點的「圖紙視圖」候選清單。

    表格類 API 的 anchorView 參數需要圖紙視圖。用 `ISheet::GetViews`
    取得（第一個元素就是圖紙視圖）；`IDrawingDoc::GetViews` 雖然也有
    成員，但實測回傳的是包在元組裡的 `PyIDispatch`，無法呼叫任何屬性或
    方法，因此不採用。
    """
    candidates: list[Any] = []
    sheet_names = to_list(safe_get(doc, "GetSheetNames", default=None))
    for name in sheet_names:
        sheet = safe_call(doc, "Sheet", name, default=None)
        if sheet is not None:
            candidates.extend(to_list(safe_get(sheet, "GetViews", default=None)))
    return [v for v in candidates if v is not None]


def _read_paper_size(sheet: Any) -> dict:
    """讀出實際圖紙尺寸與紙張代碼。

    實測（SW 2024 SP05, carrier.slddrw）：
    - `ISheet::GetSize(code, byref w, byref h)` 回傳代碼 2、
      寬高 0.4318 × 0.2794 m（= A3 橫放），**代碼與尺寸不一致**（自訂尺寸圖頁）。
    - `ISheet::GetProperties` 的**最後兩碼**才是寬高，
      前幾碼是原點與框線設定，不是尺寸。
    因此尺寸一律以 GetSize 的實測值為準，只有尺寸對得上 `_VERIFIED_SIZES`
    時才回報紙張名稱，避免把 A3 誤標成 B。
    """
    if pythoncom is None:
        return {"code": None, "name": None, "width_mm": None, "height_mm": None}
    width = win32com.client.VARIANT(pythoncom.VT_BYREF | pythoncom.VT_R8, 0.0)
    height = win32com.client.VARIANT(pythoncom.VT_BYREF | pythoncom.VT_R8, 0.0)
    try:
        code = sheet.GetSize(width, height)
    except Exception as exc:  # noqa: BLE001
        logger.debug("GetSize 失敗: %s", exc)
        return {"code": None, "name": None, "width_mm": None, "height_mm": None}
    width_mm = rnd(width.value * 1000, 1)
    height_mm = rnd(height.value * 1000, 1)

    # 用實測尺寸回頭比對已驗證的紙張表（允許 A3/A4 等直橫放）
    name = None
    if width_mm and height_mm:
        for size_name, w, h in _VERIFIED_SIZES.values():
            if {round(w, 1), round(h, 1)} == {width_mm, height_mm}:
                name = size_name
                break
    if name is None:
        known = _VERIFIED_SIZES.get(code)
        name = known[0] if known else None
    return {
        "code": code,
        "name": name,
        "width_mm": width_mm,
        "height_mm": height_mm,
    }


def _set_sheet_properties(
    file_path: str | None,
    sheet_name: str | None,
    scale_num: float | None,
    scale_den: float | None,
    paper_size: str | int | None,
    title_block: str | None,
    revision_table: bool,
    revision_position: str | None,
    activate: bool,
    revision_value: str | None = None,
) -> dict:
    resolved = resolve_document(file_path)
    doc = resolved["doc"]

    if safe_get(doc, "GetType", default=None) != SW_DOC_DRAWING:
        raise SWError("此工具僅適用於工程圖（.slddrw）")

    active_sheet = safe_call(doc, "GetCurrentSheet", default=None)
    original_name = safe_get_or_call(active_sheet, "GetName", default=None) if active_sheet else None
    sheet, name = _resolve_sheet(doc, sheet_name)
    changes: list[str] = []
    warnings: list[str] = []

    # --- 比例 -------------------------------------------------------------
    if scale_num is not None or scale_den is not None:
        num = float(scale_num) if scale_num is not None else 1.0
        den = float(scale_den) if scale_den is not None else 1.0
        if den == 0:
            raise SWError("比例分母不可為 0")
        if num <= 0 or den <= 0:
            raise SWError("比例必須為正數")
        # SetScale(numerator, denominator, useSheetScale, useStandardScale)
        # 後兩個參數是 byref bool；late-binding 傳 Python bool 即可
        ok = safe_call(sheet, "SetScale", num, den, True, True, default=False)
        if not ok:
            # 退回只傳比例值的兩參數形式
            ok = safe_call(sheet, "SetScale", num, den, default=False)
        applied = (_sheet_state(doc, sheet).get("scale") or {}).get("ratio")
        if ok and applied == [num, den]:
            changes.append(f"比例設為 {num:g}:{den:g}")
        else:
            warnings.append(
                f"比例設定失敗（目標 {num:g}:{den:g}，目前為 {applied}）"
            )

    # --- 圖紙大小 ---------------------------------------------------------
    if paper_size is not None:
        if isinstance(paper_size, str) and paper_size.upper() in PAPER_SIZES:
            code = PAPER_SIZES[paper_size.upper()]
        elif isinstance(paper_size, int):
            code = paper_size
        else:
            raise SWError(
                f"不支援的圖紙大小 {paper_size!r}；"
                f"可用代號：{', '.join(sorted(PAPER_SIZES))}"
            )
        # SetSize(size, width, height)；非自訂尺寸時寬高會被忽略。
        # 實測會隔一次失敗，回傳值不可靠，所以以 GetSize 讀回為準，未生效就再試。
        for _ in range(_SET_SIZE_ATTEMPTS):
            safe_call(sheet, "SetSize", code, 0.0, 0.0, default=False)
            actual = _read_paper_size(sheet)
            if actual["code"] == code:
                break
        if actual["code"] == code:
            changes.append(
                f"圖紙大小設為 {paper_size}"
                f"（{actual['width_mm']} × {actual['height_mm']} mm）"
            )
        else:
            # SetSize 對不支援的代碼會直接回 False，且尺寸不會變
            warnings.append(
                f"圖紙大小設定失敗（目標 {paper_size}／代碼 {code}，"
                f"目前仍是代碼 {actual['code']}）"
            )

    # --- 標題欄 -----------------------------------------------------------
    if title_block:
        bound_sheet = _sheet_interface(sheet)
        existing = safe_get(bound_sheet, "GetTitleBlock", default=None)
        if callable(existing):
            try:
                existing = existing()
            except Exception:  # noqa: BLE001
                existing = None
        if existing is not None:
            changes.append("圖頁已有標題欄")
        else:
            notes = _sheet_notes(sheet)
            selector = str(title_block).strip()
            if selector.lower() not in ("*", "all"):
                tokens = [item.strip().lower() for item in selector.split(",") if item.strip()]
                notes = [
                    note for note in notes
                    if any(
                        token in str(safe_get_or_call(note, "GetText", default="") or "").lower()
                        for token in tokens
                    )
                ]
            if not notes:
                warnings.append(
                    f"找不到符合 title_block={title_block!r} 的圖紙註記；"
                    "可用 '*' 或 'all' 選取全部圖紙註記"
                )
            else:
                try:
                    title = bound_sheet.InsertTitleBlock(bind_varray(notes))
                    if title is not None:
                        changes.append(f"建立標題欄（{len(notes)} 個註記）")
                    else:
                        warnings.append("InsertTitleBlock 未回傳標題欄物件")
                except Exception as exc:  # noqa: BLE001
                    warnings.append(
                        f"InsertTitleBlock 失敗：{getattr(exc, 'args', ['?'])[0]}"
                    )

    # --- 修訂表 -----------------------------------------------------------
    if revision_table:
        anchor_key = (revision_position or "top_right").strip().lower()
        if anchor_key not in REVISION_ANCHORS:
            raise SWError(
                f"不支援的 revision_position {revision_position!r}；"
                f"可用：{', '.join(REVISION_ANCHORS)}"
            )
        try:
            bound_sheet = _sheet_interface(sheet)
            table = bound_sheet.InsertRevisionTable2(
                True,                          # UseAnchorPoint
                0.0,                           # X（使用錨點時忽略）
                0.0,                           # Y
                REVISION_ANCHORS[anchor_key],  # AnchorType
                "",                            # TableTemplate：文件預設
                1,                             # Circle symbol
                True,                          # AutoUpdateZoomCells
            )
            if table is not None:
                changes.append(f"插入修訂表（{anchor_key}）")
                if revision_value:
                    revision_id = int(table.AddRevision(str(revision_value)))
                    if revision_id >= 0:
                        changes.append(f"加入修訂版次 {revision_value}")
                    else:
                        warnings.append(f"加入修訂版次 {revision_value!r} 失敗")
            else:
                warnings.append("InsertRevisionTable2 未回傳修訂表物件")
        except Exception as exc:  # noqa: BLE001
            warnings.append(
                f"修訂表插入失敗：{getattr(exc, 'args', ['?'])[0]}"
            )

    state = _sheet_state(doc, sheet)
    if not activate and original_name and str(original_name) != name:
        if not safe_call(doc, "ActivateSheet", str(original_name), default=False):
            warnings.append(f"無法恢復原作用中圖頁 {original_name!r}")
    return {
        "file_path": resolved["path"],
        "sheet": name,
        "changes": changes,
        "warnings": warnings,
        "state": state,
        "source": resolved["source"],
    }


def register_tools(mcp: FastMCP, sw: SWConnection) -> None:
    async def _dispatch(func, *args, **kwargs):
        try:
            return await sw.execute(func, *args, **kwargs)
        except SWError as exc:
            raise ToolError(str(exc)) from exc

    @mcp.tool()
    async def set_sheet_properties(
        file_path: str | None = None,
        sheet_name: str | None = None,
        scale_num: float | None = None,
        scale_den: float | None = None,
        paper_size: str | None = None,
        title_block: str | None = None,
        revision_table: bool = False,
        revision_position: str | None = None,
        revision_value: str | None = None,
        activate: bool = True,
    ) -> str:
        """設定工程圖圖頁屬性：比例、圖紙大小、標題欄、修訂表。

        Args:
            file_path: 工程圖路徑；省略則用作用中文件。
            sheet_name: 圖頁名稱；省略則用作用中圖頁。
            scale_num: 比例分子（例如 1）。
            scale_den: 比例分母（例如 2 表示 1:2）。
            paper_size: 圖紙大小代號，如 "A4"（橫放）、"A4V"（直放）、"A3"、"A2"、"A1"、"A0"。
            title_block: 標題欄註記選擇器；"*"/"all" 代表全部圖紙註記，
                或傳逗號分隔的註記文字片段。圖頁已有標題欄時不重複建立。
            revision_table: 是否插入修訂表。
            revision_position: 修訂表錨點：top_left/top_right/bottom_left/bottom_right。
            revision_value: 建表後要加入的第一個修訂版次，例如 "A"；省略則只建表。
            activate: 是否把該圖頁切為作用中。

        Returns:
            JSON 字串，含實際變更清單、警告與設定後的圖頁狀態。
        """
        result = await _dispatch(
            _set_sheet_properties,
            file_path,
            sheet_name,
            scale_num,
            scale_den,
            paper_size,
            title_block,
            revision_table,
            revision_position,
            activate,
            revision_value,
        )
        return json.dumps(result, ensure_ascii=False)
