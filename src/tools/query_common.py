"""查詢類工具共用的轉換與格式化 helper。

Tier 1 的工具都是「讀取 + 轉成純 JSON」，這裡集中處理：
- COM 回傳的 tuple/VARIANT 陣列轉 list
- 數值四捨五入（避免 JSON 出現 0.30000000000000004 這類雜訊）
- COM late-binding 屬性可能不存在時的容錯讀取
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

# 尺寸類保留 6 位小數（公尺制下約 1 微米仍有區分度）
LENGTH_DIGITS = 6
# 質量、體積、面積同理
VALUE_DIGITS = 9


def to_list(value: Any) -> list:
    """把 COM 回傳的 tuple / SAFEARRAY / None 統一轉成 list。

    注意：late-binding 下若把「方法」當屬性讀到，會拿到 bound method；
    這類物件不可迭代（迭代會無限展開），必須直接視為單一值。
    """
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return list(value)
    if callable(value):  # bound method / function：不可迭代
        return [value]
    try:
        return list(value)
    except TypeError:
        return [value]


def rnd(value: Any, digits: int = VALUE_DIGITS) -> float | None:
    """四捨五入；非數值或轉換失敗回傳 None。"""
    if value is None:
        return None
    try:
        return round(float(value), digits)
    except (TypeError, ValueError):
        return None


def rnd_list(values: Any, digits: int = LENGTH_DIGITS) -> list[float | None]:
    return [rnd(v, digits) for v in to_list(values)]


# IMeasure 對「本次量測不適用」的欄位保持 -1，不應當成實際量測值
SW_UNSET = -1.0


def measure_value(value: Any, digits: int = LENGTH_DIGITS) -> float | None:
    """量測屬性取值；哨兵值 -1 轉成 None。"""
    number = rnd(value, digits)
    if number is None or number <= SW_UNSET:
        return None
    return number


def safe_get(obj: Any, name: str, default: Any = None) -> Any:
    """讀取 COM 屬性，失敗時回傳 default。

    late-binding 下部分成員不存在或會拋 com_error，查詢類工具不應因此整體失敗。
    """
    if obj is None:
        return default
    try:
        return getattr(obj, name)
    except Exception as exc:  # noqa: BLE001 - COM 例外種類繁多
        logger.debug("讀取 %s 失敗: %s", name, exc)
        return default


def safe_call(obj: Any, name: str, *args: Any, default: Any = None) -> Any:
    """呼叫 COM 方法，失敗時回傳 default。"""
    if obj is None:
        return default
    try:
        return getattr(obj, name)(*args)
    except Exception as exc:  # noqa: BLE001
        logger.debug("呼叫 %s 失敗: %s", name, exc)
        return default


def safe_get_or_call(obj: Any, name: str, *args: Any, default: Any = None) -> Any:
    """先當屬性讀，讀不到才當方法呼叫。

    late binding 下同名成員在不同版本可能是屬性也可能是方法，例如
    `ISheet::GetName` 在 SW 2024 是**屬性**（讀出字串），把字串當方法呼叫
    會拋 TypeError；反之亦然。這個函式兩種都試。
    """
    if obj is None:
        return default
    try:
        value = getattr(obj, name)
    except Exception as exc:  # noqa: BLE001
        logger.debug("讀取 %s 失敗: %s", name, exc)
        return default
    if not callable(value):
        return value
    try:
        return value(*args)
    except Exception as exc:  # noqa: BLE001
        logger.debug("呼叫 %s 失敗: %s", name, exc)
        return default


def box_to_dict(box: Any) -> dict | None:
    """把 6 元素 box（xmin,ymin,zmin,xmax,ymax,zmax）轉成尺寸與中心。

    SolidWorks 的 IBody2::GetBodyBox 回傳的是模型座標（公尺）。
    """
    values = to_list(box)
    if len(values) != 6:
        return None
    try:
        xmin, ymin, zmin, xmax, ymax, zmax = (float(v) for v in values)
    except (TypeError, ValueError):
        return None

    return {
        "min": [rnd(xmin), rnd(ymin), rnd(zmin)],
        "max": [rnd(xmax), rnd(ymax), rnd(zmax)],
        "size": [rnd(xmax - xmin), rnd(ymax - ymin), rnd(zmax - zmin)],
        "center": [
            rnd((xmin + xmax) / 2),
            rnd((ymin + ymax) / 2),
            rnd((zmin + zmax) / 2),
        ],
    }
