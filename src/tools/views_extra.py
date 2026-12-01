"""Tier 2.6：輔助視圖、中斷視圖、裁剪視圖、局部剖視圖。

實測簽章（SW 2024 SP05，`pythoncom.LoadTypeLib` 探測）：
- `IDrawingDoc::CreateAuxiliaryViewAt2(R8 x, R8 y, R8 z, BOOL notAligned,
  BSTR label, BOOL showLabel, BOOL flip)` —— 需先選取參考邊線／面
- `IDrawingDoc::CreateSectionViewAt5(R8 x, R8 y, R8 z, BSTR label,
  I4 options, VARIANT excludedComponents, R8 sectionDepth)`
- `IDrawingDoc::CreateDetailViewAt4(R8 x, R8 y, R8 z, I4 style, R8 radius,
  R8 scale1, BSTR label, I4 labelPos, BOOL noOutline, BOOL noFill,
  BOOL useSheetScale, I4 detailCircleType)`
- `IDrawingDoc::InsertBreakHorizontal()` / `InsertBreakVertical()`（0 參數）
- `IDrawingDoc::BreakView()` —— 依已建立的兩條中斷線裁切
- `IView::Crop2(BOOL, BOOL, I4)` —— 裁剪視圖
- `IDrawingDoc::CreateBreakOutSection(R8 depth)` —— 需先選取封閉輪廓

坐標單位皆為公尺。`CreateAuxiliaryViewAt2` 與 `CreateBreakOutSection`
在 late binding 下常常回傳 `None` 卻成功，因此一律以「視圖數」或
「GetBreakOutSectionCount」變化來判定結果。
"""

from __future__ import annotations

import json
import logging
from typing import Any

from mcp.server.fastmcp import FastMCP

from errors import SWError, ToolError
from sw_binding import bind, feature_list, gen_module, select
from sw_connection import SWConnection
from sw_constants import SW_DOC_DRAWING
from sw_docs import resolve_document
from tools.query_common import safe_call, safe_get, safe_get_or_call, to_list

logger = logging.getLogger(__name__)


# swDetViewStyle_e
DETAIL_STYLES = {"circle": 0, "profile": 1}
# swDetCircleType_e
DETAIL_CIRCLE_TYPES = {"full": 0, "broken": 1}
# swBreakLineOrientation_e（SW 2024 swconst.tlb）
BREAK_ORIENTATIONS = {"horizontal": 1, "vertical": 2}
# swBreakLineStyle_e：2 = swBreakLine_ZigZag
BREAK_STYLE_ZIGZAG = 2


def _drawing_doc(file_path: str | None) -> tuple[Any, dict]:
    resolved = resolve_document(file_path)
    doc = resolved["doc"]
    if safe_get(doc, "GetType", default=None) != SW_DOC_DRAWING:
        raise SWError("此工具僅適用於工程圖（.slddrw）")
    return doc, resolved


def _drawing_interface(doc: Any) -> Any:
    module = gen_module()
    return bind(doc, module.IDrawingDoc)


def _view_interface(view: Any) -> Any:
    module = gen_module()
    return bind(view, module.IView)


def _default_profile(view: Any) -> list[list[float]]:
    """依視圖外框建立稍微內縮的矩形封閉輪廓。"""
    outline = to_list(safe_get(view, "GetOutline", default=None))
    if len(outline) != 4:
        outline = to_list(safe_call(view, "GetOutline", default=None))
    if len(outline) != 4:
        raise SWError("無法取得視圖外框；請提供 profile_points")
    xmin, ymin, xmax, ymax = [float(value) for value in outline]
    inset_x = max((xmax - xmin) * 0.1, 0.001)
    inset_y = max((ymax - ymin) * 0.1, 0.001)
    return [
        [xmin + inset_x, ymin + inset_y, 0.0],
        [xmax - inset_x, ymin + inset_y, 0.0],
        [xmax - inset_x, ymax - inset_y, 0.0],
        [xmin + inset_x, ymax - inset_y, 0.0],
    ]


def _normalize_profile(points: list[list[float]]) -> list[list[float]]:
    normalized: list[list[float]] = []
    for index, point in enumerate(points):
        if not isinstance(point, (list, tuple)) or len(point) not in (2, 3):
            raise SWError(f"profile_points[{index}] 必須是 [x, y] 或 [x, y, z]")
        normalized.append([
            float(point[0]),
            float(point[1]),
            float(point[2]) if len(point) == 3 else 0.0,
        ])
    if len(normalized) < 3:
        raise SWError("封閉輪廓至少需要 3 個點")
    return normalized


def _create_closed_profile(
    doc: Any,
    drawing: Any,
    view_name: str,
    points: list[list[float]],
) -> dict:
    """在指定工程圖視圖建立封閉草圖，結束後選取新草圖或其線段。"""
    if not drawing.ActivateView(view_name):
        raise SWError(f"無法啟用視圖 {view_name!r}")

    module = gen_module()
    model = bind(doc, module.IModelDoc2)
    manager = bind(model.SketchManager, module.ISketchManager)
    profile = _normalize_profile(points)
    before_ids = {id(getattr(item, "_oleobj_", item)) for item in feature_list(doc)}
    opened = False
    active_sketch = None
    created_segments: list[Any] = []
    try:
        manager.InsertSketch(True)
        opened = True
        active_sketch = manager.ActiveSketch
        if active_sketch is None:
            raise SWError("無法在工程圖視圖開啟草圖")
        for index, start in enumerate(profile):
            end = profile[(index + 1) % len(profile)]
            segment = manager.CreateLine(
                start[0], start[1], start[2], end[0], end[1], end[2]
            )
            if segment is not None:
                created_segments.append(segment)
        if len(created_segments) != len(profile):
            raise SWError(
                f"封閉輪廓只建立 {len(created_segments)}/{len(profile)} 條線"
            )
    finally:
        if opened:
            try:
                manager.InsertSketch(True)
            except Exception:  # noqa: BLE001
                logger.warning("關閉工程圖輪廓草圖失敗", exc_info=True)

    selected = False
    feature = None
    for candidate in reversed(feature_list(doc)):
        key = id(getattr(candidate, "_oleobj_", candidate))
        try:
            type_name = str(candidate.GetTypeName2() or "")
        except Exception:  # noqa: BLE001
            type_name = ""
        if key not in before_ids and ("Profile" in type_name or "Sketch" in type_name):
            feature = candidate
            try:
                selected = bool(candidate.Select2(False, 0))
            except Exception:  # noqa: BLE001
                selected = False
            break

    # 工程圖草圖有時不出現在一般 feature_list；改選完整封閉線段陣列。
    if not selected:
        clear_ok = False
        try:
            clear_ok = bool(model.ClearSelection2(True))
        except Exception:  # noqa: BLE001
            pass
        selected_count = 0
        for index, segment in enumerate(created_segments):
            if select(segment, append=index > 0):
                selected_count += 1
        selected = selected_count == len(created_segments)
    if not selected:
        raise SWError("輪廓已建立，但無法選取新草圖或封閉線段")
    return {
        "points": profile,
        "segments": len(created_segments),
        "feature": feature,
        "selected": selected,
    }


def _sheet(doc: Any, sheet_name: str | None = None) -> Any:
    """取得圖頁。

    實測 `IDrawingDoc::GetCurrentSheet` 在 SW 2024 late binding 下回傳
    `None`，因此一律改用 `GetSheetNames` + `Sheet(name)`。
    """
    if not sheet_name:
        names = to_list(safe_get(doc, "GetSheetNames", default=None))
        if not names:
            raise SWError("工程圖中沒有圖頁")
        sheet_name = names[0]
    sheet = safe_call(doc, "Sheet", sheet_name, default=None)
    if sheet is None:
        raise SWError(f"找不到圖頁 {sheet_name!r}")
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


def _view_names(sheet: Any) -> list[str]:
    return [safe_get(v, "Name", default="?") for v in _views(sheet)]


def _sheet_name(sheet: Any) -> str | None:
    """取得圖頁名稱。

    實測 SW 2024：`ISheet::GetName` 是**屬性**（讀出字串），
    `ISheet::Name` 則完全讀不到，因此用 `safe_get_or_call` 兩種都試。
    """
    return safe_get_or_call(sheet, "GetName", default=None) or safe_get(
        sheet, "Name", default=None
    )


def _clear_selection(doc: Any) -> None:
    """清空選取。`ClearSelection2(BOOL)` 在 IModelDoc2 上，
    `ISelectionMgr` 只有 `DeSelect`，兩者都試。"""
    for method, args in (("ClearSelection2", (True,)), ("ClearSelection", ())):
        try:
            getattr(doc, method)(*args)
            return
        except Exception:  # noqa: BLE001
            continue
    mgr = safe_get(doc, "SelectionManager", default=None)
    if mgr is not None:
        try:
            mgr.DeSelect2(0, 0)
        except Exception:  # noqa: BLE001
            pass


def _select_by_id(doc: Any, name: str, type_name: str) -> bool:
    ext = safe_get(doc, "Extension", default=None)
    if ext is None:
        return False
    try:
        return bool(
            safe_call(
                ext,
                "SelectByID2",
                name,
                type_name,
                0.0,
                0.0,
                0.0,
                False,
                0,
                None,
                0,
                default=False,
            )
        )
    except Exception:  # noqa: BLE001
        return False


def _create_auxiliary_view(
    file_path: str | None,
    reference_view: str | None,
    edge_index: int,
    x: float,
    y: float,
    z: float,
    label: str,
    flip: bool,
    edge_count: int = 3,
) -> dict:
    doc, resolved = _drawing_doc(file_path)
    sheet = _sheet(doc)
    warnings: list[str] = []
    before = len(_views(sheet))

    target = None
    if reference_view:
        target = _view_by_name(sheet, reference_view)

    _clear_selection(doc)
    selected = False
    selected_count = 0
    if target is not None:
        # IView::GetEdges 是屬性（不是方法），先讀屬性再退回呼叫
        edges = to_list(safe_get(target, "GetEdges", default=None))
        if not edges:
            edges = to_list(safe_call(target, "GetEdges", default=None))
        if not edges:
            from tools.annotation import _get_view_edges  # 較可靠的取邊線方式

            edges = _get_view_edges(target)
        if 0 <= edge_index < len(edges):
            # 實測：只選 1 條邊線時 CreateAuxiliaryViewAt2 會靜默失敗；
            # 選取多條（預設 3 條）才能建立成功。
            wanted = max(1, int(edge_count or 1))
            for offset in range(wanted):
                idx = (edge_index + offset) % len(edges)
                if safe_call(target, "SelectEntity", edges[idx], offset > 0, default=False):
                    selected_count += 1
            selected = selected_count > 0
        else:
            warnings.append(
                f"參考視圖 {reference_view!r} 只有 {len(edges)} 條邊線，"
                f"edge_index {edge_index} 超出範圍"
            )
    else:
        warnings.append("未指定 reference_view，將以目前選取項目建立輔助視圖")

    view = None
    try:
        view = doc.CreateAuxiliaryViewAt2(
            float(x), float(y), float(z), False, label or "", True, bool(flip)
        )
    except Exception as exc:  # noqa: BLE001
        warnings.append(
            f"CreateAuxiliaryViewAt2 失敗：{getattr(exc, 'args', ['?'])[0]}"
        )

    # sheet.GetViews 是建立當下的快照，需重新呼叫 Sheet() 才能看到新視圖
    sheet = _sheet(doc)
    after = len(_views(sheet))
    created = after > before
    new_views = [n for n in _view_names(sheet)]
    if not created:
        warnings.append(
            "輔助視圖未建立（視圖數未增加）；此 API 需要事前選取到參考邊線"
        )
    return {
        "file_path": resolved["path"],
        "reference_view": reference_view,
        "edge_index": edge_index,
        "edges_selected": selected_count,
        "edge_selected": selected,
        "label": label,
        "new_view": safe_get(view, "Name", default=None) if view is not None else None,
        "views_before": before,
        "views_after": after,
        "created": created,
        "views": new_views,
        "warnings": warnings,
        "source": resolved["source"],
    }


def _create_break_view(
    file_path: str | None,
    direction: str,
    horizontal_positions: list[float],
    vertical_positions: list[float],
    view_name: str | None = None,
) -> dict:
    """在視圖上插入一組中斷線並建立中斷視圖。

    SW 2024 實測：`IDrawingDoc::InsertBreakHorizontal/Vertical` 不產生中斷線；
    要用 `IView::InsertBreak(Orientation, Position1, Position2, Style)`，
    而且兩個位置是**相對視圖中心**的圖紙座標（公尺），不是圖紙絕對座標。
    本工具的輸入仍是圖紙絕對座標，這裡換算成相對值。
    """
    doc, resolved = _drawing_doc(file_path)
    drawing = _drawing_interface(doc)
    sheet = _sheet(doc)
    warnings: list[str] = []

    axis = direction.lower()
    if axis not in ("horizontal", "vertical"):
        raise SWError(f"direction 必須是 horizontal 或 vertical，收到 {direction!r}")

    positions = horizontal_positions if axis == "horizontal" else vertical_positions
    if len(positions) != 2:
        raise SWError(f"{axis} 中斷需要兩個位置值，收到 {len(positions)} 個")
    pos1, pos2 = sorted(float(value) for value in positions)
    if pos1 == pos2:
        raise SWError("兩個中斷位置不可相同")

    target = _view_by_name(sheet, view_name) if view_name else (_views(sheet)[0] if _views(sheet) else None)
    if target is None:
        raise SWError("工程圖中沒有可建立中斷的視圖")
    target_name = str(safe_get(target, "Name", default="") or "")
    if not target_name or not drawing.ActivateView(target_name):
        raise SWError(f"無法啟用視圖 {target_name or view_name!r}")
    _clear_selection(doc)
    _select_by_id(doc, target_name, "DRAWINGVIEW")

    bound_view = _view_interface(target)
    center = list(bound_view.Position)
    # 水平中斷線沿 Y 定位，垂直中斷線沿 X 定位
    origin = float(center[1] if axis == "horizontal" else center[0])
    outline = list(bound_view.GetOutline() or [])
    if len(outline) >= 4:
        low, high = (outline[1], outline[3]) if axis == "horizontal" else (outline[0], outline[2])
        if not (low < pos1 < high and low < pos2 < high):
            warnings.append(
                f"中斷位置 {[pos1, pos2]} 不在視圖外框 {[low, high]} 內，可能不會建立中斷"
            )

    before_lines = to_list(bound_view.GetBreakLines())
    orientation = BREAK_ORIENTATIONS[axis]
    try:
        bound_view.InsertBreak(orientation, pos1 - origin, pos2 - origin, BREAK_STYLE_ZIGZAG)
    except Exception as exc:  # noqa: BLE001
        raise SWError(
            f"插入{axis}中斷線失敗：{getattr(exc, 'args', ['?'])[0]}"
        ) from exc

    try:
        model = bind(doc, gen_module().IModelDoc2)
        model.EditRebuild3()
    except Exception:  # noqa: BLE001
        logger.debug("中斷後重建失敗", exc_info=True)

    after_lines = to_list(bound_view.GetBreakLines())
    broken = len(after_lines) > len(before_lines)
    if not broken and not warnings:
        warnings.append("中斷視圖未建立（中斷線數量未增加）")
    return {
        "file_path": resolved["path"],
        "view": target_name,
        "direction": axis,
        "requested_positions": [pos1, pos2],
        "view_relative_positions": [pos1 - origin, pos2 - origin],
        "break_lines_before": len(before_lines),
        "break_lines_after": len(after_lines),
        "outline_before": outline,
        "outline_after": list(bound_view.GetOutline() or []),
        "positioned": broken,
        "view_broken": broken,
        "warnings": warnings,
        "source": resolved["source"],
    }


def _crop_view(
    file_path: str | None,
    view_name: str,
    crop_type: int = 0,
    use_outline: bool = True,
    profile_points: list[list[float]] | None = None,
) -> dict:
    doc, resolved = _drawing_doc(file_path)
    drawing = _drawing_interface(doc)
    sheet = _sheet(doc)
    view = _view_by_name(sheet, view_name)

    intensity = int(crop_type)
    if intensity < 0 or intensity > 5:
        raise SWError("crop_type（ShapeIntensity）必須介於 0 到 5")
    points = profile_points or _default_profile(view)
    profile = _create_closed_profile(doc, drawing, view_name, points)

    warnings: list[str] = []
    cropped = False
    try:
        bound_view = _view_interface(view)
        # Crop2(JaggedOutline, NoOutline, ShapeIntensity)
        result = bound_view.Crop2(False, not bool(use_outline), intensity)
        cropped = bool(result)
    except Exception as exc:  # noqa: BLE001
        warnings.append(f"Crop2 失敗：{getattr(exc, 'args', ['?'])[0]}")

    if not cropped and not warnings:
        warnings.append("Crop2 未回傳成功；已建立並選取封閉輪廓，但視圖未裁剪")
    return {
        "file_path": resolved["path"],
        "view": view_name,
        "cropped": cropped,
        "shape_intensity": intensity,
        "show_outline": bool(use_outline),
        "profile_points": profile["points"],
        "profile_segments": profile["segments"],
        "warnings": warnings,
        "source": resolved["source"],
    }


def _create_break_out_section(
    file_path: str | None,
    view_name: str,
    depth: float,
    profile_points: list[list[float]] | None = None,
) -> dict:
    doc, resolved = _drawing_doc(file_path)
    drawing = _drawing_interface(doc)
    sheet = _sheet(doc)
    view = _view_by_name(sheet, view_name)

    if float(depth) <= 0:
        raise SWError("局部剖視深度必須大於 0")
    before = int(safe_get(view, "GetBreakOutSectionCount", default=0) or 0)
    points = profile_points or _default_profile(view)
    profile = _create_closed_profile(doc, drawing, view_name, points)

    warnings: list[str] = []
    created = False
    try:
        result = drawing.CreateBreakOutSection(float(depth))
        created = bool(result) or (
            int(safe_get(view, "GetBreakOutSectionCount", default=0) or 0) > before
        )
    except Exception as exc:  # noqa: BLE001
        warnings.append(f"CreateBreakOutSection 失敗：{getattr(exc, 'args', ['?'])[0]}")

    after = int(safe_get(view, "GetBreakOutSectionCount", default=0) or 0)
    if not created and not warnings:
        warnings.append("局部剖視圖未建立（GetBreakOutSectionCount 未增加）")
    return {
        "file_path": resolved["path"],
        "view": view_name,
        "depth": float(depth),
        "profile_points": profile["points"],
        "profile_segments": profile["segments"],
        "sections_before": before,
        "sections_after": after,
        "created": created,
        "warnings": warnings,
        "source": resolved["source"],
    }


def _list_views_detail(file_path: str | None, sheet_name: str | None = None) -> dict:
    doc, resolved = _drawing_doc(file_path)
    sheet = _sheet(doc, sheet_name)
    items = []
    for view in _views(sheet):
        items.append(
            {
                "name": safe_get(view, "Name", default=None),
                "type": safe_get(view, "Type", default=None),
                "scale": safe_get(view, "ScaleRatio", default=None),
                "referenced_model": safe_get(view, "GetReferencedModelName", default=None),
                "break_out_sections": safe_get(
                    view, "GetBreakOutSectionCount", default=None
                ),
                "annotations": safe_get(view, "GetAnnotationCount", default=None),
                "display_mode": safe_get(view, "DisplayMode", default=None),
            }
        )
    return {
        "file_path": resolved["path"],
        "sheet": _sheet_name(sheet),
        "view_count": len(items),
        "views": items,
        "source": resolved["source"],
    }


def register_tools(mcp: FastMCP, sw: SWConnection) -> None:
    async def _dispatch(func, *args, timeout: float | None = None, **kwargs):
        try:
            return await sw.execute(func, *args, timeout=timeout, **kwargs)
        except SWError as exc:
            raise ToolError(str(exc)) from exc

    @mcp.tool()
    async def list_views_detail(
        file_path: str | None = None, sheet_name: str | None = None
    ) -> str:
        """列出圖頁上所有視圖的詳細資訊（類型、比例、來源模型、剖視數量）。

        Args:
            file_path: 工程圖路徑；省略則用作用中文件。
            sheet_name: 圖頁名稱；省略則用作用中圖頁。

        Returns:
            JSON 字串，含每個視圖的名稱、類型、比例與註記數。
        """
        result = await _dispatch(_list_views_detail, file_path, sheet_name, timeout=120)
        return json.dumps(result, ensure_ascii=False)

    @mcp.tool()
    async def create_auxiliary_view(
        file_path: str | None = None,
        reference_view: str | None = None,
        edge_index: int = 0,
        x: float = 0.3,
        y: float = 0.3,
        z: float = 0.0,
        label: str = "",
        flip: bool = False,
        edge_count: int = 3,
    ) -> str:
        """建立輔助視圖（沿參考邊線方向投影）。

        需指定參考視圖與其邊線索引；邊線索引可用 add_center_lines_and_marks
        回報的 circle_edges 或 annotation 工具的邊線清單取得。

        Args:
            file_path: 工程圖路徑；省略則用作用中文件。
            reference_view: 參考視圖名稱。
            edge_index: 參考邊線索引。
            x: 新視圖位置 X（公尺）。
            y: 新視圖位置 Y（公尺）。
            z: Z 座標，通常為 0。
            label: 視圖標籤，留空自動命名。
            flip: 是否反向投影。
            edge_count: 要選取的參考邊線數；實測需多於 1 條才會成功。

        Returns:
            JSON 字串，含視圖數變化、是否建立成功與警告。
        """
        result = await _dispatch(
            _create_auxiliary_view,
            file_path,
            reference_view,
            edge_index,
            x,
            y,
            z,
            label,
            flip,
            edge_count,
            timeout=180,
        )
        return json.dumps(result, ensure_ascii=False)

    @mcp.tool()
    async def create_break_view(
        file_path: str | None = None,
        view_name: str | None = None,
        direction: str = "horizontal",
        horizontal_positions: list[float] | None = None,
        vertical_positions: list[float] | None = None,
    ) -> str:
        """以中斷線裁切視圖（中斷視圖）。

        Args:
            file_path: 工程圖路徑；省略則用作用中文件。
            view_name: 要建立中斷的視圖；省略則使用第一個模型視圖。
            direction: horizontal 或 vertical。
            horizontal_positions: 兩條水平中斷線的 Y 位置（公尺，圖紙絕對座標，
                需在視圖外框內；兩線之間的區段會被移除）。
            vertical_positions: 兩條垂直中斷線的 X 位置（公尺，圖紙絕對座標，
                需在視圖外框內）。

        Returns:
            JSON 字串，含插入的中斷線數、是否裁切成功與警告。
        """
        result = await _dispatch(
            _create_break_view,
            file_path,
            direction,
            horizontal_positions or [],
            vertical_positions or [],
            view_name,
            timeout=180,
        )
        return json.dumps(result, ensure_ascii=False)

    @mcp.tool()
    async def crop_view(
        file_path: str | None = None,
        view_name: str = "",
        crop_type: int = 0,
        use_outline: bool = True,
        profile_points: list[list[float]] | None = None,
    ) -> str:
        """裁剪既有視圖。

        Args:
            file_path: 工程圖路徑；省略則用作用中文件。
            view_name: 要裁剪的視圖名稱。
            crop_type: 鋸齒輪廓強度（0 到 5）。
            use_outline: 是否顯示裁切輪廓。
            profile_points: 封閉輪廓點（公尺）；省略時依視圖外框自動內縮建立。

        Returns:
            JSON 字串，含是否裁剪成功與警告。
        """
        if not view_name:
            raise ToolError("crop_view 需要 view_name")
        result = await _dispatch(
            _crop_view,
            file_path,
            view_name,
            crop_type,
            use_outline,
            profile_points,
            timeout=120,
        )
        return json.dumps(result, ensure_ascii=False)

    @mcp.tool()
    async def create_break_out_section(
        file_path: str | None = None,
        view_name: str = "",
        depth: float = 0.02,
        profile_points: list[list[float]] | None = None,
    ) -> str:
        """在視圖上建立局部剖視圖。

        工具會在指定視圖建立並選取封閉草圖輪廓，再建立局部剖視。

        Args:
            file_path: 工程圖路徑；省略則用作用中文件。
            view_name: 目標視圖名稱。
            depth: 剖切深度（公尺）。
            profile_points: 封閉輪廓點清單；省略時依視圖外框自動內縮建立。

        Returns:
            JSON 字串，含剖視數量變化、是否建立成功與警告。
        """
        if not view_name:
            raise ToolError("create_break_out_section 需要 view_name")
        result = await _dispatch(
            _create_break_out_section,
            file_path,
            view_name,
            depth,
            profile_points,
            timeout=180,
        )
        return json.dumps(result, ensure_ascii=False)
