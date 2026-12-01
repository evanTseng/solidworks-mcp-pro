"""Tier 3.6：組立件寫入操作 — 加入元件、固定／釋放、配合、爆炸視圖。

## 實測重點（SW 2024 SP5）

### 加入元件

`IAssemblyDoc::AddComponent5(CompName, ConfigOption, NewConfigName,
UseConfigForPartReferences, ExistingConfigName, X, Y, Z)`

**零件必須先由 SolidWorks 開啟**。若零件沒開，再加上它只是磁碟上的一個檔案，
`AddComponent5` 會**靜默回傳 `None`**（不拋例外、不建立元件），非常容易誤判。
因此本模組在加入前一定先 `OpenDoc6(..., swOpenDocOptions_Silent)`，
加入後再把該零件視窗關掉（不動使用者原本開著的文件）。

### 配合

`IAssemblyDoc::AddMate5(...)` 共 **14 個實際參數**，回傳
`(IMate2, ErrorStatus)`。注意 `pywin32` 的 early-binding 簽章裡還有一個
`ErrorStatus` **byref out 參數**顯示為 `PyOleMissing`——它由 pywin32 自動供給，
**不要自己傳**，多傳一個會得到 `int() argument must be ... not 'VARIANT'`。

呼叫前必須恰好選取 **兩個** 實體（面／邊／基準面），否則回傳 error。

### 爆炸視圖

- `CreateExplodedView()`、`ShowExploded2(show, name)`、`GetExplodedViewNames()` 都可用
- **`IConfiguration::AddExplodeStep2` 一律失敗**（回 `(None, 3)`），各種方向索引／
  反向／旋轉軸組合都試過；`AddExplodeStep`（4 參數）與 `AddRadialExplodeStep`
  則直接回 `None` 且不建立任何步驟
- `asm.EditExplodeParameters()` / `AutoExplode()` / `ViewExplodeAssembly()` 皆回 `None`

因此**無法透過 COM 建立爆炸步驟**。本模組提供替代方案：
`explode_demo_by_transform()` 用 `IComponent2::SetTransformAndSolve2` 直接
平移元件，做出「看起來像爆炸」的動畫效果，但不會產生真正的爆炸步驟。
"""

from __future__ import annotations

import json
import logging
import os
from typing import Any

from mcp.server.fastmcp import FastMCP

from errors import SWError, ToolError
from sw_binding import bind, feature_list, gen_module, select
from sw_connection import SWConnection
from sw_constants import SW_DOC_ASSEMBLY, SW_OPEN_SILENT
from sw_docs import find_open_document, open_document_by_path, resolve_document
from tools.model_common import (
    MM,
    clear_selection,
    find_plane,
    model_doc,
    require_assembly,
    safe_name,
    selection_manager,
)
from tools.query_common import rnd, to_list

logger = logging.getLogger(__name__)

ASSEMBLY_TIMEOUT = 180

#: 防止損壞的 COM 特徵鏈或測試 mock 無限產生子節點。
MATE_FEATURE_LIMIT = 500

#: `swMateType_e`：AddMate5 的 MateTypeFromEnum
MATE_TYPES = {
    "coincident": 0,
    "concentric": 1,
    "perpendicular": 2,
    "parallel": 3,
    "tangent": 4,
    "distance": 5,
    "angle": 6,
    "lock": 16,
    "symmetric": 17,
    "cam_follower": 13,
    "gear": 10,
    "width": 22,
}

#: `swMateAlign_e`：配合對正方式
MATE_ALIGN = {
    "closest": 0,
    "aligned": 1,
    "anti_aligned": 2,
}

#: `swAddComponentConfigOptions_e`
COMPONENT_CONFIG_OPTIONS = {
    "default": 0,
    "new_config": 1,
    "use_reference": 2,
}


def _components(asm: Any) -> list[Any]:
    """回傳組立件的頂層元件（early-bound `IComponent2`）。"""
    module = gen_module()
    try:
        raw = to_list(asm.GetComponents(False))
    except Exception:  # noqa: BLE001
        return []
    return [bind(item, module.IComponent2) for item in raw]


def _find_component(asm: Any, name: str) -> Any:
    key = str(name).strip()
    components = _components(asm)
    for component in components:
        if safe_name(component) == key:
            return component
    available = [safe_name(c) for c in components]
    raise SWError(f"找不到元件 {key!r}；現有元件：{', '.join(available) or '（無）'}")


def _ensure_part_open(app: Any, path: str) -> None:
    """確認零件已在 SolidWorks 中開啟（`AddComponent5` 的隱含前置條件）。"""
    if find_open_document(app, path) is not None:
        return
    doc, errors, warnings = open_document_by_path(app, path)
    if doc is None:
        raise SWError(
            f"無法開啟零件 {path!r}（錯誤碼 {errors}）；"
            "AddComponent5 需要零件已在 SolidWorks 中開啟"
        )
    if warnings:
        logger.debug("開啟零件 %s 有警告 %s", path, warnings)


def _close_if_opened_by_us(app: Any, path: str) -> None:
    """關閉為了加入元件而暫時開啟的零件（不動使用者原本開著的文件）。"""
    doc = find_open_document(app, path)
    if doc is None:
        return
    title = safe_name(doc)
    if not title:
        return
    try:
        app.CloseDoc(title)
    except Exception:  # noqa: BLE001
        logger.debug("關閉暫存零件 %s 失敗", title, exc_info=True)


def _add_component(
    file_path: str | None,
    part_path: str,
    x: float,
    y: float,
    z: float,
    fix: bool,
    config_name: str | None,
) -> dict:
    resolved = resolve_document(file_path)
    doc = resolved["doc"]
    asm = require_assembly(doc)

    # 純本地檢查先做：路徑不合法時不需要碰 COM（也就無須先取得 app）
    part = os.path.abspath(part_path)
    if not os.path.isfile(part):
        raise SWError(f"零件檔不存在: {part}")

    app = SWConnection.get_instance().get_app()

    was_open = find_open_document(app, part) is not None

    before = len(_components(asm))
    _ensure_part_open(app, part)

    try:
        component = asm.AddComponent5(
            part,                                   # CompName
            0,                                      # ConfigOption：組態
            "",                                     # NewConfigName
            False,                                  # UseConfigForPartReferences
            config_name or "",                      # ExistingConfigName
            float(x) * MM,                          # X（公尺）
            float(y) * MM,                          # Y
            float(z) * MM,                          # Z
        )
    finally:
        if not was_open:
            _close_if_opened_by_us(app, part)

    if component is None:
        raise SWError(
            "AddComponent5 未建立元件：零件必須已在 SolidWorks 中開啟"
            "（本工具已嘗試自動開啟；若零件仍在磁碟上被鎖定請手動開啟後重試）"
        )

    bound = bind(component, gen_module().IComponent2)

    fixed = False
    if fix:
        clear_selection(doc)
        if bound.Select4(False, None, False):
            try:
                asm.FixComponent()
                fixed = bool(bound.IsFixed())
            except Exception as exc:  # noqa: BLE001
                logger.debug("FixComponent 失敗: %s", exc)

    return {
        "file_path": resolved["path"],
        "source": resolved["source"],
        "operation": "add_component",
        "created": True,
        "component": safe_name(bound),
        "part_path": part,
        "position_mm": [rnd(x, 6), rnd(y, 6), rnd(z, 6)],
        "fixed": fixed,
        "component_count_before": before,
        "component_count_after": len(_components(asm)),
    }


def _insert_components(
    file_path: str | None,
    parts: list[dict],
) -> dict:
    """批次加入元件；每個項目是 {path, x, y, z, fix?, config?}。"""
    if not parts:
        raise SWError("需要至少一個零件（parts）")

    results = []
    errors = []
    for index, item in enumerate(parts):
        path = item.get("path") or item.get("part_path")
        if not path:
            errors.append({"index": index, "error": "缺少 path"})
            continue
        try:
            # 讓位置都相對同一個 z/y 基準，allow_absolute=False 時用累加
            x = float(item.get("x", 0.0))
            y = float(item.get("y", 0.0))
            z = float(item.get("z", 0.0))
            results.append(
                _add_component(
                    file_path,
                    str(path),
                    x,
                    y,
                    z,
                    bool(item.get("fix", False)),
                    item.get("config"),
                )
            )
        except SWError as exc:
            errors.append({"index": index, "path": str(path), "error": str(exc)})

    resolved = resolve_document(file_path)
    return {
        "file_path": resolved["path"],
        "source": resolved["source"],
        "operation": "insert_components",
        "inserted": len(results),
        "failed": len(errors),
        "components": results,
        "errors": errors,
        "component_count": len(_components(require_assembly(resolved["doc"]))),
    }


def _fix_components(
    file_path: str | None,
    component_names: list[str] | None,
    fix: bool,
) -> dict:
    resolved = resolve_document(file_path)
    doc = resolved["doc"]
    asm = require_assembly(doc)

    if component_names:
        targets = [_find_component(asm, name) for name in component_names]
    else:
        raise SWError("需要指定要處理的元件名稱（component_names）")

    clear_selection(doc)
    selectable = []
    for index, component in enumerate(targets):
        if component.Select4(index > 0, None, False):
            selectable.append(component)
    if not selectable:
        raise SWError("無法選取任何指定的元件")

    try:
        if fix:
            asm.FixComponent()
        else:
            asm.UnfixComponent()
    except Exception as exc:  # noqa: BLE001
        raise SWError(f"{'FixComponent' if fix else 'UnfixComponent'} 失敗: {exc}") from exc

    changed = [
        {
            "component": safe_name(component),
            "fixed": bool(component.IsFixed()),
            "selected": component in selectable,
        }
        for component in targets
    ]
    return {
        "file_path": resolved["path"],
        "source": resolved["source"],
        "operation": "fix" if fix else "unfix",
        "components": changed,
    }


def _select_mate_entities(doc: Any, references: list[str]) -> list[str]:
    """把一個參考字串解析成模型實體並選取。

    支援：
    - `元件名`：整個元件（用於 fix／移動，不用於配合）
    - `基準面別名/名稱`：front/top/right 或平面名稱
    - `元件名.面:<index>` / `元件名.邊:<index>`：元件裡的第 N 個面／邊
    """
    if len(references) != 2:
        raise SWError(f"配合需要恰好 2 個參考，收到 {len(references)} 個")

    selected = []
    clear_selection(doc)
    for index, ref in enumerate(references):
        entity = _resolve_mate_entity(doc, str(ref).strip())
        if not select(entity, append=index > 0):
            raise SWError(f"無法選取配合參考 {ref!r}")
        selected.append(str(ref))
    return selected


def _resolve_mate_entity(doc: Any, ref: str) -> Any:
    module = gen_module()
    asm = bind(doc, module.IAssemblyDoc)

    # 元件內的面／邊：`name.face:2` 或 `name.face:2`（大小寫不拘）
    lowered = ref.lower()
    for separator in (".face:", ".edge:", ".面:", ".邊:"):
        if separator in lowered:
            component_name, _, index_text = ref.partition(separator)
            component = _find_component(asm, component_name)
            try:
                index = int(index_text)
            except ValueError as exc:
                raise SWError(f"索引不是整數: {index_text!r}") from exc
            is_face = separator in (".face:", ".面:")
            try:
                body = component.GetBodies2(0)[0]
                items = to_list(body.GetFaces() if is_face else body.GetEdges())
            except Exception as exc:  # noqa: BLE001
                raise SWError(f"無法取得元件幾何: {exc}") from exc
            if index < 0 or index >= len(items):
                raise SWError(
                    f"{component_name} 的{'面' if is_face else '邊'}索引 {index} "
                    f"超出範圍（共 {len(items)} 個）"
                )
            return items[index]

    # 基準面
    try:
        return find_plane(doc, ref)
    except SWError:
        pass

    # 元件本身
    try:
        return _find_component(asm, ref)
    except SWError as exc:
        raise SWError(
            f"無法解析配合參考 {ref!r}；可用格式："
            f"基準面名稱（front/top/right）、元件名、"
            f"或 元件名.face:<index> / 元件名.edge:<index>"
        ) from exc


def _add_mate(
    file_path: str | None,
    mate_type: str,
    references: list[str],
    align: str,
    flip: bool,
    distance: float | None,
    angle: float | None,
    lock_rotation: bool,
) -> dict:
    # 先驗證純輸入，避免錯誤請求仍去列舉大型組立件特徵樹。
    if not isinstance(references, (list, tuple)) or len(references) != 2:
        count = len(references) if isinstance(references, (list, tuple)) else 0
        raise SWError(f"配合需要恰好 2 個參考，收到 {count} 個")

    key = (mate_type or "coincident").strip().lower()
    if key not in MATE_TYPES:
        raise SWError(
            f"不支援的配合類型 {mate_type!r}；可用：{', '.join(sorted(MATE_TYPES))}"
        )
    align_key = (align or "closest").strip().lower()
    if align_key not in MATE_ALIGN:
        raise SWError(
            f"不支援的對正方式 {align!r}；可用：{', '.join(sorted(MATE_ALIGN))}"
        )

    if key in ("distance", "angle") and distance is None and angle is None:
        if key == "distance":
            raise SWError("distance 配合需要指定距離（distance，公釐）")
        raise SWError("angle 配合需要指定角度（angle，度）")

    resolved = resolve_document(file_path)
    doc = resolved["doc"]
    asm = require_assembly(doc)

    before = len(_mate_features(doc))
    selected = _select_mate_entities(doc, list(references))

    # 只傳 14 個實際參數；第 15 個 ErrorStatus 是 pywin32 自動供給的 byref out
    result = asm.AddMate5(
        MATE_TYPES[key],                                  # MateTypeFromEnum
        MATE_ALIGN[align_key],                            # AlignFromEnum
        bool(flip),                                       # Flip
        float(distance) * MM if distance is not None else 0.0,  # Distance
        0.0,                                              # DistanceAbsUpperLimit
        0.0,                                              # DistanceAbsLowerLimit
        1.0,                                              # GearRatioNumerator
        1.0,                                              # GearRatioDenominator
        float(angle) if angle is not None else 0.0,       # Angle（度）
        0.0,                                              # AngleAbsUpperLimit
        0.0,                                              # AngleAbsLowerLimit
        False,                                            # ForPositioningOnly
        bool(lock_rotation),                              # LockRotation
        0,                                                # WidthMateOption
    )

    mate, error = _split_mate_result(result)
    after = _mate_features(doc)

    error_text = _mate_error_text(error)
    return {
        "file_path": resolved["path"],
        "source": resolved["source"],
        "operation": "add_mate",
        "created": mate is not None,
        "mate_type": key,
        "references": selected,
        "align": align_key,
        "flip": bool(flip),
        "distance_mm": rnd(distance, 6) if distance is not None else None,
        "angle_deg": rnd(angle, 6) if angle is not None else None,
        "error_status": error,
        "error_text": error_text,
        "mate_count_before": before,
        "mate_count_after": len(after),
        "warnings": [] if mate is not None else [
            f"AddMate5 回傳 error={error}（{error_text}）；"
            f"請確認兩個參考是實體幾何（面／邊／基準面），且幾何關係相容"
        ],
    }


def _split_mate_result(result: Any) -> tuple[Any, int | None]:
    """AddMate5 回傳 `(IMate2, ErrorStatus)`；容錯處理只有單值的狀況。"""
    result = to_list(result)
    if not result:
        return None, None
    if len(result) >= 2:
        return result[0], int(result[1]) if result[1] is not None else None
    return result[0], None


def _mate_error_text(code: int | None) -> str:
    """`swAddMateError_e` 常見碼。"""
    table = {
        0: "成功",
        1: "未知錯誤",
        2: "配合無效",
        3: "選擇無效",
        4: "幾何實體無效",
        5: "實體已完全定義",
        6: "配合過度定義",
        7: "無法建立配合",
    }
    if code is None:
        return "未回報錯誤碼"
    return table.get(code, f"未列入的錯誤碼 {code}")


def _mate_features(doc: Any, limit: int = MATE_FEATURE_LIMIT) -> list[Any]:
    """回傳 MateGroup 下的配合特徵，並防止損壞的 COM 鏈無限循環。"""
    mates: list[Any] = []
    seen: set[int] = set()
    module = gen_module()

    for feature in feature_list(doc, limit=limit):
        if (feature.GetTypeName2() or "") != "MateGroup":
            continue
        sub = bind(feature.GetFirstSubFeature(), module.IFeature)
        while sub is not None and len(mates) < limit:
            key = id(getattr(sub, "_oleobj_", sub))
            if key in seen:
                break
            seen.add(key)
            mates.append(sub)
            next_sub = sub.GetNextSubFeature()
            if next_sub is None:
                break
            sub = bind(next_sub, module.IFeature)
        if len(mates) >= limit:
            logger.warning("配合特徵列舉達安全上限 %s，停止繼續讀取", limit)
            break
    return mates


def _create_exploded_view(file_path: str | None) -> dict:
    resolved = resolve_document(file_path)
    doc = resolved["doc"]
    asm = require_assembly(doc)

    try:
        asm.CreateExplodedView()
    except Exception as exc:  # noqa: BLE001
        raise SWError(f"CreateExplodedView 失敗: {exc}") from exc

    names = to_list(asm.GetExplodedViewNames())
    count = 0
    try:
        count = int(asm.GetExplodedViewCount())
    except Exception:  # noqa: BLE001
        pass

    return {
        "file_path": resolved["path"],
        "source": resolved["source"],
        "operation": "create_exploded_view",
        "created": count > 0,
        "count": count,
        "names": [str(n) for n in names],
        "warnings": [] if count > 0 else ["CreateExplodedView 未產生任何爆炸視圖"],
    }


def _show_exploded(file_path: str | None, show: bool, name: str | None) -> dict:
    resolved = resolve_document(file_path)
    doc = resolved["doc"]
    asm = require_assembly(doc)

    names = [str(n) for n in to_list(asm.GetExplodedViewNames())]
    if not names:
        raise SWError("組立件沒有爆炸視圖；請先呼叫 create_exploded_view")

    target = str(name).strip() if name else names[0]
    if target not in names:
        raise SWError(f"找不到爆炸視圖 {target!r}；現有：{', '.join(names)}")

    ok = False
    try:
        ok = bool(asm.ShowExploded2(bool(show), target))
    except Exception as exc:  # noqa: BLE001
        raise SWError(f"ShowExploded2 失敗: {exc}") from exc

    return {
        "file_path": resolved["path"],
        "source": resolved["source"],
        "operation": "show_exploded" if show else "collapse_exploded",
        "view": target,
        "shown": ok,
        "available": names,
    }


def _explode_steps(file_path: str | None) -> dict:
    """讀出爆炸視圖的爆炸步驟（唯讀；COM 無法新增步驟）。"""
    resolved = resolve_document(file_path)
    doc = resolved["doc"]
    asm = require_assembly(doc)

    names = [str(n) for n in to_list(asm.GetExplodedViewNames())]
    module = gen_module()
    views = []
    for view_name in names:
        record: dict = {"name": view_name, "steps": []}
        try:
            config = bind(doc.ConfigurationManager.ActiveConfiguration, module.IConfiguration)
            step_count = int(config.GetNumberOfExplodeSteps())
            for index in range(step_count):
                step = bind(config.GetExplodeStep(index), module.IExplodeStep)
                if step is None:
                    continue
                item: dict = {}
                try:
                    item["component_count"] = int(step.GetNumOfComponents())
                except Exception:  # noqa: BLE001
                    pass
                try:
                    item["components"] = [
                        str(step.GetComponentName(i + 1))
                        for i in range(int(step.GetNumOfComponents()))
                    ]
                except Exception:  # noqa: BLE001
                    pass
                try:
                    item["direction"] = [rnd(v) for v in to_list(step.GetExplodeDirection())]
                except Exception:  # noqa: BLE001
                    pass
                record["steps"].append(item)
            record["step_count"] = step_count
        except Exception as exc:  # noqa: BLE001
            record["error"] = str(exc)
        views.append(record)

    return {
        "file_path": resolved["path"],
        "source": resolved["source"],
        "view_count": len(names),
        "views": views,
        "note": (
            "IConfiguration::AddExplodeStep2 在 SW 2024 SP5 一律回 (None, 3)，"
            "無法透過 COM 新增爆炸步驟；請在 SolidWorks UI 手動設定，"
            "或改用 explode_demo_by_transform 做視覺化平移"
        ),
    }


def _explode_demo(
    file_path: str | None,
    component_names: list[str] | None,
    displacement: float,
    axis: str,
    restore_transforms: list[dict] | None = None,
) -> dict:
    """平移元件做視覺分解，或用先前回傳的矩陣精確還原。"""
    resolved = resolve_document(file_path)
    doc = resolved["doc"]
    asm = require_assembly(doc)

    app = SWConnection.get_instance().get_app()
    # SW 2024 late-binding 將 GetMathUtility 暴露為屬性；加 () 會找不到成員。
    raw_math = app.GetMathUtility
    math_util = bind(raw_math, gen_module().IMathUtility)

    restoring = bool(restore_transforms)
    restore_by_name: dict[str, list[float]] = {}
    if restoring:
        for index, item in enumerate(restore_transforms or []):
            name = str(item.get("component") or "").strip()
            values = item.get("original_transform") or item.get("transform")
            if not name or not isinstance(values, (list, tuple)) or len(values) != 16:
                raise SWError(
                    f"restore_transforms[{index}] 需要 component 與 16 個值的 original_transform"
                )
            restore_by_name[name] = [float(value) for value in values]
        targets = [_find_component(asm, name) for name in restore_by_name]
        axis_key = None
        axis_index = None
    else:
        axis_key = (axis or "z").strip().upper()
        axis_index = {"X": 0, "Y": 1, "Z": 2}.get(axis_key)
        if axis_index is None:
            raise SWError(f"軸必須是 x/y/z，收到 {axis!r}")
        if float(displacement) == 0:
            raise SWError("位移量不可為 0")
        if component_names:
            targets = [_find_component(asm, name) for name in component_names]
        else:
            targets = [c for c in _components(asm) if not c.IsFixed()]
    if not targets:
        raise SWError("沒有可移動的元件或可還原的元件")

    moved = []
    for component in targets:
        name = safe_name(component)
        try:
            xform = [float(value) for value in to_list(component.GetXform())]
        except Exception as exc:  # noqa: BLE001
            moved.append({"component": name, "moved": False, "error": str(exc)})
            continue
        if len(xform) != 16:
            moved.append({
                "component": name,
                "moved": False,
                "error": f"GetXform 回傳 {len(xform)} 個值（預期 16）",
            })
            continue

        if restoring:
            new_xform = list(restore_by_name[name])
        else:
            new_xform = list(xform)
            new_xform[9 + int(axis_index)] += float(displacement) * MM
        try:
            transform = math_util.CreateTransform(new_xform)
            ok = bool(component.SetTransformAndSolve2(transform))
        except Exception as exc:  # noqa: BLE001
            moved.append({"component": name, "moved": False, "error": str(exc)})
            continue
        moved.append({
            "component": name,
            "moved": ok,
            "restored": restoring and ok,
            "offset_mm": None if restoring else rnd(displacement, 6),
            "original_transform": xform,
            "applied_transform": new_xform,
        })

    return {
        "file_path": resolved["path"],
        "source": resolved["source"],
        "operation": "restore_explode_demo" if restoring else "explode_demo",
        "axis": None if restoring else str(axis_key).lower(),
        "displacement_mm": None if restoring else rnd(displacement, 6),
        "moved_count": sum(1 for item in moved if item.get("moved")),
        "components": moved,
        "note": (
            "已依保存的 4x4 矩陣還原元件位置"
            if restoring
            else "這是位置平移的視覺效果；請保存 components 並傳給 restore_explode_demo 還原"
        ),
    }


def register_tools(mcp: FastMCP, sw: SWConnection) -> None:
    async def _dispatch(func, *args, **kwargs):
        try:
            return await sw.execute(func, *args, timeout=ASSEMBLY_TIMEOUT, **kwargs)
        except SWError as exc:
            raise ToolError(str(exc)) from exc
        except Exception as exc:  # noqa: BLE001
            raise ToolError(f"未預期錯誤: {exc}") from exc

    @mcp.tool()
    async def add_component(
        part_path: str,
        assembly_path: str | None = None,
        x: float = 0.0,
        y: float = 0.0,
        z: float = 0.0,
        fix: bool = False,
        config_name: str | None = None,
    ) -> str:
        """把零件加入組立件（單位：公釐）。

        工具會自動先開啟零件（SolidWorks 的 AddComponent5 要求零件已開啟），
        加入完成後若零件是工具開啟的，會自動關閉。

        Args:
            part_path: 零件檔路徑（.sldprt）。
            assembly_path: 組立件路徑；省略則用作用中組立件。
            x: X 位置（公釐）。
            y: Y 位置（公釐）。
            z: Z 位置（公釐）。
            fix: 加入後是否固定。
            config_name: 指定零件組態名稱。

        Returns:
            JSON 字串，含元件名稱與元件數。
        """
        result = await _dispatch(
            _add_component, assembly_path, part_path, x, y, z, fix, config_name
        )
        return json.dumps(result, ensure_ascii=False)

    @mcp.tool()
    async def insert_components(
        parts: list[dict],
        assembly_path: str | None = None,
    ) -> str:
        """一次加入多個零件到組立件。

        Args:
            parts: 清單，每項為 {"path": ..., "x": 0, "y": 0, "z": 0,
                "fix": false, "config": null}。
            assembly_path: 組立件路徑；省略則用作用中組立件。

        Returns:
            JSON 字串，含成功／失敗數量與每個元件結果。
        """
        result = await _dispatch(_insert_components, assembly_path, parts)
        return json.dumps(result, ensure_ascii=False)

    @mcp.tool()
    async def fix_components(
        component_names: list[str],
        assembly_path: str | None = None,
        fix: bool = True,
    ) -> str:
        """固定或釋放（浮動）組立件元件。

        Args:
            component_names: 元件名稱清單（如 ["plate_a-1"]）。
            assembly_path: 組立件路徑；省略則用作用中組立件。
            fix: True 固定，False 釋放。

        Returns:
            JSON 字串，含每個元件的最新固定狀態。
        """
        result = await _dispatch(
            _fix_components, assembly_path, component_names, fix
        )
        return json.dumps(result, ensure_ascii=False)

    @mcp.tool()
    async def add_mate(
        mate_type: str,
        references: list[str],
        assembly_path: str | None = None,
        align: str = "closest",
        flip: bool = False,
        distance: float | None = None,
        angle: float | None = None,
        lock_rotation: bool = False,
    ) -> str:
        """在兩個實體之間建立配合（Mate）。

        references 支援三種寫法：
        - 基準面："front" / "top" / "right" 或平面名稱
        - 元件整體："plate_a-1"（用於 lock 等）
        - 元件的面／邊："plate_a-1.face:0"、"plate_a-1.edge:3"
          （索引可用 list_model_faces / list_model_edges 的結果，
          但那兩個工具有效於零件；組立件元件的面／邊索引請依序探測）

        Args:
            mate_type: "coincident"/"concentric"/"parallel"/"perpendicular"/
                "tangent"/"distance"/"angle"/"symmetric"/"lock"。
            references: 恰好 2 個參考字串。
            assembly_path: 組立件路徑；省略則用作用中組立件。
            align: "closest"/"aligned"/"anti_aligned"。
            flip: 反轉配合方向。
            distance: 距離配合的距離（公釐）。
            angle: 角度配合的角度（度）。
            lock_rotation: 是否鎖定旋轉。

        Returns:
            JSON 字串，含配合數變化與錯誤碼。
        """
        result = await _dispatch(
            _add_mate,
            assembly_path,
            mate_type,
            references,
            align,
            flip,
            distance,
            angle,
            lock_rotation,
        )
        return json.dumps(result, ensure_ascii=False)

    @mcp.tool()
    async def create_exploded_view(assembly_path: str | None = None) -> str:
        """建立爆炸視圖（不含爆炸步驟）。

        注意：SolidWorks COM 無法新增爆炸步驟（AddExplodeStep2 一律失敗），
        請在 UI 手動設定步驟，或用 explode_demo_by_transform 做視覺化平移。

        Args:
            assembly_path: 組立件路徑；省略則用作用中組立件。

        Returns:
            JSON 字串，含爆炸視圖名稱清單。
        """
        result = await _dispatch(_create_exploded_view, assembly_path)
        return json.dumps(result, ensure_ascii=False)

    @mcp.tool()
    async def show_exploded_view(
        assembly_path: str | None = None,
        name: str | None = None,
        show: bool = True,
    ) -> str:
        """顯示或收合爆炸視圖。

        Args:
            assembly_path: 組立件路徑；省略則用作用中組立件。
            name: 爆炸視圖名稱；省略則用第一個。
            show: True 顯示，False 收合（回復組合狀態）。

        Returns:
            JSON 字串，含顯示結果。
        """
        result = await _dispatch(_show_exploded, assembly_path, show, name)
        return json.dumps(result, ensure_ascii=False)

    @mcp.tool()
    async def list_explode_steps(assembly_path: str | None = None) -> str:
        """讀出爆炸視圖的爆炸步驟（唯讀，並說明 COM 無法新增步驟）。"""
        result = await _dispatch(_explode_steps, assembly_path)
        return json.dumps(result, ensure_ascii=False)

    @mcp.tool()
    async def explode_demo_by_transform(
        component_names: list[str] | None = None,
        assembly_path: str | None = None,
        displacement: float = 30.0,
        axis: str = "z",
    ) -> str:
        """以平移元件的方式做出「看起來像爆炸」的效果（不是真正的爆炸步驟）。

        這個操作會**實際移動元件**，不存檔即不影響磁碟上的檔案。

        Args:
            component_names: 要移動的元件；省略則移動所有未固定元件。
            assembly_path: 組立件路徑；省略則用作用中組立件。
            displacement: 平移距離（公釐）。
            axis: 平移軸 x/y/z。

        Returns:
            JSON 字串，含每個元件移動前後的 4x4 矩陣；請保留 components
            供 restore_explode_demo 精確還原。
        """
        result = await _dispatch(
            _explode_demo, assembly_path, component_names, displacement, axis, None
        )
        return json.dumps(result, ensure_ascii=False)

    @mcp.tool()
    async def restore_explode_demo(
        transforms: list[dict],
        assembly_path: str | None = None,
    ) -> str:
        """依 explode_demo_by_transform 回傳的原始矩陣還原元件位置。

        Args:
            transforms: explode_demo_by_transform 回傳的 components 清單。
            assembly_path: 組立件路徑；省略則用作用中組立件。
        """
        result = await _dispatch(
            _explode_demo, assembly_path, None, 0.0, "z", transforms
        )
        return json.dumps(result, ensure_ascii=False)
