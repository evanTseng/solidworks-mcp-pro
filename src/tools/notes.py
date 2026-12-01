"""Tier 2.3 / 2.7：孔標註與孔表、修訂符號、文字註記、多段引線。

這三類都靠「先選取、再插入」的 DrawingDoc / View 方法，簽章經
`pythoncom.LoadTypeLib` 實際探測（見各函式註解）。

實測（SW 2024 SP05）可用的成員：
- `IDrawingDoc::AddHoleCallout2(R8 x, R8 y, R8 z)`（3 參數版）
- `IView::InsertHoleTable3(BOOL useAnchor, R8 x, R8 y, I4 anchor, BSTR template,
   BSTR tag, I4 config, I4 origin, VARIANT)`（9 參數版）
- `IDrawingDoc::InsertRevisionSymbol(R8 x, R8 y)`
- `IDrawingDoc::InsertNewNote2(...)`（11 參數版）與 `InsertNewNote(...)`（6 參數版）
- `IDrawingDoc::InsertMultiJogLeader3(VARIANT, I4, I4)`
"""

from __future__ import annotations

import json
import logging
import math
from typing import Any

from mcp.server.fastmcp import FastMCP

from errors import SWError, ToolError
from sw_binding import bind, bind_varray, gen_module
from sw_connection import SWConnection
from sw_constants import SW_DOC_DRAWING
from sw_docs import resolve_document
from tools.annotation import _get_view_edges
from tools.query_common import safe_call, safe_get, to_list

logger = logging.getLogger(__name__)


# swHoleTableOriginType_e 常用值
HOLE_TABLE_ORIGINS = {"view": 0, "sheet": 1}
# swViewEntityType_e（SW 2024 swconst.tlb）
VIEW_ENTITY_EDGE = 1
VIEW_ENTITY_VERTEX = 2

# swNoteLeaderType_e：註記引線端點樣式
NOTE_LEADER_STYLES = {"none": 0, "straight": 1, "bent": 2, "underline": 3}


def _drawing_doc(file_path: str | None) -> tuple[Any, dict]:
    resolved = resolve_document(file_path)
    doc = resolved["doc"]
    if safe_get(doc, "GetType", default=None) != SW_DOC_DRAWING:
        raise SWError("此工具僅適用於工程圖（.slddrw）")
    return doc, resolved


def _drawing_interface(doc: Any) -> Any:
    module = gen_module()
    return bind(doc, module.IDrawingDoc)


def _math_points(points: list[list[float]]) -> Any:
    app = SWConnection.get_instance().get_app()
    raw_math = app.GetMathUtility
    math_util = bind(raw_math, gen_module().IMathUtility)
    created = []
    for point in points:
        item = math_util.CreatePoint(list(point))
        if item is None:
            raise SWError(f"CreatePoint 失敗：{point}")
        created.append(item)
    return bind_varray(created)


def _views(doc: Any, view_name: str | None = None) -> list[Any]:
    found: list[Any] = []
    for sheet_name in to_list(safe_get(doc, "GetSheetNames", default=None)):
        sheet = safe_call(doc, "Sheet", sheet_name, default=None)
        if sheet is None:
            continue
        for view in to_list(safe_get(sheet, "GetViews", default=None)):
            if safe_get(view, "Type", default=None) == 1:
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


def _clear_selection(doc: Any) -> None:
    for target in (doc, safe_get(doc, "SelectionManager", default=None)):
        if target is None:
            continue
        if safe_call(target, "ClearSelection2", True, default=False):
            return
        if safe_call(target, "ClearSelection", default=False):
            return


def _hole_table_count(view: Any) -> int:
    return int(safe_get(view, "GetHoleTableCount", default=0) or 0)


def _note_count(view: Any) -> int:
    return int(safe_get(view, "GetNoteCount", default=0) or 0)


def _view_notes(view: Any) -> list[Any]:
    notes = safe_get(view, "GetNotes", default=None)
    if notes is None or callable(notes):
        notes = safe_call(view, "GetNotes", default=None)
    return to_list(notes)


def _annotation_count(view: Any) -> int:
    return int(safe_get(view, "GetAnnotationCount", default=0) or 0)


def _multi_jog_count(view: Any) -> int:
    return int(safe_get(view, "GetMultiJogLeaderCount", default=0) or 0)


def _add_hole_callouts(
    file_path: str | None,
    view_name: str,
    edge_indices: list[int] | None,
    max_callouts: int,
) -> dict:
    """在指定視圖的邊線上加孔標註（AddHoleCallout2）。"""
    doc, resolved = _drawing_doc(file_path)
    drawing = _drawing_interface(doc)
    view = _view_by_name(doc, view_name)
    edges = _get_view_edges(view)
    if not edges:
        raise SWError(f"視圖 {view_name!r} 中沒有可標註的邊線")

    # 只挑圓形邊線（孔），沒有就退回全部
    circles = []
    for edge in edges:
        try:
            curve = edge.GetCurve()
            if curve is not None and curve.IsCircle():
                circles.append(edge)
        except Exception:  # noqa: BLE001
            continue
    candidates = circles or edges
    if edge_indices:
        candidates = [edges[i] for i in edge_indices if 0 <= i < len(edges)]
    targets = candidates[:max_callouts]

    created = 0
    warnings: list[str] = []
    for edge in targets:
        _clear_selection(doc)
        if not safe_call(view, "SelectEntity", edge, False, default=False):
            continue
        try:
            baseline = _annotation_count(view)
            callout = drawing.AddHoleCallout2(0.0, 0.0, 0.0)
            if callout is not None or _annotation_count(view) > baseline:
                created += 1
            else:
                warnings.append("AddHoleCallout2 未產生孔標註（註記數量未增加）")
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"AddHoleCallout2 失敗：{getattr(exc, 'args', ['?'])[0]}")

    return {
        "file_path": resolved["path"],
        "view": view_name,
        "circle_edges": len(circles),
        "candidates": len(candidates),
        "callouts_created": created,
        "warnings": warnings,
        "source": resolved["source"],
    }


def _insert_hole_table(
    file_path: str | None,
    view_name: str,
    origin: str,
    x: float,
    y: float,
    template: str,
    tag: str,
) -> dict:
    """在指定視圖插入孔表（IView::InsertHoleTable2）。

    SW 2024 實測：孔表必須先選取「原點頂點」與「孔的圓形邊線」，否則
    `InsertHoleTable3` 不產生任何表。這裡自動選第一個可見頂點當原點、
    所有可見圓形邊線當孔，再呼叫 `InsertHoleTable2`（已在真機驗證）。
    `IView` 沒有 `GetHoleTableCount`，因此以回傳的表格物件判定成功，
    並登記到 table_ops 讓 list_tables / export_table 找得到。
    """
    doc, resolved = _drawing_doc(file_path)
    view = _view_by_name(doc, view_name)
    if origin.lower() not in HOLE_TABLE_ORIGINS:
        raise SWError(
            f"不支援的 origin {origin!r}；可用：{', '.join(HOLE_TABLE_ORIGINS)}"
        )

    module = gen_module()
    bound_view = bind(view, module.IView)
    drawing = _drawing_interface(doc)
    drawing.ActivateView(view_name)
    _clear_selection(doc)

    edges = to_list(bound_view.GetVisibleEntities2(None, VIEW_ENTITY_EDGE))
    vertices = to_list(bound_view.GetVisibleEntities2(None, VIEW_ENTITY_VERTEX))
    circles = [edge for edge in edges if _is_circular_edge(edge)]
    if not vertices:
        raise SWError(f"視圖 {view_name!r} 沒有可當孔表原點的頂點")
    if not circles:
        raise SWError(f"視圖 {view_name!r} 沒有圓形邊線（孔）")

    selection = bind(bind(doc, module.IModelDoc2).SelectionManager, module.ISelectionMgr)

    def _select(entity: Any, append: bool) -> bool:
        data = bind(selection.CreateSelectData(), module.ISelectData)
        data.View = view
        data.Mark = 0
        return bool(bind(entity, module.IEntity).Select4(append, data))

    warnings: list[str] = []
    origin_selected = _select(vertices[0], False)
    holes_selected = sum(1 for edge in circles if _select(edge, True))
    if not origin_selected:
        warnings.append("無法選取孔表原點頂點")

    table = None
    try:
        table = bound_view.InsertHoleTable2(
            False,          # UseAnchorPoint
            float(x),
            float(y),
            1,              # AnchorType：swBOMConfigurationAnchor_TopLeft
            tag or "A",     # StartValue（第一個孔標籤）
            template or "",
        )
    except Exception as exc:  # noqa: BLE001
        warnings.append(f"InsertHoleTable2 失敗：{getattr(exc, 'args', ['?'])[0]}")

    created = table is not None
    if created:
        from tools.table_ops import _register

        _register(doc, view_name, table)
    elif not warnings:
        warnings.append(
            "InsertHoleTable2 未回傳孔表；SW 2024 實測同一視圖已有孔標註"
            "（add_hole_callouts）時不會建立孔表，請先插入孔表再加孔標註"
        )

    return {
        "file_path": resolved["path"],
        "view": view_name,
        "circle_edges": len(circles),
        "holes_selected": holes_selected,
        "origin_selected": origin_selected,
        "created": created,
        "registered": created,
        "warnings": warnings,
        "source": resolved["source"],
    }


def _is_circular_edge(edge: Any) -> bool:
    module = gen_module()
    try:
        curve = bind(bind(edge, module.IEdge).GetCurve(), module.ICurve)
        return bool(curve.IsCircle())
    except Exception:  # noqa: BLE001
        return False


def _add_revision_symbol(
    file_path: str | None,
    view_name: str,
    count: int,
    x: float,
    y: float,
    spacing: float,
) -> dict:
    """插入 N 個修訂符號（InsertRevisionSymbol，2 個 R8 座標）。"""
    doc, resolved = _drawing_doc(file_path)
    drawing = _drawing_interface(doc)
    view = _view_by_name(doc, view_name)
    before = _annotation_count(view)

    created = 0
    warnings: list[str] = []
    for index in range(max(1, int(count))):
        baseline = _annotation_count(view)
        try:
            drawing.InsertRevisionSymbol(float(x) + index * float(spacing), float(y))
            if _annotation_count(view) > baseline:
                created += 1
        except Exception as exc:  # noqa: BLE001
            warnings.append(
                f"InsertRevisionSymbol 失敗：{getattr(exc, 'args', ['?'])[0]}"
            )
            break

    return {
        "file_path": resolved["path"],
        "view": view_name,
        "requested": count,
        "created": created,
        "annotations_before": before,
        "annotations_after": _annotation_count(view),
        "warnings": warnings
        or (
            ["修訂符號未建立：InsertRevisionSymbol 在無修訂表／修訂版次設定時"
             "靜默失敗（回傳 None，GetAnnotationCount 未增加），"
             "需先在圖頁建立修訂表後再呼叫"]
            if created == 0
            else []
        ),
        "source": resolved["source"],
    }


def _add_note(
    file_path: str | None,
    text: str,
    x: float,
    y: float,
    z: float,
    angle: float,
    attach_to_edge: bool,
    view_name: str | None,
) -> dict:
    """插入文字註記（InsertNewNote2，11 參數）。"""
    doc, resolved = _drawing_doc(file_path)
    drawing = _drawing_interface(doc)
    warnings: list[str] = []

    attached = False
    if attach_to_edge and view_name:
        view = _view_by_name(doc, view_name)
        edges = _get_view_edges(view)
        if edges:
            _clear_selection(doc)
            attached = safe_call(view, "SelectEntity", edges[0], False, default=False)
            if not attached:
                warnings.append("無法選取邊線，改為插入無引線註記")
        else:
            warnings.append(f"視圖 {view_name!r} 沒有邊線，改為插入無引線註記")

    created = False
    positioned = False
    note_obj = None
    before = {id(v): _note_count(v) for v in _views(doc)}

    # CreateText2 直接以圖頁座標建立 INote，避免建立後 SetPosition 被拒絕。
    try:
        note_obj = drawing.CreateText2(
            str(text),
            float(x),
            float(y),
            float(z),
            0.0035,
            math.radians(float(angle)),
        )
        if note_obj is not None:
            created = True
            positioned = True
    except Exception as exc:  # noqa: BLE001
        warnings.append(f"CreateText2 失敗：{getattr(exc, 'args', ['?'])[0]}")

    # 退回 DrawingDoc 舊 API；成功時以視圖註記數變化判定。
    if not created:
        try:
            drawing.InsertNewNote2(
                str(text),
                "",
                bool(attached),
                False,
                0,
                0,
                float(angle),
                0,
                0,
                0,
                0,
            )
            created = any(_note_count(v) > before.get(id(v), 0) for v in _views(doc))
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"InsertNewNote2 失敗：{getattr(exc, 'args', ['?'])[0]}")
            try:
                drawing.InsertNewNote(str(text), True, False, False, 0, 0)
                created = any(_note_count(v) > before.get(id(v), 0) for v in _views(doc))
                warnings.append("已改用 InsertNewNote（6 參數版）")
            except Exception as exc2:  # noqa: BLE001
                warnings.append(
                    f"InsertNewNote 亦失敗：{getattr(exc2, 'args', ['?'])[0]}"
                )

    if not created and not warnings:
        warnings.append("註記未建立（GetNoteCount 未增加）")
    if created and not positioned:
        warnings.append("註記已建立，但無法設定指定座標")

    return {
        "file_path": resolved["path"],
        "text": text,
        "attached": attached,
        "position": [float(x), float(y), float(z)],
        "positioned": positioned,
        "created": created,
        "warnings": warnings,
        "source": resolved["source"],
    }


def _add_multi_jog_leader(
    file_path: str | None,
    view_name: str,
    points: list[list[float]],
) -> dict:
    """插入多段引線（InsertMultiJogLeader3，VARIANT + 2 個 I4）。"""
    doc, resolved = _drawing_doc(file_path)
    drawing = _drawing_interface(doc)
    view = _view_by_name(doc, view_name)
    edges = _get_view_edges(view)
    warnings: list[str] = []

    normalized = []
    for index, point in enumerate(points or []):
        if not isinstance(point, (list, tuple)) or len(point) not in (2, 3):
            raise SWError(f"points[{index}] 必須是 [x, y] 或 [x, y, z]")
        normalized.append([
            float(point[0]),
            float(point[1]),
            float(point[2]) if len(point) == 3 else 0.0,
        ])
    if len(normalized) < 2:
        raise SWError("多段引線至少需要 2 個點")

    attached = False
    if edges:
        _clear_selection(doc)
        attached = safe_call(view, "SelectEntity", edges[0], False, default=False)

    before = _multi_jog_count(view)
    created = False
    point_objects = _math_points(normalized)
    try:
        disp = drawing.InsertMultiJogLeader3(point_objects, 0, 0)
        after = _multi_jog_count(view)
        created = disp is not None or after > before
    except Exception as exc:  # noqa: BLE001
        warnings.append(f"InsertMultiJogLeader3 失敗：{getattr(exc, 'args', ['?'])[0]}")
        after = _multi_jog_count(view)

    if not created and not warnings:
        warnings.append("多段引線未建立（回傳 None 且多段引線數量未增加）")
    return {
        "file_path": resolved["path"],
        "view": view_name,
        "attached": attached,
        "points": normalized,
        "annotations_before": before,
        "annotations_after": after,
        "created": created,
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
    async def add_hole_callouts(
        file_path: str | None = None,
        view_name: str | None = None,
        edge_indices: list[int] | None = None,
        max_callouts: int = 20,
    ) -> str:
        """在視圖的圓形邊線（孔）上插入孔標註。

        Args:
            file_path: 工程圖路徑；省略則用作用中文件。
            view_name: 目標視圖名稱（必填）。
            edge_indices: 指定要標註的邊線索引；省略則自動選圓形邊線。
            max_callouts: 最多建立幾個孔標註。

        Returns:
            JSON 字串，含圓弧數、實際建立的孔標註數與警告。
        """
        if not view_name:
            raise ToolError("add_hole_callouts 需要 view_name")
        result = await _dispatch(
            _add_hole_callouts, file_path, view_name, edge_indices, max_callouts,
            timeout=120,
        )
        return json.dumps(result, ensure_ascii=False)

    @mcp.tool()
    async def insert_hole_table(
        file_path: str | None = None,
        view_name: str | None = None,
        origin: str = "view",
        x: float = 0.0,
        y: float = 0.0,
        template: str = "",
        tag: str = "A",
    ) -> str:
        """在視圖插入孔表。

        Args:
            file_path: 工程圖路徑；省略則用作用中文件。
            view_name: 目標視圖名稱（必填）。
            origin: 保留參數（view 或 sheet）；孔表原點固定取視圖第一個可見頂點。
            x, y: 表格位置（公尺）。
            template: 孔表範本路徑（可空）。
            tag: 第一個孔的標籤（StartValue）。

        Returns:
            JSON 字串，含選取的孔數、是否建立與警告。
        """
        if not view_name:
            raise ToolError("insert_hole_table 需要 view_name")
        result = await _dispatch(
            _insert_hole_table, file_path, view_name, origin, x, y, template, tag,
            timeout=120,
        )
        return json.dumps(result, ensure_ascii=False)

    @mcp.tool()
    async def add_revision_symbol(
        file_path: str | None = None,
        view_name: str | None = None,
        count: int = 1,
        x: float = 0.1,
        y: float = 0.1,
        spacing: float = 0.02,
    ) -> str:
        """插入修訂符號（三角形 + 修訂版次）。

        Args:
            file_path: 工程圖路徑；省略則用作用中文件。
            view_name: 目標視圖名稱（必填）。
            count: 要插入的符號數量。
            x, y: 第一個符號的位置（公尺）。
            spacing: 後續符號的間距（公尺）。

        Returns:
            JSON 字串，含實際建立數量與警告。
        """
        if not view_name:
            raise ToolError("add_revision_symbol 需要 view_name")
        result = await _dispatch(
            _add_revision_symbol, file_path, view_name, count, x, y, spacing,
            timeout=120,
        )
        return json.dumps(result, ensure_ascii=False)

    @mcp.tool()
    async def add_note(
        file_path: str | None = None,
        text: str = "",
        x: float = 0.1,
        y: float = 0.1,
        z: float = 0.0,
        angle: float = 0.0,
        attach_to_edge: bool = False,
        view_name: str | None = None,
    ) -> str:
        """插入文字註記，可選擇附加引線到視圖邊線。

        Args:
            file_path: 工程圖路徑；省略則用作用中文件。
            text: 註記文字。
            x, y, z: 插入位置（公尺）。
            angle: 文字角度（度）。
            attach_to_edge: True 時先選取邊線再加引線。
            view_name: attach_to_edge 為 True 時必填。

        Returns:
            JSON 字串，含是否附加、是否建立與警告。
        """
        if not text:
            raise ToolError("add_note 需要 text")
        result = await _dispatch(
            _add_note, file_path, text, x, y, z, angle, attach_to_edge, view_name,
            timeout=120,
        )
        return json.dumps(result, ensure_ascii=False)

    @mcp.tool()
    async def add_multi_jog_leader(
        file_path: str | None = None,
        view_name: str | None = None,
        points: list[list[float]] | None = None,
    ) -> str:
        """插入多段折線引線（無文字）。

        Args:
            file_path: 工程圖路徑；省略則用作用中文件。
            view_name: 目標視圖名稱（必填）。
            points: 引線折點清單，每點為 [x, y, z]（公尺）。

        Returns:
            JSON 字串，含是否建立與警告。
        """
        if not view_name:
            raise ToolError("add_multi_jog_leader 需要 view_name")
        result = await _dispatch(
            _add_multi_jog_leader, file_path, view_name, points, timeout=120
        )
        return json.dumps(result, ensure_ascii=False)
