"""SolidWorks early-binding 輔助 — 讓寫入類 tool 能呼叫真正的建模 API。

## 為什麼需要這個模組

SolidWorks 的 type library 無法用 `gencache.EnsureDispatch` 自動產生
（`This COM object can not automate the makepy process`），因此
`sw_connection` 連線時會退回流用 late-binding。late-binding 對唯讀查詢
夠用，但**建模類 API 幾乎全部失效**：

- `IFeatureManager::FeatureExtrusion3` 等 20+ 參數的方法在 late-binding 下
  直接 `-2147352571 類型不符`
- `doc.FirstFeature()` 回傳的 `IDispatch` 無法再往下呼叫 `GetNextFeature`
- `IFace2` / `IEdge` 上根本沒有 `Select2`（要重新 QueryInterface 成 `IEntity`）

這裡的做法是 **手動產生 gen_py 模組**，再用 `QueryInterface` 把
late-bound 物件「升級」成 early-bound 介面。

## 執行緒限制

`M`（gen_py 模組）本身是純 Python 程式碼，跨執行緒匯入沒問題；
但**綁定出來的 COM 物件只能在其 Worker Thread 使用**。因此
`gen_module()` / `bind()` 只能在 `sw.execute()` 派送的函式內呼叫。

## 實測簽章（SW 2024 SP5, RevisionNumber 32.5.0）

| 方法 | 參數數 | 備註 |
|---|---|---|
| `FeatureManager.FeatureExtrusion3` | 23 | D1/D2 以公尺計 |
| `FeatureManager.FeatureCut4` | 27 | |
| `FeatureManager.FeatureRevolve2` | 20 | 草圖**不可碰觸旋轉軸** |
| `FeatureManager.FeatureFillet3` | 14 | `Radii[0]` 必須等於 R1 |
| `ModelDoc2.InsertFeatureChamfer` | 8 | |
| `ModelDoc2.InsertFeatureShell` | 2 | 需先選面 |
| `FeatureManager.FeatureLinearPattern5` | 22 | |
| `FeatureManager.FeatureCircularPattern5` | 14 | |
| `FeatureManager.InsertMirrorFeature2` | 5 | 特徵 mark 1、鏡射面 mark 2 |
| `ModelDoc2.InsertRefPlane` | 6 | |
| `AssemblyDoc.AddComponent5` | 7 | **零件必須已開啟** |
| `AssemblyDoc.AddMate5` | 14 | 回傳 `(IMate2, error)` |
| `AssemblyDoc.ToolsCheckInterference2` | 3 | 元件陣列需原始 `IDispatch` |
"""

from __future__ import annotations

import importlib
import logging
from typing import Any

try:  # pragma: no cover - 非 SW 主機時 pywin32 不存在
    import pythoncom
except ImportError:  # pragma: no cover
    pythoncom = None

logger = logging.getLogger(__name__)

#: SldWorks type library 的 LIBID（SW 2024、SW 2021 皆相同）
SLDWORKS_TYPELIB_LIBID = "{83A33D31-27C5-11CE-BFD4-00400513BB57}"

#: gen_py 模組名（LIBID **去掉大括號** + `x0x` + 主次版本），
#: 例如 `win32com.gen_py.83A33D31-27C5-11CE-BFD4-00400513BB57x0x32x0`
_GEN_MODULE_TEMPLATE = "win32com.gen_py.{libid}x0x{major}x{minor}"


def _module_key(libid: str, major: int, minor: int) -> str:
    return _GEN_MODULE_TEMPLATE.format(
        libid=libid.strip("{}").upper().replace("{", ""),
        major=major,
        minor=minor,
    )

#: 建模 API 需要較長的預設逾時（秒）
BUILD_TIMEOUT = 120

_module: Any = None


class BindingError(RuntimeError):
    """無法建立 early-binding 介面。"""


def gen_module() -> Any:
    """回傳 SldWorks 的 gen_py 模組（內含 `ISldWorks`、`IFeatureManager` 等）。

    第一次呼叫時若快取不存在，會用 type library 手動產生。之後直接匯入。
    產生與匯入都很便宜（實測 0.05 s），但**只在 Worker Thread 呼叫**，
    因為後續綁定出來的物件不能跨執行緒。
    """
    global _module
    if _module is not None:
        return _module

    try:
        import pythoncom
        from win32com.client import makepy
    except ImportError as exc:  # pragma: no cover - 非 SW 主機
        raise BindingError(f"pywin32 不可用: {exc}") from exc

    last_error: Exception | None = None
    for major, minor in ((32, 0), (30, 0), (31, 0), (29, 0)):
        name = _module_key(SLDWORKS_TYPELIB_LIBID, major, minor)
        try:
            _module = importlib.import_module(name)
            logger.debug("early-binding 模組: %s", name)
            return _module
        except ImportError as exc:
            last_error = exc

    # 快取不存在（或版本不同）：手動從 type library 產生
    tlb = _find_typelib()
    if tlb is None:
        raise BindingError(
            "找不到 sldworks.tlb，且 gen_py 快取不存在；"
            "請在有 SolidWorks 的主機上啟動一次，或設定 SLDWORKS_TLB 環境變數"
        )
    try:
        tlb_handle = pythoncom.LoadTypeLib(tlb)
        makepy.GenerateFromTypeLibSpec(tlb_handle)
        info = tlb_handle.GetLibAttr()
        name = _module_key(str(info[0]), int(info[3]), int(info[4]))
        _module = importlib.import_module(name)
        logger.info("已產生 early-binding 模組: %s", name)
        return _module
    except Exception as exc:  # noqa: BLE001
        raise BindingError(
            f"無法載入 SolidWorks type library（{tlb}）: {exc}"
        ) from exc or last_error


def _find_typelib() -> str | None:
    """找出 sldworks.tlb 的路徑（環境變數 → 常見安裝位置 → 註冊機碼）。"""
    import os
    from pathlib import Path

    env = os.environ.get("SLDWORKS_TLB")
    if env and Path(env).is_file():
        return env

    candidates: list[Path] = []
    sw_exe = os.environ.get("SLDWORKS_EXE")
    if sw_exe:
        candidates.append(Path(sw_exe).parent / "sldworks.tlb")
    for root in ("C:\\Program Files\\SOLIDWORKS Corp", "D:\\SW24"):
        base = Path(root)
        if base.is_dir():
            candidates.extend(base.glob("*/sldworks.tlb"))
            candidates.extend(base.glob("sldworks.tlb"))

    # 最後再從執行中的 SolidWorks 行程位置推（安裝路徑不一定在常見位置）
    try:
        import win32com.client

        app = win32com.client.Dispatch("SldWorks.Application")
        exe = str(app.GetExecutablePath or "")
        if exe:
            candidates.append(Path(exe).parent / "sldworks.tlb")
    except Exception:  # noqa: BLE001 - SolidWorks 未執行時忽略
        pass

    for path in candidates:
        if path.is_file():
            return str(path)
    return None


def is_bound(obj: Any, interface: Any) -> bool:
    """`obj` 是否已經是 `interface` 的 early-bound 實例。"""
    return isinstance(obj, interface)


def _rebind(obj: Any, interface: Any) -> Any:
    """實際的 QueryInterface 繫結。`bind()` 對已綁定物件會走這裡。"""
    if pythoncom is None:  # pragma: no cover - 非 SW 主機
        return obj
    try:
        ole = obj._oleobj_ if hasattr(obj, "_oleobj_") else obj
        return interface(ole.QueryInterface(pythoncom.IID_IDispatch))
    except Exception as exc:  # noqa: BLE001
        raise BindingError(
            f"無法綁定 {getattr(interface, '__name__', interface)}: {exc}"
        ) from exc


def bind(obj: Any, interface: Any) -> Any:
    """把 late-bound COM 物件轉成指定的 early-bound 介面。

    `interface` 是 gen_py 模組裡的介面類別，例如 `M.IFeatureManager`。
    傳入 None 時回傳 None（方便串接可選物件）。

    已經綁定過的物件（或本來就是該介面的實例）原樣回傳：`IModelDoc2` 這類
    介面沒有 `QueryInterface`，把它再丟回 `interface(...)` 會拿到非 IDispatch
    的東西而拋 `BindingError`。截圖流程正是這樣：`_ensure_shaded()` 綁過之後，
    工具若再 `bind()` 一次就會炸。

    非 COM 物件（例如測試用的 mock、或 `_oleobj_` 不是 COM 指標時）也原樣
    回傳，讓呼叫端可以直接使用既有的 Python 物件。
    """
    if obj is None or is_bound(obj, interface):
        return obj
    ole = obj._oleobj_ if hasattr(obj, "_oleobj_") else obj
    if not hasattr(ole, "QueryInterface"):
        return obj
    if is_bound(ole, interface):
        return ole
    return _rebind(obj, interface)


def bind_varray(items: list) -> Any:
    """把 COM 物件清單包成「原始 IDispatch 指標陣列」。

    `IAssemblyDoc::ToolsCheckInterference2` 的元件參數在 gen_py 裡宣告成
    `VT_DISPATCH | VT_BYREF`；直接傳 Python tuple 會被 pywin32 包成
    `VT_DISPATCH`（非 byref），SolidWorks 回 `-2147352563 記憶體已鎖定`。
    改傳 `_oleobj_`（原始 PyIDispatch）陣列就正常。
    """
    import pythoncom
    import win32com.client

    raws = [getattr(item, "_oleobj_", item) for item in items]
    return win32com.client.VARIANT(
        pythoncom.VT_ARRAY | pythoncom.VT_DISPATCH, raws
    )


def feature_list(doc: Any, limit: int = 500) -> list[Any]:
    """回傳文件特徵樹的 early-bound `IFeature` 清單（依順序）。"""
    module = gen_module()
    features: list[Any] = []
    seen: set[int] = set()
    # doc 可能來自 late-binding（NewDocument / GetOpenDocumentByName），
    # 先綁成 IModelDoc2 才能呼叫 FirstFeature，否則 -2147352573 「找不到成員」
    model = bind(doc, module.IModelDoc2)
    feature = bind(model.FirstFeature(), module.IFeature)
    while feature is not None and len(features) < limit:
        # 防護：`GetNextFeature()` 若回指已走過的節點（COM 異常或 mock 環境下
        # 會無限回傳同一個物件），必須停下來，否則會無限成長吃光記憶體
        key = id(getattr(feature, "_oleobj_", feature))
        if key in seen:
            break
        seen.add(key)
        features.append(feature)
        next_feature = feature.GetNextFeature()
        if next_feature is None:
            break
        feature = bind(next_feature, module.IFeature)
    return features


def find_features_by_type(doc: Any, type_name: str) -> list[Any]:
    """依 `IFeature::GetTypeName2` 找特徵（例如 `RefPlane`、`Sketch`）。"""
    return [
        feature
        for feature in feature_list(doc)
        if (feature.GetTypeName2() or "") == type_name
    ]


def find_feature_by_name(doc: Any, name: str) -> Any:
    """依名稱找特徵；找不到回 None。"""
    for feature in feature_list(doc):
        try:
            if feature.Name == name:
                return feature
        except Exception:  # noqa: BLE001
            continue
    return None


def select(obj: Any, append: bool = False, mark: int = 0) -> bool:
    """選取任意模型物件。

    `IFace2` / `IEdge` / `IVertex` 本身沒有 `Select2`，要重新綁成 `IEntity`；
    `IFeature` 直接有 `Select2`。這裡自動判斷。
    """
    module = gen_module()
    try:
        entity = bind(obj, module.IEntity)
    except BindingError:
        entity = None
    if entity is not None:
        try:
            return bool(entity.Select2(append, mark))
        except Exception:  # noqa: BLE001
            logger.debug("IEntity.Select2 失敗，改用原生 Select2", exc_info=True)
    try:
        return bool(obj.Select2(append, mark))
    except Exception:  # noqa: BLE001
        logger.debug("Select2 失敗", exc_info=True)
        return False


def bounding_box(obj: Any) -> list[float] | None:
    """回傳物件的軸對齊包圍盒 `[xmin,ymin,zmin,xmax,ymax,zmax]`（公尺）。

    面（`IFace2`）有 `GetBox`；**邊（`IEdge`）沒有** `GetBox`，要改用
    `GetStartVertex` / `GetEndVertex` 的 `IVertex::GetPoint`，弧或曲線則
    取 `GetCurveParams` 的前 6 個數（兩個端點）當近似包圍盒。
    """
    from tools.query_common import to_list

    get_box = getattr(obj, "GetBox", None)
    if get_box is not None:
        values = to_list(get_box())
        if len(values) == 6:
            try:
                return [float(v) for v in values]
            except (TypeError, ValueError):
                pass
    return _edge_box(obj)


def _edge_box(edge: Any) -> list[float] | None:
    """用邊的端點（或曲線參數的兩端）算出包圍盒。"""
    points: list[tuple[float, float, float]] = []
    for getter in ("GetStartVertex", "GetEndVertex"):
        try:
            vertex = getattr(edge, getter)()
            point = bind(vertex, gen_module().IVertex).GetPoint()
            points.append((float(point[0]), float(point[1]), float(point[2])))
        except Exception:  # noqa: BLE001
            continue
    if len(points) == 2:
        return _box_from_points(points)
    try:
        params = to_list(edge.GetCurveParams())
    except Exception:  # noqa: BLE001
        return None
    if len(params) < 6:
        return None
    try:
        return _box_from_points(
            [
                (float(params[0]), float(params[1]), float(params[2])),
                (float(params[3]), float(params[4]), float(params[5])),
            ]
        )
    except (TypeError, ValueError):
        return None


def _box_from_points(points: list[tuple[float, float, float]]) -> list[float]:
    lows = [min(p[i] for p in points) for i in range(3)]
    highs = [max(p[i] for p in points) for i in range(3)]
    return lows + highs


def box_center_z(box: list[float] | None) -> float | None:
    if not box:
        return None
    return (box[2] + box[5]) / 2.0


def plane_params(entity: Any) -> tuple[list[float], float] | None:
    """平面面／基準面的 (法向量, 偏移)。非平面回 None。"""
    module = gen_module()
    surface = getattr(entity, "GetSurface", None)
    if surface is None:
        return None
    try:
        surf = bind(entity.GetSurface(), module.ISurface)
    except BindingError:
        return None
    if surf is None:
        return None
    try:
        if not surf.IsPlane():
            return None
        params = list(surf.PlaneParams)
    except Exception:  # noqa: BLE001
        return None
    if len(params) < 4:
        return None
    return [float(params[0]), float(params[1]), float(params[2])], float(params[3])
