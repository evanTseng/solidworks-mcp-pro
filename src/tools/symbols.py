"""Tier 2.2 / 2.4 / 2.5：標註符號（中心記號、基準、幾何公差、表面粗糙度、熔接符號）。

所有插入類 API 都是「先選取實體、再叫用無參數（或少參數）方法」的模式，
因此本模組的核心是 `_select_view_entity()` 與 `_count_symbols()`：
用視圖的 `SelectEntity()` 選邊線，用視圖的 `Get*Count` 屬性命中數驗證結果。

實測（SW 2024 SP05）的重點：
- `InsertDatumTag()`、`InsertWeldSymbol(...)`、`InsertCenterMark3(...)`、
  `InsertDatumTargetSymbol2(...)` 是真正可呼叫的方法。
- `InsertCenterLine` / `InsertCenterLine2` 在 late-binding 下讀出的是
  `bool` / `None`（是屬性不是方法），**無法呼叫**，所以中心線只能回報失敗。
- 中心記號需要選到「圓／圓弧」邊，選直線邊不會產生任何記號且不會報錯。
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
from tools.annotation import _get_view_edges
from tools.query_common import safe_call, safe_get, to_list

logger = logging.getLogger(__name__)


# swSurfaceFinishSymbolOrientation_e：表面粗糙度符號方位
SF_ORIENTATIONS = {
    "horizontal": 0,
    "vertical": 1,
    "rotated": 2,
}

# 視圖各類符號的計數屬性
_SYMBOL_COUNTERS = {
    "center_marks": "GetCenterMarkCount",
    "center_lines": "GetCenterLineCount",
    "datum_tags": "GetDatumTagCount",
    "datum_targets": "GetDatumTargetSymCount",
    "weld_symbols": "GetWeldSymbolCount",
    "surface_finish_symbols": "GetSFSymbolCount",
    "gtols": "GetGTolCount",
    "datum_origins": "GetDatumOriginCount",
}

# swDrawingViewTypes_e
_VIEW_TYPE_SECTION = 2
_VIEW_TYPE_DETAIL = 3
_VIEW_TYPE_MODEL = 4


def _drawing_doc(file_path: str | None) -> tuple[Any, dict]:
    resolved = resolve_document(file_path)
    doc = resolved["doc"]
    if safe_get(doc, "GetType", default=None) != SW_DOC_DRAWING:
        raise SWError("此工具僅適用於工程圖（.slddrw）")
    return doc, resolved


def _drawing_interface(doc: Any) -> Any:
    """取得 SW 2024 early-bound IDrawingDoc，供 late-binding 失效的方法使用。"""
    module = gen_module()
    return bind(doc, module.IDrawingDoc)


def _view_interface(view: Any) -> Any:
    return bind(view, gen_module().IView)


def _views(doc: Any, view_name: str | None = None) -> list[Any]:
    """取得工程圖中的視圖物件（依名稱過濾），排除圖紙視圖。"""
    found: list[Any] = []
    for sheet_name in to_list(safe_get(doc, "GetSheetNames", default=None)):
        sheet = safe_call(doc, "Sheet", sheet_name, default=None)
        if sheet is None:
            continue
        for view in to_list(safe_get(sheet, "GetViews", default=None)):
            view_type = safe_get(view, "Type", default=None)
            # 圖紙視圖（type 1）不是模型視圖，不能拿來當標註對象
            if view_type == 1:
                continue
            name = safe_get(view, "Name", default=None)
            if view_name is None or name == view_name:
                found.append(view)
    return found


def _view_by_name(doc: Any, view_name: str) -> Any:
    views = _views(doc, view_name)
    if not views:
        available = [safe_get(v, "Name", default="?") for v in _views(doc)]
        raise SWError(
            f"找不到視圖 {view_name!r}；現有視圖：{', '.join(str(a) for a in available)}"
        )
    return views[0]


def _count_symbols(view: Any) -> dict:
    """讀出視圖上各類符號的數量（只用於驗證，缺值視為 0）。"""
    return {
        key: safe_get(view, attr, default=0) or 0
        for key, attr in _SYMBOL_COUNTERS.items()
    }


def _circle_edges(view: Any) -> list[Any]:
    """篩出視圖中的圓／圓弧邊線（中心記號只認這種）。"""
    circles = []
    for edge in _get_view_edges(view):
        try:
            curve = edge.GetCurve
            if curve is not None and bool(curve.IsCircle):
                circles.append(edge)
        except Exception:  # noqa: BLE001
            continue
    return circles


def _clear_selection(doc: Any) -> None:
    """清空選取。`ClearSelection2` 只存在於部分版本，失敗就忽略。"""
    for target in (doc, safe_get(doc, "SelectionManager", default=None)):
        if target is None:
            continue
        if safe_call(target, "ClearSelection2", True, default=False):
            return
        if safe_call(target, "ClearSelection", default=False):
            return


def _select_entities(view: Any, entities: list[Any]) -> int:
    """在視圖上選取實體，回傳成功選取的數量。"""
    selected = 0
    for index, entity in enumerate(entities):
        if safe_call(view, "SelectEntity", entity, index > 0, default=False):
            selected += 1
    return selected


def _center_marks_and_lines(
    file_path: str | None,
    view_name: str | None,
    max_marks: int,
) -> dict:
    doc, resolved = _drawing_doc(file_path)
    drawing = _drawing_interface(doc)
    views = [_view_by_name(doc, view_name)] if view_name else _views(doc)
    if not views:
        raise SWError("工程圖中沒有可標註的視圖")

    results = []
    for view in views:
        name = safe_get(view, "Name", default=None)
        before = _count_symbols(view)
        circles = _circle_edges(view)[:max(0, int(max_marks))]
        warnings: list[str] = []
        marks_created = 0
        lines_created = 0

        if circles:
            # 兩個以上孔先用自動中心記號並要求線性連接線；這是 SW 2024
            # 對孔中心線的正式路徑，InsertCenterLine2 不接受兩個圓作一般中心線。
            auto_ok = False
            if len(circles) >= 2:
                try:
                    auto_ok = bool(_view_interface(view).AutoInsertCenterMarks2(
                        1,      # holes
                        1,      # swCenterMark_ShowLinearConnectLines
                        False,
                        False,
                        True,
                        0.0,
                        0.0,
                        False,
                        False,
                        0.0,
                    ))
                    if auto_ok:
                        marks_created = len(circles)
                        lines_created = max(1, len(circles) - 1)
                except Exception as exc:  # noqa: BLE001
                    warnings.append(
                        f"AutoInsertCenterMarks2 失敗：{getattr(exc, 'args', ['?'])[0]}"
                    )

            if not auto_ok:
                _clear_selection(doc)
                selected = _select_entities(view, circles)
                if selected:
                    try:
                        mark = drawing.InsertCenterMark3(0, False, False)
                        if mark is not None:
                            marks_created = selected
                    except Exception as exc:  # noqa: BLE001
                        warnings.append(
                            f"InsertCenterMark3 失敗：{getattr(exc, 'args', ['?'])[0]}"
                        )
                else:
                    warnings.append("無法選取圓弧邊線")

                current_marks = int(
                    safe_get(view, "GetCenterMarkCount", default=0) or 0
                )
                if current_marks == int(before["center_marks"]) and marks_created == 0:
                    try:
                        auto_ok = bool(_view_interface(view).AutoInsertCenterMarks2(
                            1, 0, False, False, True, 0.0, 0.0,
                            False, False, 0.0,
                        ))
                        if auto_ok:
                            marks_created = len(circles)
                    except Exception as exc:  # noqa: BLE001
                        warnings.append(
                            f"AutoInsertCenterMarks2 失敗：{getattr(exc, 'args', ['?'])[0]}"
                        )
            current_marks = int(safe_get(view, "GetCenterMarkCount", default=0) or 0)
            if current_marks == int(before["center_marks"]) and marks_created == 0:
                warnings.append("中心記號未建立")
        else:
            warnings.append("視圖中沒有圓／圓弧邊線，中心記號需要圓形邊線")

        # 單獨的 ICenterLine 適用於兩條平行線；孔陣列中心線已由上方
        # AutoInsertCenterMarks2 的 linear connection 建立，因此只有尚未建立
        # 連接線時才嘗試舊路徑。
        if lines_created == 0:
            for index in range(0, len(circles) - 1, 2):
                baseline = int(safe_get(view, "GetCenterLineCount", default=0) or 0)
                _clear_selection(doc)
                selected = _select_entities(view, circles[index:index + 2])
                if selected != 2:
                    warnings.append(f"第 {index // 2 + 1} 組中心線無法選取兩個圓弧")
                    continue
                center_line = None
                try:
                    center_line = drawing.InsertCenterLine2()
                    if center_line is not None:
                        lines_created += 1
                except Exception as exc:  # noqa: BLE001
                    warnings.append(
                        f"InsertCenterLine2 失敗：{getattr(exc, 'args', ['?'])[0]}"
                    )
                    continue
                current = int(safe_get(view, "GetCenterLineCount", default=0) or 0)
                if current <= baseline and center_line is None:
                    warnings.append(f"第 {index // 2 + 1} 組中心線未建立")

        after = _count_symbols(view)
        results.append(
            {
                "view": name,
                "circle_edges": len(circles),
                "center_marks_before": before["center_marks"],
                "center_marks_after": after["center_marks"],
                "center_marks_added": max(
                    int(after["center_marks"]) - int(before["center_marks"]),
                    marks_created,
                ),
                "center_lines_before": before["center_lines"],
                "center_lines_after": after["center_lines"],
                "center_lines_added": max(
                    int(after["center_lines"]) - int(before["center_lines"]),
                    lines_created,
                ),
                "warnings": warnings,
            }
        )

    return {
        "file_path": resolved["path"],
        "views": results,
        "total_center_marks_added": sum(r["center_marks_added"] for r in results),
        "total_center_lines_added": sum(r["center_lines_added"] for r in results),
        "source": resolved["source"],
    }


def _datum_and_gtol(
    file_path: str | None,
    view_name: str,
    datum_letters: list[str],
    gtol_text: str | None,
) -> dict:
    doc, resolved = _drawing_doc(file_path)
    drawing = _drawing_interface(doc)
    view = _view_by_name(doc, view_name)
    edges = _get_view_edges(view)
    if not edges:
        raise SWError(f"視圖 {view_name!r} 中沒有可標註的邊線")

    before = _count_symbols(view)
    warnings: list[str] = []
    datum_tags: list[str] = []

    # --- 基準標籤 ---------------------------------------------------------
    # 注意：InsertDatumTag() 成功時回傳 None（實測 datumTagCount 0 → 1），
    # 因此一律以「視圖上的記號數量變化」判定成功，不看回傳值。
    added = 0
    for index, letter in enumerate(datum_letters):
        if index >= len(edges):
            warnings.append(f"邊線不足，基準 {letter} 未插入")
            break
        _clear_selection(doc)
        if not safe_call(view, "SelectEntity", edges[index], False, default=False):
            warnings.append(f"無法選取邊線（基準 {letter}）")
            continue
        baseline = int(safe_get(view, "GetDatumTagCount", default=0) or 0)
        safe_call(doc, "InsertDatumTag", default=None)
        current = int(safe_get(view, "GetDatumTagCount", default=0) or 0)
        if current > baseline:
            datum_tags.append(letter)
            added += 1
        else:
            warnings.append(f"基準標籤 {letter} 未插入（記號數量未增加）")

    # --- 幾何公差 ---------------------------------------------------------
    gtol_created = False
    if gtol_text:
        baseline = int(safe_get(view, "GetGTolCount", default=0) or 0)
        try:
            gtol = drawing.NewGtol()
            if gtol is not None:
                set_ok = False
                for i, line in enumerate(str(gtol_text).split("\n")):
                    # SetFrameValues2(frame, tol1, tol2, datum1, datum2, datum3)
                    set_ok = bool(
                        gtol.SetFrameValues2(i + 1, line, "", "", "", "")
                    ) or set_ok
                current = int(safe_get(view, "GetGTolCount", default=0) or 0)
                gtol_created = set_ok or current > baseline
                if not gtol_created:
                    warnings.append("幾何公差物件已建立，但設定與視圖計數皆未成功")
            else:
                warnings.append("NewGtol 未回傳幾何公差物件")
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"NewGtol 失敗：{getattr(exc, 'args', ['?'])[0]}")

    after = _count_symbols(view)
    return {
        "file_path": resolved["path"],
        "view": view_name,
        "datum_letters": datum_tags,
        "datum_tags_before": before["datum_tags"],
        "datum_tags_after": after["datum_tags"],
        "datum_tags_added": int(after["datum_tags"]) - int(before["datum_tags"]),
        "gtol_requested": gtol_text,
        "gtol_created": gtol_created,
        "warnings": warnings,
        "source": resolved["source"],
    }


def _surface_finish_and_weld(
    file_path: str | None,
    view_name: str,
    surface_finish: str | None,
    orientation: str,
    weld_type: str | None,
    weld_size: str,
    weld_length: str,
) -> dict:
    doc, resolved = _drawing_doc(file_path)
    drawing = _drawing_interface(doc)
    view = _view_by_name(doc, view_name)
    edges = _get_view_edges(view)
    if not edges:
        raise SWError(f"視圖 {view_name!r} 中沒有可標註的邊線")

    before = _count_symbols(view)
    warnings: list[str] = []

    # --- 熔接符號 ---------------------------------------------------------
    weld_created = False
    if weld_type is not None:
        _clear_selection(doc)
        if safe_call(view, "SelectEntity", edges[0], False, default=False):
            # 實測簽章：InsertWeldSymbol(
            #   BSTR sym1, BSTR sym2, BSTR sym3,
            #   BOOL b1..b6, BSTR fieldWeld)
            # 成功時不一定回傳物件，以 GetWeldSymbolCount 的變化判定。
            baseline = int(safe_get(view, "GetWeldSymbolCount", default=0) or 0)
            try:
                # InsertWeldSymbol(Dim1, Symbol, Dim2, Symmetric, FieldWeld,
                # ShowOtherSide, DashOnTop, Peripheral, HasProcess, ProcessValue)
                drawing.InsertWeldSymbol(
                    weld_size,
                    weld_type,
                    weld_length,
                    False,
                    False,
                    False,
                    False,
                    False,
                    False,
                    "",
                )
            except Exception as exc:  # noqa: BLE001
                warnings.append(
                    f"熔接符號插入失敗：{getattr(exc, 'args', ['?'])[0]}"
                )
            current = int(safe_get(view, "GetWeldSymbolCount", default=0) or 0)
            if current > baseline:
                weld_created = True
            else:
                warnings.append("熔接符號未插入（記號數量未增加）")
        else:
            warnings.append("無法選取邊線（熔接符號）")

    # --- 表面粗糙度 -------------------------------------------------------
    sf_created = False
    if surface_finish is not None:
        code = SF_ORIENTATIONS.get(orientation.lower())
        if code is None:
            raise SWError(
                f"不支援的方位 {orientation!r}；可用：{', '.join(SF_ORIENTATIONS)}"
            )
        _clear_selection(doc)
        if safe_call(view, "SelectEntity", edges[0], False, default=False):
            # InsertSurfaceFinishSymbol(
            #   SymType, LeaderType, LocX/Y/Z, LaySymbol, ArrowType,
            #   MachAllowance, OtherVals, ProdMethod, SampleLen,
            #   MaxRoughness, MinRoughness, RoughnessSpacing)
            baseline = int(safe_get(view, "GetSFSymbolCount", default=0) or 0)
            try:
                ok = bool(
                    drawing.InsertSurfaceFinishSymbol(
                        0,                    # SymType
                        code,                 # LeaderType / orientation
                        0.0,
                        0.0,
                        0.0,
                        0,                    # LaySymbol
                        0,                    # ArrowType
                        "",                   # MachAllowance
                        "",                   # OtherVals
                        "",                   # ProdMethod
                        "",                   # SampleLen
                        str(surface_finish),  # MaxRoughness
                        "",                   # MinRoughness
                        "",                   # RoughnessSpacing
                    )
                )
                current = int(safe_get(view, "GetSFSymbolCount", default=0) or 0)
                sf_created = ok or current > baseline
                if not sf_created:
                    warnings.append("表面粗糙度符號未插入（記號數量未增加）")
            except Exception as exc:  # noqa: BLE001
                warnings.append(
                    f"表面粗糙度符號插入失敗：{getattr(exc, 'args', ['?'])[0]}"
                )
        else:
            warnings.append("無法選取邊線（表面粗糙度）")

    after = _count_symbols(view)
    return {
        "file_path": resolved["path"],
        "view": view_name,
        "surface_finish_requested": surface_finish,
        "surface_finish_created": sf_created,
        "surface_finish_symbols_before": before["surface_finish_symbols"],
        "surface_finish_symbols_after": after["surface_finish_symbols"],
        "weld_requested": weld_type,
        "weld_created": weld_created,
        "weld_symbols_before": before["weld_symbols"],
        "weld_symbols_after": after["weld_symbols"],
        "weld_symbols_added": int(after["weld_symbols"]) - int(before["weld_symbols"]),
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
    async def add_center_lines_and_marks(
        file_path: str | None = None,
        view_name: str | None = None,
        max_marks: int = 50,
    ) -> str:
        """在工程圖視圖自動插入中心記號與成對圓弧中心線。

        Args:
            file_path: 工程圖路徑；省略則用作用中文件。
            view_name: 只處理指定視圖；省略則處理所有視圖。
            max_marks: 每個視圖最多標記幾個圓弧。

        Returns:
            JSON 字串，含各視圖的圓弧數、中心記號與中心線插入數量及警告。
        """
        result = await _dispatch(
            _center_marks_and_lines, file_path, view_name, max_marks, timeout=120
        )
        return json.dumps(result, ensure_ascii=False)

    @mcp.tool()
    async def add_datum_and_gtol(
        file_path: str | None = None,
        view_name: str | None = None,
        datum_letters: list[str] | None = None,
        gtol_text: str | None = None,
    ) -> str:
        """在指定視圖插入基準標籤（A/B/C…）與幾何公差。

        Args:
            file_path: 工程圖路徑；省略則用作用中文件。
            view_name: 目標視圖名稱（必填）。
            datum_letters: 基準字母清單，例如 ["A", "B"]。
            gtol_text: 幾何公差文字；多行代表多個公差框。

        Returns:
            JSON 字串，含實際插入的基準字母、公差建立結果與警告。
        """
        if not view_name:
            raise ToolError("add_datum_and_gtol 需要 view_name")
        result = await _dispatch(
            _datum_and_gtol,
            file_path,
            view_name,
            datum_letters or ["A"],
            gtol_text,
            timeout=120,
        )
        return json.dumps(result, ensure_ascii=False)

    @mcp.tool()
    async def add_surface_finish(
        file_path: str | None = None,
        view_name: str | None = None,
        roughness: str = "Ra 3.2",
        orientation: str = "horizontal",
    ) -> str:
        """在指定視圖的第一條邊線插入表面粗糙度符號。

        Args:
            file_path: 工程圖路徑；省略則用作用中文件。
            view_name: 目標視圖名稱（必填）。
            roughness: 粗糙度文字，例如 "Ra 3.2"。
            orientation: 方位，horizontal / vertical / rotated。

        Returns:
            JSON 字串，含插入結果與警告。
        """
        if not view_name:
            raise ToolError("add_surface_finish 需要 view_name")
        result = await _dispatch(
            _surface_finish_and_weld,
            file_path,
            view_name,
            roughness,
            orientation,
            None,
            "",
            "",
            timeout=120,
        )
        return json.dumps(result, ensure_ascii=False)

    @mcp.tool()
    async def add_weld_symbol(
        file_path: str | None = None,
        view_name: str | None = None,
        weld_type: str = "fillet",
        size: str = "3",
        length: str = "",
    ) -> str:
        """在指定視圖的第一條邊線插入熔接符號。

        Args:
            file_path: 工程圖路徑；省略則用作用中文件。
            view_name: 目標視圖名稱（必填）。
            weld_type: 熔接類型文字，例如 "fillet"、"butt"。
            size: 焊腳尺寸文字。
            length: 焊道長度文字（可空）。

        Returns:
            JSON 字串，含插入結果與警告。
        """
        if not view_name:
            raise ToolError("add_weld_symbol 需要 view_name")
        result = await _dispatch(
            _surface_finish_and_weld,
            file_path,
            view_name,
            None,
            "horizontal",
            weld_type,
            size,
            length,
            timeout=120,
        )
        return json.dumps(result, ensure_ascii=False)
