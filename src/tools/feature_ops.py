"""Tier 3.2：基礎特徵 — 伸拉（Extrude）、旋轉（Revolve）、除料（Cut）。

## 前置條件

草圖必須先關閉（`finish_sketch`），且要**被選取**才能當輪廓來源。
SolidWorks 允許：
1. 先呼叫 `ISketchManager::InsertSketch` 以外的方式結束草圖 → 草圖特徵尚在選取中
2. 明確把草圖特徵選起來再呼叫 `FeatureExtrusion3`

本模組走第 2 條路（明確選取），因為第 1 條在 COM 下選取狀態不保證。

## 實測簽章（SW 2024 SP5）

`IFeatureManager::FeatureExtrusion3`（23 參數）::

    FeatureExtrusion3(
        Sd, Flip, Dir, T1, T2, D1, D2, Dchk1, Dchk2, Ddir1, Ddir2,
        Dang1, Dang2, OffsetReverse1, OffsetReverse2,
        TranslateSurface1, TranslateSurface2, Merge, UseFeatScope,
        UseAutoSelect, T0, StartOffset, FlipStartOffset,
    )

- `Sd` 單向、`Flip` 反向、`T1/T2` 終止型別（0 = 盲深）
- `D1/D2` 深度**公尺**
- `Merge=True`、`UseFeatScope=True`、`UseAutoSelect=True` 是安全組合
- 回傳成功時是 `IFeature`，失敗是 `None`（不會拋例外）

`IFeatureManager::FeatureRevolve2`（20 參數）::

    FeatureRevolve2(
        SingleDir, IsSolid, IsThin, IsCut, ReverseDir,
        BothDirectionUpToSameEntity, Dir1Type, Dir2Type, Dir1Angle,
        Dir2Angle, OffRev1, OffRev2, OffDist1, OffDist2, ThinType,
        ThinThickness1, ThinThickness2, Merge, UseFeatScope, UseAutoSelect,
    )

- 角度單位是**弧度**
- 輪廓必須是**封閉輪廓**，而且**不可碰觸或跨越旋轉軸**，
  否則一律回 `None`（這是實測最常見的失敗原因）

`IFeatureManager::FeatureCut4`（27 參數）::

    FeatureCut4(
        Sd, Flip, Dir, T1, T2, D1, D2, Dchk1, Dchk2, Ddir1, Ddir2, Dang1,
        Dang2, OffsetReverse1, OffsetReverse2, TranslateSurface1,
        TranslateSurface2, NormalCut, UseFeatScope, UseAutoSelect,
        AssemblyFeatureScope, AutoSelectComponents, PropagateFeatureToParts,
        T0, StartOffset, FlipStartOffset, OptimizeGeometry,
    )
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
    SYSTEM_FEATURE_TYPES,
    bodies,
    clear_selection,
    feature_manager,
    feature_name,
    find_feature,
    model_doc,
    require_part,
)
from tools.query_common import rnd

logger = logging.getLogger(__name__)

#: 伸拉／旋轉／除料都是重建整棵特徵樹的操作，給足時間
FEATURE_TIMEOUT = 180

#: swEndConditions_e 常用值
END_CONDITIONS = {
    "blind": 0,
    "through_all": 1,
    "up_to_next": 2,
    "up_to_vertex": 3,
    "offset_from_surface": 4,
    "mid_plane": 5,
    "up_to_body": 6,
    "up_to_surface": 7,
}

#: `swStartConditions_e` / 起始偏移條件
START_CONDITIONS = {
    "sketch_plane": 0,
    "surface": 1,
    "offset": 2,
    "vertex": 3,
}


def _end_condition(value: str | int | None, default: int = 0) -> int:
    """把終止條件字串或代碼轉成 swEndConditions_e 整數。"""
    if value is None:
        return default
    if isinstance(value, int):
        return value
    key = str(value).strip().lower()
    if key in END_CONDITIONS:
        return END_CONDITIONS[key]
    raise SWError(
        f"不支援的終止條件 {value!r}；可用：{', '.join(sorted(END_CONDITIONS))}"
    )


def _resolve_profile(
    doc: Any,
    sketch_name: str | None,
    select_profile: bool = True,
) -> tuple[Any, dict]:
    """找出要當輪廓的草圖並選取它。

    回傳 `(草圖特徵, 資訊 dict)`。`sketch_name` 省略時取最後一個未抑制的草圖。
    """
    sketches = [
        feature
        for feature in feature_list(doc)
        if (feature.GetTypeName2() or "") == "ProfileFeature"
    ]
    if not sketches:
        raise SWError("零件中沒有草圖；請先用 model_sketch 建立輪廓")

    target = None
    if sketch_name:
        target = find_feature(doc, sketch_name)
        if target is None or (target.GetTypeName2() or "") != "ProfileFeature":
            raise SWError(f"找不到草圖 {sketch_name!r}")
    else:
        for candidate in reversed(sketches):
            try:
                if not candidate.IsSuppressed:
                    target = candidate
                    break
            except Exception:  # noqa: BLE001
                target = candidate
                break
        if target is None:
            target = sketches[-1]

    info = {
        "sketch": feature_name(target),
        "segment_count": None,
    }
    try:
        data = bind(target.GetSpecificFeature2(), gen_module().ISketch)
        info["segment_count"] = int(data.GetLineCount2(False))
    except Exception:  # noqa: BLE001
        logger.debug("讀取草圖圖元數失敗", exc_info=True)

    if select_profile:
        clear_selection(doc)
        if not select(target, append=False):
            raise SWError(f"無法選取草圖 {info['sketch']!r} 作為輪廓")
    return target, info


def _body_count(doc: Any) -> int:
    return len(bodies(doc))


def _report(
    doc: Any,
    feature: Any,
    operation: str,
    before_bodies: int,
    extra: dict | None = None,
    warnings: list[str] | None = None,
) -> dict:
    """組出特徵建立結果；`feature is None` 視為失敗。"""
    after_bodies = _body_count(doc)
    result = {
        "operation": operation,
        "created": feature is not None,
        "feature": feature_name(feature),
        "feature_type": None,
        "body_count_before": before_bodies,
        "body_count_after": after_bodies,
        "warnings": warnings or [],
    }
    if feature is not None:
        try:
            result["feature_type"] = feature.GetTypeName2()
        except Exception:  # noqa: BLE001
            pass
        if after_bodies < before_bodies:
            result["warnings"].append(
                f"實體數由 {before_bodies} 減為 {after_bodies}：除料可能切斷了實體"
            )
    if extra:
        result.update(extra)
    if feature is None:
        raise SWError(
            f"{operation} 失敗：SolidWorks 未建立特徵"
            f"（{'; '.join(result['warnings']) if result['warnings'] else '請確認輪廓是封閉的且未與旋轉軸／邊界重疊'}）"
        )
    return result


def _extrude(
    file_path: str | None,
    sketch_name: str | None,
    depth: float,
    direction: str | int | None,
    reverse: bool,
    draft_angle: float,
    both_directions: bool,
    depth2: float,
    merge: bool,
) -> dict:
    resolved = resolve_document(file_path)
    doc = resolved["doc"]
    require_part(doc)
    model_doc(doc)

    if depth <= 0:
        raise SWError(f"深度必須為正數，收到 {depth!r}")

    end_type = _end_condition(direction, 0)
    before = _body_count(doc)
    _, sketch_info = _resolve_profile(doc, sketch_name)

    fm = feature_manager(doc)
    feature = fm.FeatureExtrusion3(
        True,                       # Sd：單向
        bool(reverse),              # Flip
        False,                      # Dir
        end_type,                   # T1
        end_type if both_directions else 0,   # T2
        float(depth) * MM,          # D1（公尺）
        float(depth2) * MM if both_directions else 0.0,  # D2
        False, False,               # Dchk1 / Dchk2
        False, False,               # Ddir1 / Ddir2
        float(draft_angle),         # Dang1（度）
        float(draft_angle),         # Dang2
        False, False,               # OffsetReverse1 / OffsetReverse2
        False, False,               # TranslateSurface1 / TranslateSurface2
        bool(merge),                # Merge
        True,                       # UseFeatScope
        True,                       # UseAutoSelect
        0,                          # T0：草圖平面
        0.0,                        # StartOffset
        False,                      # FlipStartOffset
    )

    return _report(
        doc,
        feature,
        "extrude",
        before,
        extra={
            "sketch": sketch_info,
            "depth_mm": rnd(depth, 6),
            "depth2_mm": rnd(depth2, 6) if both_directions else None,
            "end_condition": _end_condition_name(end_type),
            "reverse": bool(reverse),
            "draft_angle_deg": rnd(draft_angle, 6),
        },
    ) | {"file_path": resolved["path"], "source": resolved["source"]}


def _end_condition_name(code: int) -> str:
    for name, value in END_CONDITIONS.items():
        if value == code:
            return name
    return f"custom({code})"


def _revolve(
    file_path: str | None,
    sketch_name: str | None,
    angle: float,
    axis: str,
    reverse: bool,
    both_directions: bool,
    merge: bool,
) -> dict:
    resolved = resolve_document(file_path)
    doc = resolved["doc"]
    require_part(doc)
    model_doc(doc)

    if angle <= 0:
        raise SWError(f"旋轉角度必須為正數，收到 {angle!r}")
    if angle > 360:
        raise SWError(f"旋轉角度不可超過 360 度，收到 {angle!r}")

    before = _body_count(doc)
    sketch, sketch_info = _resolve_profile(doc, sketch_name, select_profile=False)

    # 旋轉軸：預設「草圖中心線」。SolidWorks 若在選取的草圖裡找到中心線，
    # 會自動採用；也可以明確指定基準軸特徵。
    axis_info: dict = {"mode": "sketch_centerline"}
    clear_selection(doc)
    if axis and str(axis).strip().lower() not in (
        "auto", "centerline", "sketch", "none", ""
    ):
        axis_feature = find_feature(doc, str(axis).strip())
        if axis_feature is None:
            raise SWError(f"找不到旋轉軸 {axis!r}（可用基準軸名稱或省略以使用草圖中心線）")
        select(axis_feature, append=False)
        axis_info = {"mode": "feature", "name": feature_name(axis_feature)}

    # 草圖必須在選取清單中（放在最後選，append=True）
    if not select(sketch, append=axis_info["mode"] == "feature"):
        raise SWError(f"無法選取草圖 {sketch_info['sketch']!r} 作為輪廓")

    fm = feature_manager(doc)
    feature = fm.FeatureRevolve2(
        not both_directions,        # SingleDir
        True,                       # IsSolid
        False,                      # IsThin
        False,                      # IsCut
        bool(reverse),              # ReverseDir
        both_directions,            # BothDirectionUpToSameEntity
        0, 0,                       # Dir1Type / Dir2Type：盲深
        math.radians(float(angle)),  # Dir1Angle（弧度）
        math.radians(float(angle)) if both_directions else 0.0,  # Dir2Angle
        False, False,               # OffRev1 / OffRev2
        0.0, 0.0,                   # OffDist1 / OffDist2
        0, 0.0, 0.0,                # ThinType / ThinThickness1 / 2
        bool(merge),                # Merge
        True,                       # UseFeatScope
        True,                       # UseAutoSelect
    )

    return _report(
        doc,
        feature,
        "revolve",
        before,
        extra={
            "sketch": sketch_info,
            "angle_deg": rnd(angle, 6),
            "axis": axis_info,
            "reverse": bool(reverse),
            "both_directions": bool(both_directions),
        },
        warnings=[
            "旋轉輪廓必須是封閉輪廓，且不可碰觸或跨越旋轉軸"
        ] if feature is None else [],
    ) | {"file_path": resolved["path"], "source": resolved["source"]}


def _cut(
    file_path: str | None,
    sketch_name: str | None,
    depth: float | None,
    through_all: bool,
    direction: str | int | None,
    reverse: bool,
    flip_side: bool,
    optimize: bool,
) -> dict:
    resolved = resolve_document(file_path)
    doc = resolved["doc"]
    require_part(doc)
    model_doc(doc)

    if through_all:
        end_type = END_CONDITIONS["through_all"]
        depth_m = 0.0
    else:
        if depth is None or depth <= 0:
            raise SWError("非貫穿除料必須指定正的深度（depth）")
        end_type = _end_condition(direction, 0)
        depth_m = float(depth) * MM

    before = _body_count(doc)
    _, sketch_info = _resolve_profile(doc, sketch_name)

    fm = feature_manager(doc)
    feature = fm.FeatureCut4(
        # 實測：除料的 Sd 必須是 False。FeatureExtrusion3 的 Sd 傳 True，
        # 但 FeatureCut4 傳 True 會靜默回 None（不建立任何特徵）。
        False,                   # Sd
        bool(reverse),           # Flip
        False,                   # Dir
        end_type,                # T1
        end_type,                # T2
        depth_m,                 # D1
        depth_m,                 # D2
        False, False,            # Dchk1 / Dchk2
        False, False,            # Ddir1 / Ddir2
        0.0, 0.0,                # Dang1 / Dang2
        False, False,            # OffsetReverse1 / OffsetReverse2
        False, False,            # TranslateSurface1 / 2
        False,                   # NormalCut
        True,                    # UseFeatScope
        True,                    # UseAutoSelect
        False,                   # AssemblyFeatureScope
        False,                   # AutoSelectComponents
        False,                   # PropagateFeatureToParts
        0,                       # T0
        0.0,                     # StartOffset
        False,                   # FlipStartOffset
        bool(optimize),          # OptimizeGeometry
    )

    return _report(
        doc,
        feature,
        "cut",
        before,
        extra={
            "sketch": sketch_info,
            "through_all": bool(through_all),
            "depth_mm": None if through_all else rnd(depth, 6),
            "end_condition": _end_condition_name(end_type),
            "reverse": bool(reverse),
            "flip_side": bool(flip_side),
        },
        warnings=[
            "除料輪廓必須與實體相交；若草圖沒有落在實體上，SolidWorks 會直接回 None"
        ] if feature is None else [],
    ) | {"file_path": resolved["path"], "source": resolved["source"]}


def _feature_listing(file_path: str | None) -> dict:
    """列出零件的建模特徵（排除基準面等系統特徵）。"""
    resolved = resolve_document(file_path)
    doc = resolved["doc"]
    require_part(doc)

    items = []
    for feature in feature_list(doc):
        type_name = feature.GetTypeName2() or ""
        record = {
            "name": feature_name(feature),
            "type": type_name,
            "system": type_name in SYSTEM_FEATURE_TYPES,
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
        "features": items,
        "body_count": _body_count(doc),
    }


def register_tools(mcp: FastMCP, sw: SWConnection) -> None:
    @mcp.tool()
    async def extrude(
        file_path: str | None = None,
        sketch_name: str | None = None,
        depth: float = 10.0,
        direction: str | None = "blind",
        reverse: bool = False,
        draft_angle: float = 0.0,
        both_directions: bool = False,
        depth2: float = 0.0,
        merge: bool = True,
    ) -> str:
        """把選取的草圖伸拉成實體（單位：公釐）。

        Args:
            file_path: 零件路徑；省略則用作用中文件。
            sketch_name: 輪廓草圖名稱；省略則用最後一個草圖。
            depth: 伸拉深度（公釐）。
            direction: 終止條件，"blind"（盲深）/"through_all"（貫穿全部）/
                "up_to_next"（成形至下一面）/"mid_plane"（兩側對稱）。
            reverse: 反向伸拉。
            draft_angle: 拔模角度（度），0 表示不拔模。
            both_directions: 是否雙向伸拉。
            depth2: 第二方向深度（公釐，both_directions=True 時使用）。
            merge: 是否與相鄰實體合併。

        Returns:
            JSON 字串，含特徵名稱、實體數變化；失敗會丟出 error。
        """
        result = await _dispatch_safe(
            sw,
            _extrude,
            file_path,
            sketch_name,
            depth,
            direction,
            reverse,
            draft_angle,
            both_directions,
            depth2,
            merge,
        )
        return json.dumps(result, ensure_ascii=False)

    @mcp.tool()
    async def revolve(
        file_path: str | None = None,
        sketch_name: str | None = None,
        angle: float = 360.0,
        axis: str | None = None,
        reverse: bool = False,
        both_directions: bool = False,
        merge: bool = True,
    ) -> str:
        """把封閉草圖繞軸旋轉成實體（單位：度）。

        輪廓必須是封閉的，而且**不可碰觸或跨越旋轉軸**。

        Args:
            file_path: 零件路徑；省略則用作用中文件。
            sketch_name: 輪廓草圖名稱；省略則用最後一個草圖。
            angle: 旋轉角度（度，最大 360）。
            axis: 旋轉軸特徵名稱；省略時使用草圖中心線。
            reverse: 反向旋轉。
            both_directions: 是否雙向旋轉。
            merge: 是否與相鄰實體合併。

        Returns:
            JSON 字串，含特徵名稱、實體數變化。
        """
        result = await _dispatch_safe(
            sw,
            _revolve,
            file_path,
            sketch_name,
            angle,
            axis,
            reverse,
            both_directions,
            merge,
        )
        return json.dumps(result, ensure_ascii=False)

    @mcp.tool()
    async def cut_extrude(
        file_path: str | None = None,
        sketch_name: str | None = None,
        depth: float | None = None,
        through_all: bool = True,
        direction: str | None = "blind",
        reverse: bool = False,
        flip_side: bool = False,
        optimize: bool = True,
    ) -> str:
        """用草圖輪廓除料（Cut-Extrude）。

        Args:
            file_path: 零件路徑；省略則用作用中文件。
            sketch_name: 輪廓草圖名稱；省略則用最後一個草圖。
            depth: 除料深度（公釐）；through_all=True 時忽略。
            through_all: 是否貫穿全部。
            direction: 非貫穿時的終止條件（blind / up_to_next / mid_plane）。
            reverse: 反向除料。
            flip_side: 反轉除料側（輪廓內外）。
            optimize: 最佳化幾何。

        Returns:
            JSON 字串，含特徵名稱、實體數變化。
        """
        result = await _dispatch_safe(
            sw,
            _cut,
            file_path,
            sketch_name,
            depth,
            through_all,
            direction,
            reverse,
            flip_side,
            optimize,
        )
        return json.dumps(result, ensure_ascii=False)

    @mcp.tool()
    async def list_model_features(file_path: str | None = None) -> str:
        """列出零件的特徵樹（含型別、抑制狀態、實體數）。"""
        result = await _dispatch_safe(sw, _feature_listing, file_path)
        return json.dumps(result, ensure_ascii=False)


async def _dispatch_safe(sw: SWConnection, func, *args, **kwargs):
    """派送到 Worker Thread；把 SWError 轉成 MCP ToolError。"""
    try:
        return await sw.execute(func, *args, timeout=FEATURE_TIMEOUT, **kwargs)
    except SWError as exc:
        raise ToolError(str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise ToolError(f"未預期錯誤: {exc}") from exc
