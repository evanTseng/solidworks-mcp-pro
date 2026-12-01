"""Tier 3.1：草圖 — 建立、繪製基本圖元、結束草圖。

建模流程是「先開草圖 → 畫輪廓 → 關草圖」，SolidWorks 的草圖 API 是**有狀態**的：

- `ISketchManager::InsertSketch(True)` 是切換鍵：不在草圖中→進入，已在草圖中→結束
- `ISketchManager::ActiveSketch` 只在草圖開著時有效
- 建立圖元的座標單位是**公尺**；本工具對外一律用公釐，內部換算
- 草圖開著時不能建立特徵；結束草圖後才能 `FeatureExtrusion3` 等

實測（SW 2024 SP5）：

- `CreateCornerRectangle(x1,y1,z1,x2,y2,z2)` 的 z 參數要傳 `0.0`，傳 `None` 會拋 TypeError
- `CreateCenterLine` 回傳 `ISketchSegment`，其 `Select4(Append, Data)` 只吃 2 個參數
- 同一張草圖可以混合多個圖元
"""

from __future__ import annotations

import json
import logging
from typing import Any

from mcp.server.fastmcp import FastMCP

from errors import SWError, ToolError
from sw_binding import bind, feature_list, gen_module, select
from sw_connection import SWConnection
from sw_docs import resolve_document
from tools.model_common import (
    MM,
    clear_selection,
    edges as model_edges,
    model_doc,
    require_part,
    select_plane,
    sketch_manager,
)
from tools.query_common import rnd, to_list

logger = logging.getLogger(__name__)

#: 草圖相關操作在大型零件上可能較慢
SKETCH_TIMEOUT = 90


def _sketch_state(doc: Any) -> dict:
    """回傳目前草圖狀態（名稱、圖元數）。草圖未開啟時 `active` 為 False。

    實測重點（SW 2024 SP5）：

    - `ISketchManager` **沒有** `GetSketchSegmentCount`，圖元數要問 `ISketch`
    - `ISketch` **沒有** `Name` 屬性；名稱只在草圖結束後的 `IFeature::Name`
    - 圖元數用 `GetLineCount` + `GetArcCount` 等加總（草圖關閉後仍可讀）
    """
    manager = sketch_manager(doc)
    state: dict = {"active": False, "name": None, "segment_count": 0}
    try:
        active = manager.ActiveSketch
    except Exception:  # noqa: BLE001
        active = None
    if active is None:
        return state
    state["active"] = True
    state["segment_count"] = _segment_count(active)
    return state


def _segment_count(sketch: Any) -> int:
    """加總草圖中的圖元數量（線、弧、橢圓、不規則曲線、點）。"""
    try:
        bound = bind(sketch, gen_module().ISketch)
    except Exception:  # noqa: BLE001
        bound = sketch
    total = 0
    for member in (
        "GetLineCount",
        "GetArcCount",
        "GetEllipseCount",
        "GetParabolaCount",
        "GetSplineCount",
        "GetSketchPointsCount",
    ):
        try:
            total += int(getattr(bound, member)())
        except Exception:  # noqa: BLE001
            continue
    return total


def _last_sketch_feature(doc: Any) -> Any:
    """回傳特徵樹中最後一個草圖特徵（`ProfileFeature`）。"""
    sketches = _sketches(doc)
    return sketches[-1] if sketches else None


def _sketches(doc: Any) -> list[Any]:
    """回傳文件中的草圖特徵（`ProfileFeature`）。"""
    return [
        feature
        for feature in feature_list(doc)
        if (feature.GetTypeName2() or "") == "ProfileFeature"
    ]


def _ensure_open(doc: Any, plane: str | None) -> dict:
    """確保草圖是開啟的。

    已在草圖中時沿用目前的草圖（可用於分段繪製）；否則在指定基準面開新草圖。
    """
    manager = sketch_manager(doc)
    state = _sketch_state(doc)
    if state["active"]:
        return {"created": False, "state": state, "plane": None}
    if plane is None:
        raise SWError("目前沒有開啟的草圖；請指定基準面（plane）以建立新草圖")
    plane_feature = select_plane(doc, plane)
    # InsertSketch 成功時回傳 None（不是 False）；以 ActiveSketch 判定
    manager.InsertSketch(True)
    state = _sketch_state(doc)
    if not state["active"]:
        raise SWError(
            "InsertSketch 後仍不在草圖模式中；"
            "通常是基準面未被選取（請確認 plane 名稱）"
        )
    return {
        "created": True,
        "state": state,
        "plane": _safe_name(plane_feature),
    }


def _safe_name(obj: Any) -> str | None:
    try:
        return str(obj.Name)
    except Exception:  # noqa: BLE001
        return None


def _finish(doc: Any) -> dict:
    """結束草圖並回傳草圖特徵資訊（名稱取自 `IFeature::Name`）。"""
    manager = sketch_manager(doc)
    before = _sketch_state(doc)
    if not before["active"]:
        raise SWError("目前沒有開啟的草圖")
    manager.InsertSketch(True)
    after = _sketch_state(doc)
    if after["active"]:
        logger.debug("InsertSketch 後仍為 active，重試一次")
        manager.InsertSketch(True)
        after = _sketch_state(doc)
    feature = _last_sketch_feature(doc)
    name = None
    if feature is not None:
        try:
            name = str(feature.Name)
        except Exception:  # noqa: BLE001
            name = None
    return {
        "name": name,
        "segment_count": before["segment_count"],
        "closed": not after["active"],
    }


def _draw(
    file_path: str | None,
    plane: str | None,
    rectangles: list[list[float]] | None,
    lines: list[list[float]] | None,
    circles: list[list[float]] | None,
    centerlines: list[list[float]] | None,
    polygon: list[list[float]] | None,
    finish: bool,
) -> dict:
    resolved = resolve_document(file_path)
    doc = resolved["doc"]
    require_part(doc)
    model = model_doc(doc)

    # 草圖開著時不能被別的操作打斷；先清掉殘留選取
    clear_selection(doc)
    opened = _ensure_open(doc, plane)
    manager = sketch_manager(doc)
    model.ClearSelection2(True)

    created: list[dict] = []
    warnings: list[str] = []

    for item in rectangles or []:
        if len(item) != 4:
            raise SWError(f"矩形的座標需為 4 個數（x1,y1,x2,y2），收到 {item!r}")
        x1, y1, x2, y2 = (float(v) * MM for v in item)
        segment = manager.CreateCornerRectangle(x1, y1, 0.0, x2, y2, 0.0)
        created.append(_segment_record("rectangle", segment, item))

    for item in lines or []:
        if len(item) != 4:
            raise SWError(f"線段的座標需為 4 個數（x1,y1,x2,y2），收到 {item!r}")
        x1, y1, x2, y2 = (float(v) * MM for v in item)
        segment = manager.CreateLine(x1, y1, 0.0, x2, y2, 0.0)
        created.append(_segment_record("line", segment, item))

    for item in circles or []:
        if len(item) not in (3, 5):
            raise SWError(
                f"圓需為 3 個數（cx,cy,r）或 5 個數（cx,cy,r,normal_dx,normal_dy），"
                f"收到 {item!r}"
            )
        cx, cy = float(item[0]) * MM, float(item[1]) * MM
        radius = float(item[2]) * MM
        if radius <= 0:
            raise SWError(f"圓半徑必須為正數，收到 {item[2]!r}")
        if len(item) == 5:
            segment = manager.CreateCircle(cx, cy, 0.0, float(item[3]), float(item[4]), 0.0, radius)
        else:
            segment = manager.CreateCircleByRadius(cx, cy, 0.0, radius)
        created.append(_segment_record("circle", segment, item))

    for item in centerlines or []:
        if len(item) != 4:
            raise SWError(f"中心線的座標需為 4 個數（x1,y1,x2,y2），收到 {item!r}")
        x1, y1, x2, y2 = (float(v) * MM for v in item)
        segment = manager.CreateCenterLine(x1, y1, 0.0, x2, y2, 0.0)
        created.append(_segment_record("centerline", segment, item))

    if polygon:
        if len(polygon) < 3:
            raise SWError(f"多邊形至少需要 3 個點，收到 {len(polygon)} 個")
        points = [(_coord(pair, 0) * MM, _coord(pair, 1) * MM) for pair in polygon]
        # 依序連成閉合輪廓
        for index, (px, py) in enumerate(points):
            nx, ny = points[(index + 1) % len(points)]
            segment = manager.CreateLine(px, py, 0.0, nx, ny, 0.0)
            created.append(_segment_record("polygon_edge", segment, [px, py, nx, ny]))

    failures = [item for item in created if not item["created"]]
    if failures:
        warnings.append(f"{len(failures)} 個圖元建立失敗")

    state = _sketch_state(doc)
    result: dict = {
        "file_path": resolved["path"],
        "source": resolved["source"],
        "sketch_opened": opened["created"],
        "sketch_name": None,
        "plane": opened["plane"],
        "created": created,
        "segment_count": state["segment_count"],
        "warnings": warnings,
    }

    if finish:
        sketch_info = _finish(doc)
        result["sketch"] = sketch_info
        result["sketch_name"] = sketch_info["name"]
        # 結束後圖元數以草圖特徵為準（草圖關閉後 GetLineCount 仍可讀）
        result["segment_count"] = sketch_info["segment_count"]
        result["finished"] = True
    else:
        result["finished"] = False
        result["hint"] = "草圖仍在編輯中；完成後呼叫 finish_sketch 才能建立特徵"

    return result


def _coord(pair: Any, index: int) -> float:
    try:
        return float(pair[index])
    except (IndexError, TypeError, ValueError) as exc:
        raise SWError(f"座標點格式錯誤: {pair!r}") from exc


def _segment_record(kind: str, segment: Any, source: Any) -> dict:
    """把 `CreateXxx` 的回傳值轉成可讀紀錄。"""
    # CreateCornerRectangle 回傳 4 個 segment 的 tuple，其餘回傳單一 ISketchSegment
    items = segment if isinstance(segment, (tuple, list)) else (segment,)
    record = {
        "type": kind,
        "created": all(item is not None for item in items) if items else False,
        "input": source,
    }
    if len(items) > 1:
        record["segment_total"] = len(items)
    first = items[0] if items else None
    if first is None:
        return record
    try:
        record["segment_id"] = int(first.GetID())
    except Exception:  # noqa: BLE001
        pass
    return record


def _finish_sketch(file_path: str | None) -> dict:
    resolved = resolve_document(file_path)
    doc = resolved["doc"]
    require_part(doc)
    sketch = _finish(doc)
    return {
        "file_path": resolved["path"],
        "source": resolved["source"],
        "sketch": sketch,
        "finished": True,
    }


def _create_sketch(file_path: str | None, plane: str | None) -> dict:
    """只開草圖（不畫東西），可用於分段流程。"""
    resolved = resolve_document(file_path)
    doc = resolved["doc"]
    require_part(doc)
    if plane is None:
        raise SWError("create_sketch 需要指定基準面（plane）")
    clear_selection(doc)
    opened = _ensure_open(doc, plane)
    state = _sketch_state(doc)
    return {
        "file_path": resolved["path"],
        "source": resolved["source"],
        "sketch_opened": opened["created"],
        "sketch_name": state["name"],
        "plane": opened["plane"],
    }


def _sketch_list(file_path: str | None) -> dict:
    resolved = resolve_document(file_path)
    doc = resolved["doc"]
    require_part(doc)
    sketches = []
    for feature in _sketches(doc):
        record = {"name": _safe_name(feature)}
        try:
            record["suppressed"] = bool(feature.IsSuppressed)
        except Exception:  # noqa: BLE001
            pass
        sketches.append(record)
    state = _sketch_state(doc)
    return {
        "file_path": resolved["path"],
        "source": resolved["source"],
        "count": len(sketches),
        "sketches": sketches,
        "active_sketch": state["name"],
        "in_sketch": state["active"],
    }


def _active_sketch_data(doc: Any) -> tuple[Any, Any, list[Any]]:
    manager = sketch_manager(doc)
    active = manager.ActiveSketch
    if active is None:
        raise SWError("目前沒有正在編輯的草圖；請先呼叫 create_sketch")
    sketch = bind(active, gen_module().ISketch)
    segments = [bind(item, gen_module().ISketchSegment) for item in to_list(sketch.GetSketchSegments())]
    return manager, sketch, segments


def _select_sketch_segments(doc: Any, segments: list[Any], indices: list[int]) -> list[int]:
    if not indices:
        raise SWError("需要指定至少一個草圖圖元索引（segment_indices）")
    selected: list[int] = []
    clear_selection(doc)
    for offset, raw_index in enumerate(indices):
        index = int(raw_index)
        if index < 0 or index >= len(segments):
            raise SWError(f"草圖圖元索引 {index} 超出範圍（共 {len(segments)} 個）")
        if not select(segments[index], append=offset > 0):
            raise SWError(f"無法選取草圖圖元 {index}")
        selected.append(index)
    return selected


def _prepare_sketch(file_path: str | None) -> tuple[dict, Any, Any, list[Any]]:
    resolved = resolve_document(file_path)
    doc = resolved["doc"]
    require_part(doc)
    manager, _sketch, segments = _active_sketch_data(doc)
    return resolved, doc, manager, segments


#: `swSketchTrimChoice_e`（SW 2024 swconst.tlb）
SKETCH_TRIM_CLOSEST = 0
SKETCH_TRIM_ENTITY_POINT = 3


def _segment_lengths(segments: list[Any]) -> list[float]:
    lengths = []
    for segment in segments:
        try:
            lengths.append(round(float(segment.GetLength()), 9))
        except Exception:  # noqa: BLE001
            lengths.append(float("nan"))
    return lengths


def _sketch_point_to_model(doc: Any, x_m: float, y_m: float) -> tuple[float, float, float]:
    """把作用中草圖座標轉成模型座標（SelectByID2 用模型座標）。

    SW 2024 實測：`IMathPoint::MultiplyTransform` 經 COM 回傳未初始化的值，
    因此直接用 `ModelToSketchTransform.ArrayData` 手算反轉換。
    ArrayData = [R(3×3, row-major), T(3), scale, …]，模型點以列向量轉換：
    p_sketch = (p_model · R) · scale + T  →  p_model = ((p_sketch − T) / scale) · Rᵀ。
    """
    module = gen_module()
    try:
        sketch = bind(sketch_manager(doc).ActiveSketch, module.ISketch)
        arr = list(bind(sketch.ModelToSketchTransform, module.IMathTransform).ArrayData)
        rotation = [arr[0:3], arr[3:6], arr[6:9]]
        translation = arr[9:12]
        scale = float(arr[12]) or 1.0
        local = [
            (x_m - translation[0]) / scale,
            (y_m - translation[1]) / scale,
            (0.0 - translation[2]) / scale,
        ]
        return tuple(
            float(sum(local[k] * rotation[i][k] for k in range(3))) for i in range(3)
        )
    except Exception:  # noqa: BLE001
        logger.debug("草圖座標轉換失敗，直接使用草圖座標", exc_info=True)
        return x_m, y_m, 0.0


def _trim_sketch(
    file_path: str | None,
    segment_index: int,
    point: list[float],
    option: int,
) -> dict:
    """修剪草圖圖元。

    SW 2024 實測：
    - option 0（swSketchTrimClosest）必須先用 `SelectByID2` 在修剪點選取，
      用 `ISketchSegment` 直接選取不會修剪；成功時 SketchTrim 仍可能回 False。
    - option 3（swSketchTrimEntityPoint）用 segment_index 選取圖元後修剪到 point。
    因此以圖元數量或長度變化判定，不看回傳值。
    """
    if not isinstance(point, (list, tuple)) or len(point) != 2:
        raise SWError("point 必須是 [x, y]（公釐）")
    resolved, doc, manager, segments = _prepare_sketch(file_path)
    before = len(segments)
    lengths_before = _segment_lengths(segments)
    x_m, y_m = float(point[0]) * MM, float(point[1]) * MM
    warnings: list[str] = []

    if int(option) == SKETCH_TRIM_CLOSEST:
        clear_selection(doc)
        model_point = _sketch_point_to_model(doc, x_m, y_m)
        ext = bind(model_doc(doc).Extension, gen_module().IModelDocExtension)
        if not ext.SelectByID2("", "SKETCHSEGMENT", *model_point, False, 0, None, 0):
            raise SWError(f"在 {list(point)} mm 附近選不到草圖圖元")
        selected = []
        selection = "point"
    else:
        selected = _select_sketch_segments(doc, segments, [segment_index])
        selection = "segment_index"

    ok = bool(manager.SketchTrim(int(option), x_m, y_m, 0.0))
    after_segments = _active_sketch_data(doc)[2]
    after = len(after_segments)
    lengths_after = _segment_lengths(after_segments)
    changed = after != before or lengths_after != lengths_before
    if not changed:
        warnings.append("SketchTrim 未改變草圖")
    return {
        "file_path": resolved["path"],
        "source": resolved["source"],
        "operation": "trim_sketch",
        "option": int(option),
        "selection": selection,
        "selected_segments": selected,
        "point_mm": [float(point[0]), float(point[1])],
        "created": changed,
        "api_result": ok,
        "segment_count_before": before,
        "segment_count_after": after,
        "segment_lengths_mm_before": [rnd(v / MM, 4) for v in lengths_before],
        "segment_lengths_mm_after": [rnd(v / MM, 4) for v in lengths_after],
        "warnings": warnings,
    }


def _offset_sketch(
    file_path: str | None,
    segment_indices: list[int],
    distance: float,
    both_directions: bool,
    chain: bool,
    cap_ends: int,
    construction: int,
    add_dimensions: bool,
) -> dict:
    if float(distance) == 0:
        raise SWError("offset 距離不可為 0")
    resolved, doc, manager, segments = _prepare_sketch(file_path)
    before = len(segments)
    selected = _select_sketch_segments(doc, segments, segment_indices)
    ok = bool(
        manager.SketchOffset2(
            float(distance) * MM,
            bool(both_directions),
            bool(chain),
            int(cap_ends),
            int(construction),
            bool(add_dimensions),
        )
    )
    after = len(_active_sketch_data(doc)[2])
    created = ok or after > before
    return {
        "file_path": resolved["path"],
        "source": resolved["source"],
        "operation": "offset_sketch",
        "selected_segments": selected,
        "distance_mm": float(distance),
        "created": created,
        "segment_count_before": before,
        "segment_count_after": after,
        "warnings": [] if created else ["SketchOffset2 未建立偏移圖元"],
    }


def _sketch_fillet(
    file_path: str | None,
    segment_indices: list[int],
    radius: float,
    constrained_corners: int,
) -> dict:
    if float(radius) <= 0:
        raise SWError("草圖圓角半徑必須大於 0")
    if len(segment_indices) != 2:
        raise SWError("草圖圓角需要恰好 2 個 segment_indices")
    resolved, doc, manager, segments = _prepare_sketch(file_path)
    before = len(segments)
    selected = _select_sketch_segments(doc, segments, segment_indices)
    feature = manager.CreateFillet(float(radius) * MM, int(constrained_corners))
    after = len(_active_sketch_data(doc)[2])
    created = feature is not None or after != before
    return {
        "file_path": resolved["path"],
        "source": resolved["source"],
        "operation": "sketch_fillet",
        "selected_segments": selected,
        "radius_mm": float(radius),
        "created": created,
        "segment_count_before": before,
        "segment_count_after": after,
        "warnings": [] if created else ["CreateFillet 未建立草圖圓角"],
    }


def _sketch_chamfer(
    file_path: str | None,
    segment_indices: list[int],
    distance: float,
    other_distance: float | None,
    chamfer_type: int,
) -> dict:
    if float(distance) <= 0:
        raise SWError("草圖倒角距離必須大於 0")
    if other_distance is not None and float(other_distance) <= 0:
        raise SWError("草圖倒角第二距離必須大於 0")
    if len(segment_indices) != 2:
        raise SWError("草圖倒角需要恰好 2 個 segment_indices")
    resolved, doc, manager, segments = _prepare_sketch(file_path)
    before = len(segments)
    selected = _select_sketch_segments(doc, segments, segment_indices)
    feature = manager.CreateChamfer(
        int(chamfer_type),
        float(distance) * MM,
        float(other_distance if other_distance is not None else distance) * MM,
    )
    after = len(_active_sketch_data(doc)[2])
    created = feature is not None or after != before
    return {
        "file_path": resolved["path"],
        "source": resolved["source"],
        "operation": "sketch_chamfer",
        "selected_segments": selected,
        "distance_mm": float(distance),
        "other_distance_mm": float(other_distance if other_distance is not None else distance),
        "created": created,
        "segment_count_before": before,
        "segment_count_after": after,
        "warnings": [] if created else ["CreateChamfer 未建立草圖倒角"],
    }


def _convert_sketch_entities(
    file_path: str | None,
    edge_indices: list[int],
    chain: bool,
    inner_loops: bool,
) -> dict:
    resolved, doc, manager, segments = _prepare_sketch(file_path)
    available = model_edges(doc)
    if not edge_indices:
        raise SWError("需要指定至少一個模型邊線索引（edge_indices）")
    clear_selection(doc)
    selected: list[int] = []
    for offset, raw_index in enumerate(edge_indices):
        index = int(raw_index)
        if index < 0 or index >= len(available):
            raise SWError(f"模型邊線索引 {index} 超出範圍（共 {len(available)} 條）")
        if not select(available[index], append=offset > 0):
            raise SWError(f"無法選取模型邊線 {index}")
        selected.append(index)
    before = len(segments)
    ok = bool(manager.SketchUseEdge3(bool(chain), bool(inner_loops)))
    after = len(_active_sketch_data(doc)[2])
    created = ok or after > before
    return {
        "file_path": resolved["path"],
        "source": resolved["source"],
        "operation": "convert_sketch_entities",
        "selected_edges": selected,
        "created": created,
        "segment_count_before": before,
        "segment_count_after": after,
        "warnings": [] if created else ["SketchUseEdge3 未建立轉換實體"],
    }


def _fully_define_sketch(
    file_path: str | None,
    use_relations: bool,
    relations_to_apply: int,
    use_dimensions: bool,
) -> dict:
    resolved, doc, manager, segments = _prepare_sketch(file_path)
    result = manager.FullyDefineSketch(
        True,
        bool(use_relations),
        int(relations_to_apply),
        bool(use_dimensions),
        0,
        None,
        0,
        None,
        0,
        0,
    )
    return {
        "file_path": resolved["path"],
        "source": resolved["source"],
        "operation": "fully_define_sketch",
        "segment_count": len(segments),
        "status": int(result) if result is not None else None,
        "completed": result is not None,
        "warnings": [] if result is not None else ["FullyDefineSketch 未回傳狀態"],
    }


def register_tools(mcp: FastMCP, sw: SWConnection) -> None:
    async def _dispatch(func, *args, **kwargs):
        try:
            return await sw.execute(func, *args, timeout=SKETCH_TIMEOUT, **kwargs)
        except SWError as exc:
            raise ToolError(str(exc)) from exc
        except Exception as exc:  # noqa: BLE001
            raise ToolError(f"未預期錯誤: {exc}") from exc

    @mcp.tool()
    async def model_sketch(
        file_path: str | None = None,
        plane: str | None = None,
        rectangles: list[list[float]] | None = None,
        lines: list[list[float]] | None = None,
        circles: list[list[float]] | None = None,
        centerlines: list[list[float]] | None = None,
        polygon: list[list[float]] | None = None,
        finish: bool = True,
    ) -> str:
        """在零件上建立草圖並繪製圖元（座標單位：公釐）。

        Args:
            file_path: 零件路徑；省略則用作用中文件。
            plane: 基準面名稱，可用 "前基準面"/"上基準面"/"右基準面"
                或別名 "front"/"top"/"right"，也可以是既有基準面名稱（如 "平面1"）。
                已在草圖中時可省略（會沿用目前草圖）。
            rectangles: 矩形清單，每個是 [x1, y1, x2, y2]（對角點）。
            lines: 線段清單，每個是 [x1, y1, x2, y2]。
            circles: 圓清單，每個是 [cx, cy, r] 或 [cx, cy, r, nx, ny]。
            centerlines: 中心線清單，每個是 [x1, y1, x2, y2]。
            polygon: 多邊形頂點清單 [[x1,y1],[x2,y2],...]，會自動閉合。
            finish: True 直接結束草圖；False 保持編輯狀態（分段繪製用）。

        Returns:
            JSON 字串，含建立的圖元、草圖名稱與警告。
        """
        result = await _dispatch(
            _draw,
            file_path,
            plane,
            rectangles,
            lines,
            circles,
            centerlines,
            polygon,
            finish,
        )
        return json.dumps(result, ensure_ascii=False)

    @mcp.tool()
    async def create_sketch(
        plane: str = "前基準面",
        file_path: str | None = None,
    ) -> str:
        """在指定基準面開啟空白草圖（不畫圖元）。

        適合分段流程：create_sketch → model_sketch（省略 plane）→ finish_sketch。
        """
        result = await _dispatch(_create_sketch, file_path, plane)
        return json.dumps(result, ensure_ascii=False)

    @mcp.tool()
    async def finish_sketch(file_path: str | None = None) -> str:
        """結束目前編輯中的草圖，使其成為可被特徵使用的輪廓。"""
        result = await _dispatch(_finish_sketch, file_path)
        return json.dumps(result, ensure_ascii=False)

    @mcp.tool()
    async def list_sketches(file_path: str | None = None) -> str:
        """列出零件中的所有草圖與目前是否在草圖模式中。"""
        result = await _dispatch(_sketch_list, file_path)
        return json.dumps(result, ensure_ascii=False)

    @mcp.tool()
    async def trim_sketch(
        segment_index: int,
        point: list[float],
        file_path: str | None = None,
        option: int = 0,
    ) -> str:
        """修剪正在編輯的草圖圖元；point 為修剪位置 [x,y]（mm，草圖座標）。

        option 0（預設，最近）：修剪 point 附近的圖元，segment_index 不使用。
        option 3（圖元到點）：把 segment_index 指定的圖元修剪到 point。
        """
        result = await _dispatch(_trim_sketch, file_path, segment_index, point, option)
        return json.dumps(result, ensure_ascii=False)

    @mcp.tool()
    async def offset_sketch(
        segment_indices: list[int],
        distance: float,
        file_path: str | None = None,
        both_directions: bool = False,
        chain: bool = True,
        cap_ends: int = 0,
        construction: int = 0,
        add_dimensions: bool = False,
    ) -> str:
        """偏移選取的草圖圖元；distance 單位為 mm，正負值控制方向。"""
        result = await _dispatch(
            _offset_sketch,
            file_path,
            segment_indices,
            distance,
            both_directions,
            chain,
            cap_ends,
            construction,
            add_dimensions,
        )
        return json.dumps(result, ensure_ascii=False)

    @mcp.tool()
    async def sketch_fillet(
        segment_indices: list[int],
        radius: float,
        file_path: str | None = None,
        constrained_corners: int = 0,
    ) -> str:
        """在兩個草圖圖元間建立圓角；radius 單位為 mm。"""
        result = await _dispatch(
            _sketch_fillet,
            file_path,
            segment_indices,
            radius,
            constrained_corners,
        )
        return json.dumps(result, ensure_ascii=False)

    @mcp.tool()
    async def sketch_chamfer(
        segment_indices: list[int],
        distance: float,
        file_path: str | None = None,
        other_distance: float | None = None,
        chamfer_type: int = 0,
    ) -> str:
        """在兩個草圖圖元間建立倒角；距離單位為 mm。"""
        result = await _dispatch(
            _sketch_chamfer,
            file_path,
            segment_indices,
            distance,
            other_distance,
            chamfer_type,
        )
        return json.dumps(result, ensure_ascii=False)

    @mcp.tool()
    async def convert_sketch_entities(
        edge_indices: list[int],
        file_path: str | None = None,
        chain: bool = False,
        inner_loops: bool = False,
    ) -> str:
        """把模型邊線投影成目前草圖的轉換實體。"""
        result = await _dispatch(
            _convert_sketch_entities,
            file_path,
            edge_indices,
            chain,
            inner_loops,
        )
        return json.dumps(result, ensure_ascii=False)

    @mcp.tool()
    async def fully_define_sketch(
        file_path: str | None = None,
        use_relations: bool = True,
        relations_to_apply: int = 0,
        use_dimensions: bool = True,
    ) -> str:
        """自動加入關係與尺寸，使目前草圖完全定義。"""
        result = await _dispatch(
            _fully_define_sketch,
            file_path,
            use_relations,
            relations_to_apply,
            use_dimensions,
        )
        return json.dumps(result, ensure_ascii=False)
