"""Tier 2.10：堆疊式氣球與氣球屬性編輯。

實測簽章（SW 2024 SP05，`pythoncom.LoadTypeLib` 探測）：
- `IModelDocExtension::CreateStackedBalloonOptions()` → `IStackedBalloonOptions`
- `IModelDocExtension::InsertStackedBalloon2(VARIANT options)` → 氣球註記
- `IModelDocExtension::InsertStackedBalloon(I4 style, I4 size, I4 upperTextContent,
  BSTR upperText, I4 lowerTextContent, BSTR lowerText, R8 customSize,
  BOOL showQuantity, I2 quantityPlacement, BSTR quantityDenotationText)`
- `IStackedBalloonOptions` 可設成員：`Style`、`Size`、`CustomSize`、
  `UpperTextContent`、`UpperText`、`LowerTextContent`、`LowerText`、
  `BalloonsPerLine`、`ShowQuantity`、`QuantityPlacement`、
  `QuantityDenotationText`、`QuantityOverride`、`QuantityOverrideValue`、
  `StackDirection`、`ItemNumberStart`、`ItemNumberIncrement`、`ItemOrder`、
  `Layername`
- `INote::HasBalloon`、`INote::GetBalloonInfo`、`INote::GetText`、`INote::SetText`

`InsertStackedBalloon2` 成功時常回傳 `None`，因此以「視圖註記數」變化判定。
"""

from __future__ import annotations

import json
import logging
from typing import Any

from mcp.server.fastmcp import FastMCP

from errors import SWError, ToolError
from sw_binding import bind, gen_module
from sw_connection import SWConnection
from sw_constants import SW_DOC_DRAWING
from sw_docs import resolve_document
from tools.query_common import safe_call, safe_get, to_list

logger = logging.getLogger(__name__)


# swBalloonStyle_e（SW 2024 SP05 SolidWorks.Interop.swconst）
BALLOON_STYLES = {
    "none": 0,
    "circular": 1,
    "triangle": 2,
    "hexagon": 3,
    "box": 4,
    "diamond": 5,
    "pentagon": 6,
    "split_circle": 7,
    "flag_pentagon": 8,
    "flag_triangle": 9,
    "underline": 10,
    "square": 11,
    "split_square": 19,
}

# swBalloonFit_e
BALLOON_SIZES = {
    "tight": 0,
    "1char": 1,
    "2char": 2,
    "3char": 3,
    "4char": 4,
    "5char": 5,
    "user": 6,
}

# swBalloonTextContent_e
UPPER_TEXT_CONTENT = {"custom": 0, "item_number": 1, "quantity": 2}
LOWER_TEXT_CONTENT = {"custom": 0, "item_number": 1, "quantity": 2}


def _drawing_doc(file_path: str | None) -> tuple[Any, dict]:
    resolved = resolve_document(file_path)
    doc = resolved["doc"]
    if safe_get(doc, "GetType", default=None) != SW_DOC_DRAWING:
        raise SWError("此工具僅適用於工程圖（.slddrw）")
    return doc, resolved


def _extension_interface(doc: Any) -> Any:
    module = gen_module()
    extension = safe_get(doc, "Extension", default=None)
    if extension is None:
        raise SWError("取不到 ModelDocExtension")
    return bind(extension, module.IModelDocExtension)


def _view_interface(view: Any) -> Any:
    return bind(view, gen_module().IView)


def _note_interface(note: Any) -> Any:
    return bind(note, gen_module().INote)


def _sheet(doc: Any) -> Any:
    """取得圖頁；`GetCurrentSheet` 在 SW 2024 late binding 下回傳 None。"""
    names = to_list(safe_get(doc, "GetSheetNames", default=None))
    if not names:
        raise SWError("工程圖中沒有圖頁")
    sheet = safe_call(doc, "Sheet", names[0], default=None)
    if sheet is None:
        raise SWError("取不到圖頁")
    return sheet


def _views(sheet: Any) -> list[Any]:
    return [
        v
        for v in to_list(safe_get(sheet, "GetViews", default=None))
        if safe_get(v, "Type", default=None) != 1
    ]


def _view_by_name(sheet: Any, name: str) -> Any:
    for view in _views(sheet):
        if safe_get(view, "Name", default=None) == name:
            return view
    raise SWError(f"找不到視圖 {name!r}")


def _annotation_count(sheet: Any) -> int:
    return sum(
        int(safe_get(v, "GetAnnotationCount", default=0) or 0) for v in _views(sheet)
    )


def _lookup(mapping: dict[str, int], value: Any, label: str) -> int:
    if isinstance(value, bool):
        raise SWError(f"{label} 不接受布林值")
    if isinstance(value, int):
        return value
    key = str(value).strip().lower()
    if key in mapping:
        return mapping[key]
    raise SWError(
        f"不支援的 {label} {value!r}；可用：{', '.join(sorted(mapping))} 或整數代碼"
    )


def _apply_options(options: Any, settings: dict[str, Any]) -> list[str]:
    warnings: list[str] = []
    for name, value in settings.items():
        if value is None:
            continue
        try:
            setattr(options, name, value)
        except Exception as exc:  # noqa: BLE001
            warnings.append(
                f"設定 {name} 失敗：{getattr(exc, 'args', ['?'])[0]}"
            )
    return warnings


def _add_stacked_balloon(
    file_path: str | None,
    view_name: str,
    edge_indices: list[int],
    style: str,
    size: str,
    upper_text: str,
    lower_text: str,
    balloons_per_line: int,
    show_quantity: bool,
) -> dict:
    doc, resolved = _drawing_doc(file_path)
    sheet = _sheet(doc)
    view = _view_by_name(sheet, view_name)

    warnings: list[str] = []
    style_code = _lookup(BALLOON_STYLES, style, "style")
    size_code = _lookup(BALLOON_SIZES, size, "size")

    from tools.annotation import _get_view_edges

    # IView::GetEdges 是屬性（不是方法），先讀屬性再退回呼叫
    edges = to_list(safe_get(view, "GetEdges", default=None))
    if not edges:
        edges = to_list(safe_call(view, "GetEdges", default=None))
    if not edges:
        edges = _get_view_edges(view)
    if not edges:
        raise SWError(f"視圖 {view_name!r} 沒有邊線可標註")

    wanted = [i for i in edge_indices if 0 <= i < len(edges)]
    if not wanted:
        raise SWError(
            f"edge_indices 全部超出範圍：視圖有 {len(edges)} 條邊線，"
            f"收到 {edge_indices}"
        )
    if len(wanted) != len(edge_indices):
        warnings.append(
            f"部分 edge_indices 超出範圍（視圖僅 {len(edges)} 條邊線），"
            f"實際使用 {wanted}"
        )

    # 先清空選取，再逐條選取
    try:
        doc.ClearSelection2(True)
    except Exception:  # noqa: BLE001
        pass
    selected = 0
    for offset, idx in enumerate(wanted):
        if safe_call(view, "SelectEntity", edges[idx], offset > 0, default=False):
            selected += 1
    if selected == 0:
        raise SWError("無法選取任何邊線，氣球未建立")

    ext = _extension_interface(doc)

    before = _annotation_count(sheet)
    created_note = None
    options = None
    try:
        raw_options = ext.CreateStackedBalloonOptions()
        if raw_options is not None:
            options = bind(raw_options, gen_module().IStackedBalloonOptions)
    except Exception as exc:  # noqa: BLE001
        warnings.append(
            f"CreateStackedBalloonOptions 失敗：{getattr(exc, 'args', ['?'])[0]}"
        )

    if options is not None:
        settings = {
            "Style": style_code,
            "Size": size_code,
            "BalloonsPerLine": int(balloons_per_line),
            "ShowQuantity": bool(show_quantity),
        }
        if upper_text:
            settings["UpperTextContent"] = UPPER_TEXT_CONTENT["custom"]
            settings["UpperText"] = str(upper_text)
        if lower_text:
            settings["LowerTextContent"] = LOWER_TEXT_CONTENT["custom"]
            settings["LowerText"] = str(lower_text)
        warnings.extend(_apply_options(options, settings))
        try:
            created_note = ext.InsertStackedBalloon2(options)
        except Exception as exc:  # noqa: BLE001
            warnings.append(
                f"InsertStackedBalloon2 失敗：{getattr(exc, 'args', ['?'])[0]}"
            )
    else:
        # 退化到 10 參數版
        try:
            created_note = ext.InsertStackedBalloon(
                style_code,
                size_code,
                UPPER_TEXT_CONTENT["custom"] if upper_text else 0,
                upper_text or "",
                LOWER_TEXT_CONTENT["custom"] if lower_text else 0,
                lower_text or "",
                0.0,
                bool(show_quantity),
                0,
                "",
            )
            warnings.append(
                "CreateStackedBalloonOptions 未提供選項物件，"
                "已改用 InsertStackedBalloon（10 參數版）"
            )
        except Exception as exc:  # noqa: BLE001
            warnings.append(
                f"InsertStackedBalloon 亦失敗：{getattr(exc, 'args', ['?'])[0]}"
            )

    sheet = _sheet(doc)
    after = _annotation_count(sheet)
    created = after > before
    if not created and not warnings:
        warnings.append("堆疊氣球未建立（視圖註記數未增加）")

    return {
        "file_path": resolved["path"],
        "view": view_name,
        "edge_indices": wanted,
        "edges_selected": selected,
        "style": style,
        "size": size,
        "upper_text": upper_text,
        "lower_text": lower_text,
        "balloons_per_line": balloons_per_line,
        "show_quantity": show_quantity,
        "notes_before": before,
        "notes_after": after,
        "created": created,
        "note_text": _read(created_note, "GetText"),
        "warnings": warnings,
        "source": resolved["source"],
    }


def _read(obj: Any, name: str, default: Any = None) -> Any:
    """讀取成員值；early-bound `INote.GetText` 等是方法，要呼叫才拿得到值。

    直接 `safe_get` 會拿到 bound method，`json.dumps` 隨即失敗。
    """
    if obj is None:
        return default
    value = safe_get(obj, name, default=default)
    if callable(value):
        try:
            value = value()
        except Exception:  # noqa: BLE001
            return default
    return value


def _balloon_notes(view: Any) -> list[Any]:
    """以 early-bound IView 列舉氣球註記。"""
    try:
        raw_notes = to_list(_view_interface(view).GetNotes())
    except Exception:  # noqa: BLE001
        raw_notes = to_list(safe_call(view, "GetNotes", default=None))

    notes = []
    for raw in raw_notes:
        try:
            note = _note_interface(raw)
            has_balloon = safe_get(note, "HasBalloon", default=False)
            if callable(has_balloon):
                has_balloon = note.HasBalloon()
            if has_balloon:
                notes.append(note)
        except Exception:  # noqa: BLE001
            logger.debug("列舉氣球註記失敗", exc_info=True)
    return notes


def _edit_balloon_properties(
    file_path: str | None,
    view_name: str,
    balloon_index: int,
    text: str,
    style: str,
    size: str,
) -> dict:
    doc, resolved = _drawing_doc(file_path)
    sheet = _sheet(doc)
    view = _view_by_name(sheet, view_name)

    notes = _balloon_notes(view)
    if not notes:
        raise SWError(
            f"視圖 {view_name!r} 中找不到可列舉的氣球註記；"
            "請先用 list_balloons 確認索引，或在同一視圖建立氣球後重試"
        )
    if balloon_index < 0 or balloon_index >= len(notes):
        raise SWError(
            f"balloon_index 超出範圍：共有 {len(notes)} 個氣球，"
            f"索引須為 0..{len(notes) - 1}"
        )

    note = notes[balloon_index]
    warnings: list[str] = []
    changes: dict[str, Any] = {}

    if text:
        try:
            note.SetText(str(text))
            changes["text"] = _read(note, "GetText")
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"SetText 失敗：{getattr(exc, 'args', ['?'])[0]}")

    before = _read(note, "GetBalloonInfo")
    if style or size:
        try:
            raw_options = note.GetBalloonOptions()
            if raw_options is None:
                raise SWError("GetBalloonOptions 未回傳選項物件")
            options = bind(raw_options, gen_module().IBalloonOptions)
            if style:
                options.Style = _lookup(BALLOON_STYLES, style, "style")
                changes["style"] = style
            if size:
                options.Size = _lookup(BALLOON_SIZES, size, "size")
                changes["size"] = size
        except Exception as exc:  # noqa: BLE001
            warnings.append(
                f"修改氣球樣式／尺寸失敗：{getattr(exc, 'args', ['?'])[0]}"
            )

    return {
        "file_path": resolved["path"],
        "view": view_name,
        "balloon_index": balloon_index,
        "balloon_count": len(notes),
        "current_info": to_list(before) if before is not None else None,
        "changes": changes,
        "warnings": warnings,
        "source": resolved["source"],
    }


def _list_balloons(file_path: str | None, view_name: str | None = None) -> dict:
    doc, resolved = _drawing_doc(file_path)
    sheet = _sheet(doc)
    targets = [_view_by_name(sheet, view_name)] if view_name else _views(sheet)

    warnings: list[str] = []
    items = []
    scanned = 0
    for view in targets:
        scanned += 1
        for index, note in enumerate(_balloon_notes(view)):
            items.append(
                {
                    "view": _read(view, "Name"),
                    "index": index,
                    "text": _read(note, "GetText"),
                    "info": to_list(_read(note, "GetBalloonInfo")),
                }
            )
    if not items:
        warnings.append(
            f"已掃描 {scanned} 個視圖但未找到可列舉的氣球；"
            "這可能表示圖中沒有氣球，或該視圖未公開 GetNotes 結果"
        )
    return {
        "file_path": resolved["path"],
        "balloon_count": len(items),
        "balloons": items,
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
    async def list_balloons(
        file_path: str | None = None, view_name: str | None = None
    ) -> str:
        """列出工程圖中的氣球註記（文字與氣球資訊）。

        Args:
            file_path: 工程圖路徑；省略則用作用中文件。
            view_name: 只查指定視圖；省略則查所有視圖。

        Returns:
            JSON 字串，含氣球數量、所在視圖、文字與氣球資訊。
        """
        result = await _dispatch(_list_balloons, file_path, view_name, timeout=180)
        return json.dumps(result, ensure_ascii=False)

    @mcp.tool()
    async def add_stacked_balloon(
        file_path: str | None = None,
        view_name: str = "",
        edge_indices: list[int] | None = None,
        style: str = "circular",
        size: str = "2char",
        upper_text: str = "",
        lower_text: str = "",
        balloons_per_line: int = 3,
        show_quantity: bool = False,
    ) -> str:
        """在選取的邊線群上插入堆疊式氣球。

        Args:
            file_path: 工程圖路徑；省略則用作用中文件。
            view_name: 目標視圖名稱。
            edge_indices: 要標註的邊線索引清單。
            style: circular / triangle / hexagon / box / square / diamond 或整數代碼。
            size: tight / 1char / 2char … / 5char / user 或整數代碼。
            upper_text: 上排自訂文字，留空則用項次編號。
            lower_text: 下排自訂文字。
            balloons_per_line: 每行氣球數。
            show_quantity: 是否顯示數量。

        Returns:
            JSON 字串，含選取的邊線數、註記數變化與警告。
        """
        if not view_name:
            raise ToolError("add_stacked_balloon 需要 view_name")
        result = await _dispatch(
            _add_stacked_balloon,
            file_path,
            view_name,
            edge_indices or [0],
            style,
            size,
            upper_text,
            lower_text,
            balloons_per_line,
            show_quantity,
            timeout=180,
        )
        return json.dumps(result, ensure_ascii=False)

    @mcp.tool()
    async def edit_balloon_properties(
        file_path: str | None = None,
        view_name: str = "",
        balloon_index: int = 0,
        text: str = "",
        style: str = "",
        size: str = "",
    ) -> str:
        """編輯既有氣球的文字與（受限的）樣式屬性。

        Args:
            file_path: 工程圖路徑；省略則用作用中文件。
            view_name: 氣球所在視圖。
            balloon_index: 氣球索引（先用 list_balloons 查）。
            text: 新文字，留空則不變更。
            style: 目標樣式，留空則不變更。
            size: 目標尺寸，留空則不變更。

        Returns:
            JSON 字串，含氣球現況、已變更欄位與警告。
        """
        if not view_name:
            raise ToolError("edit_balloon_properties 需要 view_name")
        result = await _dispatch(
            _edit_balloon_properties,
            file_path,
            view_name,
            balloon_index,
            text,
            style,
            size,
            timeout=120,
        )
        return json.dumps(result, ensure_ascii=False)
