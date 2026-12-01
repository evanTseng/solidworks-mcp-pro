"""Tier 3.5：參考幾何 — 基準面、基準軸、參考點、座標系統。

參考幾何在 SolidWorks 裡都是 `IFeature`，但建立方式差異很大：

| 種類 | 主要 API | 前置動作 |
|---|---|---|
| 基準面（等距） | `IModelDoc2::CreatePlaneAtOffset3` | 先選一個基準面／平面 |
| 基準面（角度） | `IModelDoc2::CreatePlaneAtAngle3` | 先選面 + 邊／軸 |
| 基準面（任意） | `IFeatureManager::InsertRefPlane` | 先選 1~3 個參考 |
| 基準軸（兩平面） | `IModelDoc2::InsertAxis2` | 先選 2 個平面 |
| 參考點 | `IFeatureManager::InsertReferencePoint` | 依類型選參考 |
| 座標系統 | `IFeatureManager::InsertCoordinateSystem` | 先選原點 |

實測重點（SW 2024 SP5）：

- `InsertAxis` / `InsertAxis2` / `InsertRefPoint` 掛在 **`IModelDoc2`**，
  不是 `IFeatureManager`；`FeatureManager` 上只有 `InsertReferencePoint`（帶型別）
- `InsertRefPlane` 的 6 個參數是「3 組 (約束型別, 角度或距離)」，
  約束型別用 `swRefPlaneReferenceConstraints_e`
- 建立後型別名稱：基準面 `RefPlane`、參考點 `Reference`、座標系統 `CoordSys`、
  基準軸 `RefAxis`
"""

from __future__ import annotations

import json
import logging
import math
from typing import Any

from mcp.server.fastmcp import FastMCP

from errors import SWError, ToolError
from sw_binding import bind, feature_list, gen_module, select
from sw_connection import SWConnection
from sw_docs import resolve_document
from tools.model_common import (
    MM,
    clear_selection,
    feature_manager,
    feature_name,
    find_feature,
    find_plane,
    model_doc,
    require_part,
)
from tools.query_common import rnd

logger = logging.getLogger(__name__)

REFGEOM_TIMEOUT = 120

#: `swRefPlaneReferenceConstraints_e`（SW 2024 swconst.tlb 實測，是位元旗標）
REF_PLANE_CONSTRAINTS = {
    "none": 0,
    "parallel": 1,        # 平行
    "perpendicular": 2,   # 垂直
    "coincident": 4,      # 重合
    "distance": 8,        # 與參考的距離（公尺）
    "angle": 16,          # 與參考的角度（弧度）
    "tangent": 32,        # 相切
    "projected": 64,      # 投影
    "midplane": 128,      # 中面
}

#: `swRefPointType_e`（SW 2024 swconst.tlb 實測）
REF_POINT_TYPES = {
    "along_curve": 2,       # swRefPointAlongCurve
    "arc_center": 3,        # swRefPointCenterEdge
    "face_center": 4,       # swRefPointFaceCenter
    "projection": 5,        # swRefPointFaceVertexProjection
    "curve_projection": 5,  # 舊名稱，同 projection
    "intersection": 6,      # swRefPointIntersection
    "point": 7,             # swRefPointSketchPoint
    "sketch_point": 7,
}

#: 參考點在特徵樹中的型別名稱（`IFeature::GetTypeName2`）
REF_POINT_TYPE_NAME = "RefPoint"

#: `swRefPointAlongCurveType_e`
REF_POINT_ALONG = {
    "distance": 0,
    "percent": 1,
    "even": 2,
}


def _count_refgeom(doc: Any, type_name: str) -> int:
    return sum(
        1
        for feature in feature_list(doc)
        if (feature.GetTypeName2() or "") == type_name
    )


def _plane_at_offset(
    file_path: str | None,
    base_plane: str,
    distance: float,
    reverse: bool,
) -> dict:
    resolved = resolve_document(file_path)
    doc = resolved["doc"]
    require_part(doc)
    model = model_doc(doc)

    if distance is None or float(distance) == 0:
        raise SWError(f"偏移距離不可為 0，收到 {distance!r}")

    before = _count_refgeom(doc, "RefPlane")
    base = find_plane(doc, base_plane)
    clear_selection(doc)
    if not select(base, append=False):
        raise SWError(f"無法選取基準面 {feature_name(base)!r}")

    feature = model.CreatePlaneAtOffset3(
        abs(float(distance)) * MM,  # Val（公尺）
        bool(reverse),              # FlipDir
        True,                       # AutoSize
    )

    return {
        "file_path": resolved["path"],
        "source": resolved["source"],
        "operation": "ref_plane_offset",
        "created": feature is not None,
        "feature": feature_name(feature),
        "base_plane": feature_name(base),
        "distance_mm": rnd(abs(float(distance)), 6),
        "reverse": bool(reverse),
        "ref_plane_count_before": before,
        "ref_plane_count_after": _count_refgeom(doc, "RefPlane"),
        "warnings": [] if feature is not None else [
            "CreatePlaneAtOffset3 回傳 None：請確認選取的是單一平面"
        ],
    }


def _plane_at_angle(
    file_path: str | None,
    base_plane: str,
    angle: float,
    edge_or_axis: str | None,
    reverse: bool,
) -> dict:
    """以「基準面 + 邊／基準軸」建立成角度的基準面。"""
    resolved = resolve_document(file_path)
    doc = resolved["doc"]
    require_part(doc)
    model = model_doc(doc)

    if angle is None or float(angle) == 0:
        raise SWError(f"角度不可為 0，收到 {angle!r}")

    before = _count_refgeom(doc, "RefPlane")
    base = find_plane(doc, base_plane)
    clear_selection(doc)
    if not select(base, append=False):
        raise SWError(f"無法選取基準面 {feature_name(base)!r}")

    axis_name = None
    if edge_or_axis:
        axis_feature = find_feature(doc, str(edge_or_axis).strip())
        if axis_feature is None:
            raise SWError(f"找不到旋轉邊／基準軸 {edge_or_axis!r}")
        select(axis_feature, append=True)
        axis_name = feature_name(axis_feature)

    feature = model.CreatePlaneAtAngle3(
        math.radians(abs(float(angle))),  # Val（弧度）
        bool(reverse),                    # FlipDir
        True,                             # AutoSize
    )

    return {
        "file_path": resolved["path"],
        "source": resolved["source"],
        "operation": "ref_plane_angle",
        "created": feature is not None,
        "feature": feature_name(feature),
        "base_plane": feature_name(base),
        "angle_deg": rnd(abs(float(angle)), 6),
        "reference": axis_name,
        "ref_plane_count_before": before,
        "ref_plane_count_after": _count_refgeom(doc, "RefPlane"),
        "warnings": [] if feature is not None else [
            "CreatePlaneAtAngle3 回傳 None：除了基準面還要選一條邊或基準軸當旋轉軸"
        ],
    }


def _ref_plane(
    file_path: str | None,
    references: list[str],
    distances: list[float] | None,
    angle: float | None,
) -> dict:
    """用 `InsertRefPlane` 建立任意約束組合的基準面。

    references 最多 3 個，每個是參考名稱（基準面／邊／點）。
    distances 對應每個參考的距離（公釐）；angle 只套用到第二個參考（度）。
    """
    resolved = resolve_document(file_path)
    doc = resolved["doc"]
    require_part(doc)
    model_doc(doc)

    if not references:
        raise SWError("至少需要一個參考（references）")

    before = _count_refgeom(doc, "RefPlane")
    clear_selection(doc)
    selected = []
    for index, name in enumerate(references[:3]):
        key = str(name).strip()
        try:
            feature = find_plane(doc, key)
        except SWError:
            feature = find_feature(doc, key)
        if feature is None:
            raise SWError(f"找不到參考 {key!r}")
        if not select(feature, append=index > 0):
            raise SWError(f"無法選取參考 {key!r}")
        selected.append(feature_name(feature))

    # 約束：第一個參考用「距離」（或角度），其餘用「重合」保持自由度
    first_value = 0.0
    if distances and len(distances) > 0 and distances[0] is not None:
        first_value = float(distances[0]) * MM
        first_type = REF_PLANE_CONSTRAINTS["distance"]
    elif angle is not None:
        first_value = math.radians(float(angle))
        first_type = REF_PLANE_CONSTRAINTS["angle"]
    else:
        first_type = REF_PLANE_CONSTRAINTS["coincident"]
        first_value = 0.0

    second_type = REF_PLANE_CONSTRAINTS["none"]
    second_value = 0.0
    if len(selected) >= 2:
        second_type = REF_PLANE_CONSTRAINTS["coincident"]

    third_type = REF_PLANE_CONSTRAINTS["none"]
    third_value = 0.0
    if len(selected) >= 3:
        third_type = REF_PLANE_CONSTRAINTS["coincident"]

    fm = feature_manager(doc)
    feature = fm.InsertRefPlane(
        first_type, first_value,
        second_type, second_value,
        third_type, third_value,
    )

    return {
        "file_path": resolved["path"],
        "source": resolved["source"],
        "operation": "ref_plane",
        "created": feature is not None,
        "feature": feature_name(feature),
        "references": selected,
        "ref_plane_count_before": before,
        "ref_plane_count_after": _count_refgeom(doc, "RefPlane"),
        "warnings": [] if feature is not None else [
            "InsertRefPlane 回傳 None：參考組合可能過度約束或不足"
        ],
    }


def _axis(
    file_path: str | None,
    references: list[str] | None,
    auto_size: bool,
) -> dict:
    """建立基準軸。

    - 不給 references：對「目前選取的物件」推導（要先自行選取）
    - 給 2 個平面：兩平面交線
    - 給 1 個圓柱面：圓柱軸心
    """
    resolved = resolve_document(file_path)
    doc = resolved["doc"]
    require_part(doc)
    model = model_doc(doc)

    before = _count_refgeom(doc, "RefAxis")
    selected: list[str] = []

    if references:
        clear_selection(doc)
        for index, name in enumerate(references):
            key = str(name).strip()
            try:
                feature = find_plane(doc, key)
            except SWError:
                feature = find_feature(doc, key)
            if feature is None:
                raise SWError(f"找不到參考 {key!r}")
            if not select(feature, append=index > 0):
                raise SWError(f"無法選取參考 {key!r}")
            selected.append(feature_name(feature))
    elif not selected:
        # 用既有選取；若什麼都沒選會失敗
        pass

    feature = model.InsertAxis2(bool(auto_size))

    return {
        "file_path": resolved["path"],
        "source": resolved["source"],
        "operation": "ref_axis",
        "created": feature is not None,
        "feature": feature_name(feature),
        "references": selected,
        "ref_axis_count_before": before,
        "ref_axis_count_after": _count_refgeom(doc, "RefAxis"),
        "warnings": [] if feature is not None else [
            "InsertAxis2 回傳 None：需要先選取兩平面、一個圓柱面、"
            "或一條邊等可推導軸心的幾何"
        ],
    }


def _ref_point(
    file_path: str | None,
    point_type: str,
    along_curve_type: str | None,
    distance: float | None,
    count: int,
    references: list[str] | None,
) -> dict:
    resolved = resolve_document(file_path)
    doc = resolved["doc"]
    require_part(doc)
    model = model_doc(doc)

    key = (point_type or "face_center").strip().lower()
    if key not in REF_POINT_TYPES:
        raise SWError(
            f"不支援的參考點類型 {point_type!r}；"
            f"可用：{', '.join(sorted(REF_POINT_TYPES))}"
        )

    if references:
        clear_selection(doc)
        for index, name in enumerate(references):
            feature = find_feature(doc, str(name).strip())
            if feature is None:
                raise SWError(f"找不到參考 {name!r}")
            select(feature, append=index > 0)

    along_key = (along_curve_type or "distance").strip().lower()
    if along_key not in REF_POINT_ALONG:
        raise SWError(
            f"不支援的曲線定位方式 {along_curve_type!r}；"
            f"可用：{', '.join(sorted(REF_POINT_ALONG))}"
        )

    before = _count_refgeom(doc, REF_POINT_TYPE_NAME)
    fm = feature_manager(doc)
    raw = fm.InsertReferencePoint(
        REF_POINT_TYPES[key],
        REF_POINT_ALONG[along_key],
        float(distance) * MM if distance is not None else 0.0,
        max(1, int(count or 1)),
    )
    # InsertReferencePoint 回傳「參考點特徵陣列」，不是單一特徵
    points = [item for item in (raw if isinstance(raw, (list, tuple)) else [raw]) if item is not None]
    after = _count_refgeom(doc, REF_POINT_TYPE_NAME)
    created = after > before

    return {
        "file_path": resolved["path"],
        "source": resolved["source"],
        "operation": "ref_point",
        "created": created,
        "feature": feature_name(points[0]) if points else None,
        "features": [feature_name(item) for item in points],
        "point_type": key,
        "reference_count_before": before,
        "reference_count_after": after,
        "warnings": [] if created else [
            f"InsertReferencePoint 未新增參考點：{key} 類型需要先選取對應幾何"
        ],
    }


def _coordinate_system(
    file_path: str | None,
    origin: str | None,
    flip_x: bool,
    flip_y: bool,
    flip_z: bool,
) -> dict:
    resolved = resolve_document(file_path)
    doc = resolved["doc"]
    require_part(doc)

    before = _count_refgeom(doc, "CoordSys")
    if origin:
        target = find_feature(doc, str(origin).strip())
        if target is None:
            raise SWError(f"找不到原點參考 {origin!r}")
        clear_selection(doc)
        select(target, append=False)

    fm = feature_manager(doc)
    feature = fm.InsertCoordinateSystem(bool(flip_x), bool(flip_y), bool(flip_z))

    return {
        "file_path": resolved["path"],
        "source": resolved["source"],
        "operation": "coordinate_system",
        "created": feature is not None,
        "feature": feature_name(feature),
        "before": before,
        "after": _count_refgeom(doc, "CoordSys"),
        "warnings": [] if feature is not None else [
            "InsertCoordinateSystem 回傳 None：需要先選取頂點或原點"
        ],
    }


def _list_refgeom(file_path: str | None) -> dict:
    resolved = resolve_document(file_path)
    doc = resolved["doc"]
    require_part(doc)

    categories = {
        "RefPlane": "plane",
        "RefAxis": "axis",
        REF_POINT_TYPE_NAME: "point",
        "CoordSys": "coordinate_system",
    }
    items = []
    for feature in feature_list(doc):
        type_name = feature.GetTypeName2() or ""
        if type_name not in categories:
            continue
        record = {
            "name": feature_name(feature),
            "type": categories[type_name],
            "raw_type": type_name,
        }
        try:
            record["suppressed"] = bool(feature.IsSuppressed)
        except Exception:  # noqa: BLE001
            pass
        items.append(record)

    return {
        "file_path": resolved["path"],
        "source": resolved["source"],
        "count": len(items),
        "items": items,
    }


def register_tools(mcp: FastMCP, sw: SWConnection) -> None:
    async def _dispatch(func, *args, **kwargs):
        try:
            return await sw.execute(func, *args, timeout=REFGEOM_TIMEOUT, **kwargs)
        except SWError as exc:
            raise ToolError(str(exc)) from exc
        except Exception as exc:  # noqa: BLE001
            raise ToolError(f"未預期錯誤: {exc}") from exc

    @mcp.tool()
    async def insert_ref_plane_offset(
        file_path: str | None = None,
        base_plane: str = "front",
        distance: float = 50.0,
        reverse: bool = False,
    ) -> str:
        """建立與既有基準面平行、等距偏移的基準面（單位：公釐）。

        Args:
            file_path: 零件路徑；省略則用作用中文件。
            base_plane: 來源基準面，可用 "front"/"top"/"right" 或平面名稱。
            distance: 偏移距離（公釐）。
            reverse: 反向偏移。

        Returns:
            JSON 字串，含新基準面名稱。
        """
        result = await _dispatch(_plane_at_offset, file_path, base_plane, distance, reverse)
        return json.dumps(result, ensure_ascii=False)

    @mcp.tool()
    async def insert_ref_plane_angle(
        file_path: str | None = None,
        base_plane: str = "front",
        angle: float = 30.0,
        edge_or_axis: str | None = None,
        reverse: bool = False,
    ) -> str:
        """建立與既有基準面成指定角度的基準面（單位：度）。

        Args:
            file_path: 零件路徑；省略則用作用中文件。
            base_plane: 來源基準面（front/top/right 或名稱）。
            angle: 角度（度）。
            edge_or_axis: 旋轉軸（邊或基準軸名稱）；未指定時用基準面預設軸。
            reverse: 反向。

        Returns:
            JSON 字串，含新基準面名稱。
        """
        result = await _dispatch(
            _plane_at_angle, file_path, base_plane, angle, edge_or_axis, reverse
        )
        return json.dumps(result, ensure_ascii=False)

    @mcp.tool()
    async def insert_ref_plane(
        file_path: str | None = None,
        references: list[str] | None = None,
        distances: list[float] | None = None,
        angle: float | None = None,
    ) -> str:
        """用 1~3 個參考建立基準面（通用版）。

        Args:
            file_path: 零件路徑；省略則用作用中文件。
            references: 參考名稱清單（基準面／邊／點的名稱）。
            distances: 對應第一個參考的距離（公釐）。
            angle: 對應第一個參考的角度（度），與 distances 二選一。

        Returns:
            JSON 字串，含新基準面名稱。
        """
        result = await _dispatch(_ref_plane, file_path, references or [], distances, angle)
        return json.dumps(result, ensure_ascii=False)

    @mcp.tool()
    async def insert_axis(
        file_path: str | None = None,
        references: list[str] | None = None,
        auto_size: bool = True,
    ) -> str:
        """建立基準軸。

        Args:
            file_path: 零件路徑；省略則用作用中文件。
            references: 參考名稱清單；給 2 個平面可建立兩面交線軸，
                給 1 個圓柱面則取軸心。省略時使用目前選取的幾何。
            auto_size: 自動調整軸長度。

        Returns:
            JSON 字串，含新基準軸名稱。
        """
        result = await _dispatch(_axis, file_path, references, auto_size)
        return json.dumps(result, ensure_ascii=False)

    @mcp.tool()
    async def insert_ref_point(
        file_path: str | None = None,
        point_type: str = "face_center",
        along_curve_type: str | None = "distance",
        distance: float | None = None,
        count: int = 1,
        references: list[str] | None = None,
    ) -> str:
        """建立參考點。

        Args:
            file_path: 零件路徑；省略則用作用中文件。
            point_type: "face_center"/"arc_center"/"intersection"/"along_curve"/
                "projection"（舊名 curve_projection）/"point"（草圖點）。
            along_curve_type: along_curve 類型的定位方式
                （"distance"/"percent"/"even"）。
            distance: 定位距離（公釐）。
            count: 建立數量。
            references: 參考幾何名稱清單（多數類型需要先指定）。

        Returns:
            JSON 字串，含新參考點名稱。
        """
        result = await _dispatch(
            _ref_point,
            file_path,
            point_type,
            along_curve_type,
            distance,
            count,
            references,
        )
        return json.dumps(result, ensure_ascii=False)

    @mcp.tool()
    async def insert_coordinate_system(
        file_path: str | None = None,
        origin: str | None = None,
        flip_x: bool = False,
        flip_y: bool = False,
        flip_z: bool = False,
    ) -> str:
        """建立座標系統。

        Args:
            file_path: 零件路徑；省略則用作用中文件。
            origin: 原點參考名稱（頂點或原點特徵）；省略則用目前選取。
            flip_x: 反轉 X 軸方向。
            flip_y: 反轉 Y 軸方向。
            flip_z: 反轉 Z 軸方向。

        Returns:
            JSON 字串，含新座標系統名稱。
        """
        result = await _dispatch(
            _coordinate_system, file_path, origin, flip_x, flip_y, flip_z
        )
        return json.dumps(result, ensure_ascii=False)

    @mcp.tool()
    async def list_reference_geometry(file_path: str | None = None) -> str:
        """列出零件中的參考幾何（基準面／基準軸／參考點／座標系統）。"""
        result = await _dispatch(_list_refgeom, file_path)
        return json.dumps(result, ensure_ascii=False)
