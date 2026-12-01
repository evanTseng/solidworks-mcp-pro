"""Tier 3.4：陣列與鏡射 — 直線陣列（Linear Pattern）、環狀陣列（Circular）、
鏡射（Mirror）。

全部都是「對既有特徵再複製」，因此前置條件是**先把要複製的特徵選起來**。
本模組的選取規則是：

- 特徵：依名稱選取（會用 `Select2(False, 1)` 給 **mark 1**）
- 方向參考／陣列軸／鏡射面：用名稱或語意別名（front/top/right）選取
  （會用 `Select2(True, 2)` 給 **mark 2**）

## 關鍵：鏡射的選取 mark

`IFeatureManager::InsertMirrorFeature2` 在 SW 2024 SP5 下：

- 只選特徵、或只選基準面 → 回 `None`，什麼都不建立
- 特徵給 **mark 1**、鏡射面給 **mark 2** → 成功建立 `鏡射N`

這條規則不明顯且官方文件沒寫，是實測出來的。因此 `mirror_features()` 一定
按此順序選取。

## 實測簽章

`IFeatureManager::FeatureLinearPattern5`（22 參數）::

    FeatureLinearPattern5(
        Num1, Spacing1, Num2, Spacing2, FlipDir1, FlipDir2,
        DName1, DName2, GeometryPattern, VaryInstance,
        HasOffset1, HasOffset2, CtrlByNum1, CtrlByNum2,
        FromCentroid1, FromCentroid2, RevOffset1, RevOffset2,
        Offset1, Offset2, D2PatternSeedOnly, SyncSubAssemblies,
    )

- `DName1` / `DName2` 是方向參考的**尺寸名稱字串**（例如 `"D1@草圖1"`），
  不是特徵物件；若要用基準軸／邊，需先選取並改傳空字串
- `Spacing1` / `Offset1` 單位公尺

`IFeatureManager::FeatureCircularPattern5`（14 參數）::

    FeatureCircularPattern5(
        Number, Spacing, FlipDirection, DName, GeometryPattern,
        EqualSpacing, VaryInstance, SyncSubAssemblies,
        BDir2, BSymmetric, Number2, Spacing2, DName2, EqualSpacing2,
    )

- `DName` 是陣列軸的名稱字串（例如 `"基準軸1"`）
- `Spacing` 單位是**弧度**

`IFeatureManager::InsertMirrorFeature2`（5 參數）::

    InsertMirrorFeature2(BMirrorBody, BGeometryPattern, BMerge, BKnit, ScopeOptions)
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

PATTERN_TIMEOUT = 180

#: 選取 mark 約定（實測）
MARK_SEED = 1     # 要複製的特徵
MARK_REFERENCE = 2  # 方向／軸／鏡射面

#: 實測 SW 2024 SP5：`FeatureLinearPattern5` / `FeatureCircularPattern5`
#: 經由 COM 自動化呼叫時**一律回傳 `None` 且不會建立特徵**（特徵數前後相同）。
#: 已排除的變因：方向參考（基準面／基準軸／實體邊／草圖建構線／None）、
#: 舊版 API（`FeatureLinearPattern` / `...3` / `...4`）、`SelectByID2` 選取、
#: 尺寸名稱 `DName1`、`CtrlByNum` / `HasOffset` / `GeometryPattern` 各種組合、
#: 視窗可見性。同家族的 `InsertMirrorFeature2` 則正常，故非整個
#: `IFeatureManager` 失效。需要陣列時請改用 `mirror_features` 或逐一
#: `extrude` / `cut_extrude` 建立。
LINEAR_PATTERN_UNAVAILABLE = (
    "FeatureLinearPattern5 未建立特徵；SW 2024 SP5 的 CreateDefinition fallback "
    "也已真機確認會讓 SolidWorks 停止回應，因此基於安全考量停用。"
    "請改用 mirror_features 或逐一建立特徵"
)
CIRCULAR_PATTERN_UNAVAILABLE = (
    "FeatureCircularPattern5 未建立特徵；不嘗試會讓 SolidWorks 停止回應的 "
    "CreateDefinition fallback。請改用 mirror_features 或逐一建立特徵"
)


def _resolve_seed_features(doc: Any, names: list[str] | None) -> list[Any]:
    """找出要複製的特徵；省略時取最後一個非基準面特徵。"""
    if names:
        features = []
        for name in names:
            feature = find_feature(doc, str(name).strip())
            if feature is None:
                raise SWError(f"找不到特徵 {name!r}")
            features.append(feature)
        return features

    modeling = [
        feature
        for feature in feature_list(doc)
        if (feature.GetTypeName2() or "") not in SYSTEM_FEATURE_TYPES
    ]
    if not modeling:
        raise SWError("零件中沒有可複製的特徵；請先建立伸拉／除料等特徵")
    return [modeling[-1]]


def _select_seeds(doc: Any, features: list[Any]) -> list[str]:
    """以 mark 1 選取要複製的特徵。"""
    clear_selection(doc)
    names = []
    for feature in features:
        if not feature.Select2(False if not names else True, MARK_SEED):
            raise SWError(f"無法選取特徵 {feature_name(feature)!r}")
        names.append(feature_name(feature) or "")
    return names


def _feature_count(doc: Any) -> int:
    return len(feature_list(doc))


def _linear_pattern(
    file_path: str | None,
    feature_names: list[str] | None,
    count: int,
    spacing: float,
    direction: str,
    reverse: bool,
    count2: int,
    spacing2: float,
    direction2: str | None,
    geometry_pattern: bool,
) -> dict:
    resolved = resolve_document(file_path)
    doc = resolved["doc"]
    require_part(doc)
    model_doc(doc)

    if count is None or int(count) < 2:
        raise SWError(f"第一方向數量至少為 2，收到 {count!r}")
    if spacing is None or float(spacing) <= 0:
        raise SWError(f"第一方向間距必須為正數，收到 {spacing!r}")

    seeds = _resolve_seed_features(doc, feature_names)
    before = _feature_count(doc)
    seed_names = _select_seeds(doc, seeds)

    # 方向 1：先選參考幾何（基準面／邊），再讓 SolidWorks 用它的法向
    direction_info = _select_direction(doc, direction, append=True)

    second = int(count2 or 0) >= 2
    direction2_info = None
    if second:
        if not direction2 or str(direction2).strip().lower() in ("auto", ""):
            raise SWError("雙向陣列需要指定第二方向（direction2）")
        direction2_info = _select_direction(doc, direction2, append=True)

    fm = feature_manager(doc)
    feature = fm.FeatureLinearPattern5(
        int(count),                       # Num1
        float(spacing) * MM,              # Spacing1（公尺）
        int(count2) if second else 1,     # Num2
        float(spacing2) * MM if second else 0.0,  # Spacing2
        bool(reverse),                    # FlipDir1
        False,                            # FlipDir2
        "",                               # DName1：改用已選取的參考幾何
        "",                               # DName2
        bool(geometry_pattern),           # GeometryPattern
        False,                            # VaryInstance
        False, False,                     # HasOffset1 / HasOffset2
        True, True,                       # CtrlByNum1 / CtrlByNum2
        False, False,                     # FromCentroid1 / 2
        False, False,                     # RevOffset1 / RevOffset2
        0.0, 0.0,                         # Offset1 / Offset2
        False,                            # D2PatternSeedOnly
        False,                            # SyncSubAssemblies
    )
    after = _feature_count(doc)
    created = feature is not None or after > before
    warnings = [] if created else [LINEAR_PATTERN_UNAVAILABLE]

    return {
        "file_path": resolved["path"],
        "source": resolved["source"],
        "operation": "linear_pattern",
        "created": created,
        "feature": feature_name(feature),
        "seed_features": seed_names,
        "count": int(count),
        "spacing_mm": rnd(spacing, 6),
        "count2": int(count2) if second else None,
        "spacing2_mm": rnd(spacing2, 6) if second else None,
        "direction": direction_info,
        "direction2": direction2_info,
        "feature_count_before": before,
        "feature_count_after": after,
        "warnings": warnings,
    }


def _select_direction(doc: Any, direction: str, append: bool) -> dict:
    """選取方向參考（基準面／基準軸／邊），回傳描述。"""
    key = (direction or "").strip()
    if not key:
        raise SWError("需要指定方向參考（direction），例如 top / right / front 或基準軸名稱")

    lowered = key.lower()
    if lowered in ("front", "top", "right") or "基準面" in key or "Plane" in key:
        try:
            plane = find_plane(doc, key)
        except SWError:
            plane = None
        if plane is not None:
            if not plane.Select2(append, MARK_REFERENCE):
                raise SWError(f"無法選取方向參考平面 {key!r}")
            return {
                "kind": "plane",
                "name": feature_name(plane),
            }

    # 其餘一律當特徵名稱（基準軸、草圖線段所在的邊等）
    feature = find_feature(doc, key)
    if feature is None:
        raise SWError(
            f"找不到方向參考 {key!r}；可用 front/top/right、基準面名稱、"
            f"或基準軸／參考特徵名稱"
        )
    if not feature.Select2(append, MARK_REFERENCE):
        raise SWError(f"無法選取方向參考 {key!r}")
    return {
        "kind": "feature",
        "name": feature_name(feature),
    }


def _circular_pattern(
    file_path: str | None,
    feature_names: list[str] | None,
    count: int,
    angle: float,
    axis: str,
    equal_spacing: bool,
    reverse: bool,
    geometry_pattern: bool,
) -> dict:
    resolved = resolve_document(file_path)
    doc = resolved["doc"]
    require_part(doc)
    model_doc(doc)

    if count is None or int(count) < 2:
        raise SWError(f"數量至少為 2，收到 {count!r}")
    if angle is None or float(angle) <= 0:
        raise SWError(f"角度必須為正數，收到 {angle!r}")

    seeds = _resolve_seed_features(doc, feature_names)
    before = _feature_count(doc)
    seed_names = _select_seeds(doc, seeds)

    axis_info = _select_axis(doc, axis)

    fm = feature_manager(doc)
    feature = fm.FeatureCircularPattern5(
        int(count),                       # Number
        math.radians(float(angle)),       # Spacing（弧度）
        bool(reverse),                    # FlipDirection
        axis_info["name"] or "",          # DName：軸的名稱
        bool(geometry_pattern),           # GeometryPattern
        bool(equal_spacing),              # EqualSpacing
        False,                            # VaryInstance
        False,                            # SyncSubAssemblies
        False,                            # BDir2
        False,                            # BSymmetric
        1,                                # Number2
        0.0,                              # Spacing2
        "",                               # DName2
        False,                            # EqualSpacing2
    )
    after = _feature_count(doc)
    created = feature is not None or after > before
    warnings = [] if created else [CIRCULAR_PATTERN_UNAVAILABLE]

    return {
        "file_path": resolved["path"],
        "source": resolved["source"],
        "operation": "circular_pattern",
        "created": created,
        "feature": feature_name(feature),
        "seed_features": seed_names,
        "count": int(count),
        "angle_deg": rnd(angle, 6),
        "equal_spacing": bool(equal_spacing),
        "axis": axis_info,
        "feature_count_before": before,
        "feature_count_after": after,
        "warnings": warnings,
    }


def _select_axis(doc: Any, axis: str) -> dict:
    """選取環狀陣列軸。

    可用：基準軸特徵名稱（`基準軸1`）、`InsertAxis2` 建立的軸、或
    既有的圓柱面（若特徵名稱找不到，會試著找基準面以外的參考特徵）。
    """
    key = (axis or "").strip()
    if not key:
        raise SWError("需要指定陣列軸（axis），例如基準軸名稱")

    feature = find_feature(doc, key)
    if feature is not None:
        if not feature.Select2(True, MARK_REFERENCE):
            raise SWError(f"無法選取陣列軸 {key!r}")
        return {
            "name": feature_name(feature),
            "kind": "feature",
        }

    # 名稱對不上時，退而求其次找型別為 RefAxis 的第一個特徵
    for candidate in feature_list(doc):
        if (candidate.GetTypeName2() or "") in ("RefAxis", "Axis"):
            if candidate.Select2(True, MARK_REFERENCE):
                return {
                    "name": feature_name(candidate),
                    "kind": "auto_axis",
                }
    raise SWError(
        f"找不到陣列軸 {key!r}；請先用 insert_axis 建立基準軸，"
        f"或傳入既有基準軸名稱"
    )


def _mirror(
    file_path: str | None,
    feature_names: list[str] | None,
    plane: str,
    mirror_body: bool,
    merge: bool,
    knit: bool,
) -> dict:
    resolved = resolve_document(file_path)
    doc = resolved["doc"]
    require_part(doc)
    model_doc(doc)

    seeds = _resolve_seed_features(doc, feature_names)
    before = _feature_count(doc)

    # 關鍵：先選特徵（mark 1），再選鏡射面（mark 2）
    clear_selection(doc)
    seed_names = []
    for index, feature in enumerate(seeds):
        if not feature.Select2(index > 0, MARK_SEED):
            raise SWError(f"無法選取特徵 {feature_name(feature)!r}")
        seed_names.append(feature_name(feature) or "")

    plane_feature = find_plane(doc, plane)
    if not plane_feature.Select2(True, MARK_REFERENCE):
        raise SWError(f"無法選取鏡射面 {feature_name(plane_feature)!r}")

    fm = feature_manager(doc)
    feature = fm.InsertMirrorFeature2(
        bool(mirror_body),   # BMirrorBody
        False,               # BGeometryPattern
        bool(merge),         # BMerge
        bool(knit),          # BKnit：與原有實體熔接
        0,                   # ScopeOptions
    )

    after = _feature_count(doc)
    created = feature is not None or after > before
    return {
        "file_path": resolved["path"],
        "source": resolved["source"],
        "operation": "mirror",
        "created": created,
        "feature": feature_name(feature),
        "seed_features": seed_names,
        "mirror_plane": feature_name(plane_feature),
        "mirror_body": bool(mirror_body),
        "feature_count_before": before,
        "feature_count_after": after,
        "warnings": [] if created else [
            "InsertMirrorFeature2 回傳 None：特徵必須以 mark 1 選取、"
            "鏡射面以 mark 2 選取；也要確認鏡射面不是特徵本身所在的平面"
        ],
    }


def register_tools(mcp: FastMCP, sw: SWConnection) -> None:
    async def _dispatch(func, *args, **kwargs):
        try:
            return await sw.execute(func, *args, timeout=PATTERN_TIMEOUT, **kwargs)
        except SWError as exc:
            raise ToolError(str(exc)) from exc
        except Exception as exc:  # noqa: BLE001
            raise ToolError(f"未預期錯誤: {exc}") from exc

    @mcp.tool()
    async def linear_pattern(
        file_path: str | None = None,
        feature_names: list[str] | None = None,
        count: int = 2,
        spacing: float = 20.0,
        direction: str = "right",
        reverse: bool = False,
        count2: int = 0,
        spacing2: float = 0.0,
        direction2: str | None = None,
        geometry_pattern: bool = False,
    ) -> str:
        """把特徵沿直線方向複製（單位：公釐）。

        Args:
            file_path: 零件路徑；省略則用作用中文件。
            feature_names: 要複製的特徵名稱清單；省略則複製最後一個特徵。
            count: 第一方向數量（含本體，至少 2）。
            spacing: 第一方向間距（公釐）。
            direction: 方向參考，可用 "front"/"top"/"right"、
                基準面名稱或基準軸名稱。
            reverse: 反向複製。
            count2: 第二方向數量；0 表示單向。
            spacing2: 第二方向間距（公釐）。
            direction2: 第二方向參考（count2 >= 2 時必填）。
            geometry_pattern: 使用「幾何陣列」而非「特徵陣列」。

        Returns:
            JSON 字串，含特徵名稱與特徵數變化。
        """
        result = await _dispatch(
            _linear_pattern,
            file_path,
            feature_names,
            count,
            spacing,
            direction,
            reverse,
            count2,
            spacing2,
            direction2,
            geometry_pattern,
        )
        return json.dumps(result, ensure_ascii=False)

    @mcp.tool()
    async def circular_pattern(
        file_path: str | None = None,
        feature_names: list[str] | None = None,
        count: int = 4,
        angle: float = 360.0,
        axis: str = "基準軸1",
        equal_spacing: bool = True,
        reverse: bool = False,
        geometry_pattern: bool = False,
    ) -> str:
        """把特徵繞軸環狀複製（單位：度）。

        軸必須是既有的基準軸／參考軸；請先用 insert_axis 建立。

        Args:
            file_path: 零件路徑；省略則用作用中文件。
            feature_names: 要複製的特徵名稱清單；省略則複製最後一個特徵。
            count: 數量（含本體，至少 2）。
            angle: 總角度（度）。
            axis: 陣列軸名稱（如 "基準軸1"）。
            equal_spacing: 是否等角分布。
            reverse: 反轉方向。
            geometry_pattern: 使用幾何陣列。

        Returns:
            JSON 字串，含特徵名稱與特徵數變化。
        """
        result = await _dispatch(
            _circular_pattern,
            file_path,
            feature_names,
            count,
            angle,
            axis,
            equal_spacing,
            reverse,
            geometry_pattern,
        )
        return json.dumps(result, ensure_ascii=False)

    @mcp.tool()
    async def mirror_features(
        file_path: str | None = None,
        feature_names: list[str] | None = None,
        plane: str = "right",
        mirror_body: bool = False,
        merge: bool = True,
        knit: bool = True,
    ) -> str:
        """把特徵（或整個實體）鏡射到基準面另一側。

        內部已經處理好選取 mark（特徵 mark 1、鏡射面 mark 2），
        這是 SolidWorks 建立鏡射特徵的必要條件。

        Args:
            file_path: 零件路徑；省略則用作用中文件。
            feature_names: 要鏡射的特徵名稱清單；省略則鏡射最後一個特徵。
            plane: 鏡射基準面，可用 "front"/"top"/"right" 或平面名稱。
            mirror_body: True 時改為鏡射整個實體。
            merge: 是否合併實體。
            knit: 是否與原有實體熔接成單一實體。

        Returns:
            JSON 字串，含特徵名稱與特徵數變化。
        """
        result = await _dispatch(
            _mirror,
            file_path,
            feature_names,
            plane,
            mirror_body,
            merge,
            knit,
        )
        return json.dumps(result, ensure_ascii=False)
