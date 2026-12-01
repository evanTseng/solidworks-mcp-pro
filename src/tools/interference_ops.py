"""Tier 3.7：干涉檢查（Interference Detection）。

## 關鍵：元件陣列必須是「原始 IDispatch 指標陣列」

`IAssemblyDoc::ToolsCheckInterference2` 的型別庫簽章是::

    ToolsCheckInterference2(
        NumComponents, LpComponents, CoincidentInterference,
        PComp, PFace,      # byref out
    )

`LpComponents` 在型別庫裡宣告為 `VT_DISPATCH | VT_BYREF`，因此：

| 傳入方式 | 結果 |
|---|---|
| Python tuple/list 的 `IComponent2` | `-2147352563 記憶體已鎖定` |
| `VARIANT(VT_ARRAY\\|VT_DISPATCH, [...])` 的**原始 `_oleobj_`** | ✔ 正常回傳 |
| `(0, None, True)` / `(0, (), True)` | 回 `(None, None)`，且不建立任何特徵 |

回傳值是 `((干涉元件陣列), (干涉面陣列))`，實測每次干涉各給一個
`IComponent2` 與一個 `IFace2`（同一個元素是元組）。

## 為什麼不用 `IInterferenceDetectionMgr`

- `IInterferenceDetectionMgr` 的 coclass CLSID `{0D82D71B-...}` 在本機
  **未註冊**（`類別未登錄`），無法 `Dispatch`
- `ISldWorks` 與 `IModelDocExtension` 都沒有 `CreateInterferenceDetectionMgr`，
  只有 `GetCollisionDetectionManager`
- `IToolsCheckInterference3` 在 pywin32 下會拋
  `The Python instance can not be converted to a COM object`

因此本模組只用 `ToolsCheckInterference2`。
"""

from __future__ import annotations

import json
import logging
from typing import Any

from mcp.server.fastmcp import FastMCP

from errors import SWError, ToolError
from sw_binding import bind, bind_varray, gen_module
from sw_connection import SWConnection
from sw_docs import resolve_document
from tools.model_common import require_assembly, safe_name
from tools.query_common import box_to_dict, rnd, to_list

logger = logging.getLogger(__name__)

INTERFERENCE_TIMEOUT = 180

#: 干涉檢查的必經前置：至少要兩個元件
MIN_COMPONENTS = 2


def _components(asm: Any) -> list[Any]:
    module = gen_module()
    try:
        raw = to_list(asm.GetComponents(False))
    except Exception as exc:  # noqa: BLE001
        raise SWError(f"無法取得元件清單: {exc}") from exc
    return [bind(item, module.IComponent2) for item in raw]


def _pick_components(asm: Any, names: list[str] | None) -> list[Any]:
    """依名稱挑選要檢查的元件；省略時檢查全部。"""
    components = _components(asm)
    if not components:
        raise SWError("組立件中沒有任何元件")

    if not names:
        return components

    wanted = [str(n).strip() for n in names]
    by_name = {safe_name(c): c for c in components}
    missing = [n for n in wanted if n not in by_name]
    if missing:
        raise SWError(
            f"找不到元件：{', '.join(missing)}；現有：{', '.join(by_name)}"
        )
    return [by_name[n] for n in wanted]


def _describe_face(face: Any) -> dict:
    record: dict = {}
    try:
        box = to_list(face.GetBox())
        if len(box) == 6:
            record["box"] = box_to_dict(box)
    except Exception:  # noqa: BLE001
        pass
    try:
        surf = bind(face.GetSurface(), gen_module().ISurface)
        record["planar"] = bool(surf.IsPlane())
    except Exception:  # noqa: BLE001
        pass
    return record


def _check_interference(
    file_path: str | None,
    component_names: list[str] | None,
    include_coincident: bool,
) -> dict:
    resolved = resolve_document(file_path)
    doc = resolved["doc"]
    asm = require_assembly(doc)

    components = _pick_components(asm, component_names)
    if len(components) < MIN_COMPONENTS:
        raise SWError(
            f"干涉檢查至少需要 {MIN_COMPONENTS} 個元件，目前選到 {len(components)} 個"
        )

    # 關鍵：必須是原始 IDispatch 指標的 VARIANT 陣列
    array = bind_varray(components)

    try:
        result = asm.ToolsCheckInterference2(
            len(components),      # NumComponents
            array,                # LpComponents
            bool(include_coincident),  # CoincidentInterference
        )
    except Exception as exc:  # noqa: BLE001
        raise SWError(
            f"ToolsCheckInterference2 失敗: {exc}；"
            f"元件陣列必須以原始 IDispatch 指標傳入（見 sw_binding.bind_varray）"
        ) from exc

    values = to_list(result) if result is not None else []
    comp_array = to_list(values[0] if len(values) > 0 else None)
    face_array = to_list(values[1] if len(values) > 1 else None)

    count = max(len(comp_array), len(face_array))
    interferences = []
    for index in range(count):
        item: dict = {"index": index}
        if index < len(comp_array):
            component = comp_array[index]
            # 實測陣列裡每一格仍是 tuple，取第一個實體
            nested = to_list(component)
            target = nested[0] if nested else component
            try:
                bound = bind(target, gen_module().IComponent2)
                item["component"] = safe_name(bound)
            except Exception:  # noqa: BLE001
                item["component"] = None
        if index < len(face_array):
            face = face_array[index]
            nested = to_list(face)
            raw_face = nested[0] if nested else face
            try:
                bound_face = bind(raw_face, gen_module().IFace2)
                item["face"] = _describe_face(bound_face)
            except Exception:  # noqa: BLE001
                item["face"] = None
        interferences.append(item)

    return {
        "file_path": resolved["path"],
        "source": resolved["source"],
        "checked_components": [safe_name(c) for c in components],
        "component_count": len(components),
        "include_coincident": bool(include_coincident),
        "interference_count": count,
        "has_interference": count > 0,
        "interferences": interferences,
        "warnings": [] if count else [
            "未偵測到干涉：元件可能剛好接觸（include_coincident=False 時視為正常）"
        ],
    }


def _interference_between(
    file_path: str | None,
    component_a: str,
    component_b: str,
) -> dict:
    """只檢查兩個元件之間的干涉（比對全部快很多）。"""
    return _check_interference(file_path, [component_a, component_b], True)


def register_tools(mcp: FastMCP, sw: SWConnection) -> None:
    async def _dispatch(func, *args, **kwargs):
        try:
            return await sw.execute(func, *args, timeout=INTERFERENCE_TIMEOUT, **kwargs)
        except SWError as exc:
            raise ToolError(str(exc)) from exc
        except Exception as exc:  # noqa: BLE001
            raise ToolError(f"未預期錯誤: {exc}") from exc

    @mcp.tool()
    async def check_interference(
        assembly_path: str | None = None,
        component_names: list[str] | None = None,
        include_coincident: bool = True,
    ) -> str:
        """檢查組立件元件之間的干涉（重量／穿模）。

        Args:
            assembly_path: 組立件路徑；省略則用作用中組立件。
            component_names: 要檢查的元件名稱清單；省略則檢查全部元件。
            include_coincident: True 時把「剛好面貼面」也算干涉。

        Returns:
            JSON 字串，含干涉數量與每個干涉的元件／面資訊。
        """
        result = await _dispatch(
            _check_interference, assembly_path, component_names, include_coincident
        )
        return json.dumps(result, ensure_ascii=False)

    @mcp.tool()
    async def check_interference_between(
        component_a: str,
        component_b: str,
        assembly_path: str | None = None,
    ) -> str:
        """只檢查兩個指定元件之間的干涉。

        Args:
            component_a: 第一個元件名稱（如 "plate_a-1"）。
            component_b: 第二個元件名稱（如 "plate_b-1"）。
            assembly_path: 組立件路徑；省略則用作用中組立件。

        Returns:
            JSON 字串，含是否有干涉。
        """
        result = await _dispatch(
            _interference_between, assembly_path, component_a, component_b
        )
        return json.dumps(result, ensure_ascii=False)
