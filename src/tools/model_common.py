"""Tier 3 建模共用 helper。

所有寫入類 tool 都經過 `sw.execute()` 派送到 COM Worker Thread，這裡集中處理：

- 文件型別檢查（零件／組立件）
- 基準面／特徵／實體查找
- 選取與清除選取
- 「建立特徵前後差」判定（SolidWorks 很多插入式 API 成功也回 `None`）
- 公尺 ↔ 公釐換算（工具對外一律用 mm）

**只放純函式**：本模組會被多個 tool 模組匯入，不可在 import 時觸碰 COM。
"""

from __future__ import annotations

import logging
from typing import Any

from errors import SWError
from sw_binding import (
    BindingError,
    bind,
    bounding_box,
    feature_list,
    gen_module,
    plane_params,
    select,
)
from sw_constants import SW_DOC_ASSEMBLY, SW_DOC_PART
from tools.query_common import to_list

logger = logging.getLogger(__name__)

#: 對外單位是公釐，COM 是公尺
MM = 0.001

#: 基準面在 SW 的標準名稱（zh-TW 版）；找不到時會退回比對法向量
PLANE_ALIASES = {
    "front": ("前基準面", "Front Plane"),
    "top": ("上基準面", "Top Plane"),
    "right": ("右基準面", "Right Plane"),
}

#: 基準面的標準法向量（前 = Z、上 = Y、右 = X）
PLANE_NORMALS = {
    "front": (0.0, 0.0, 1.0),
    "top": (0.0, 1.0, 0.0),
    "right": (1.0, 0.0, 0.0),
}

#: 特徵樹裡不屬於建模特徵的型別
SYSTEM_FEATURE_TYPES = {
    "CommentsFolder", "FavoriteFolder", "HistoryFolder",
    "SelectionSetFolder", "SensorFolder", "LiveSectionFolder",
    "DocsFolder", "DetailCabinet", "EnvFolder",
    "InkMarkupFolder", "EqnFolder", "MaterialFolder",
    "RefPlane", "RefAxis", "OriginProfileFeature",
    "MateGroup", "Reference", "SolidBodyFolder", "SurfaceBodyFolder",
    "CoordinateSystem",
}


def require_part(doc: Any) -> Any:
    """確認是零件文件，回傳 early-bound `IPartDoc`。"""
    if getattr(doc, "GetType", None) != SW_DOC_PART:
        raise SWError("此工具僅適用於零件（.sldprt）")
    return bind(doc, gen_module().IPartDoc)


def require_assembly(doc: Any) -> Any:
    """確認是組立件，回傳 early-bound `IAssemblyDoc`。"""
    if getattr(doc, "GetType", None) != SW_DOC_ASSEMBLY:
        raise SWError("此工具僅適用於組立件（.sldasm）")
    return bind(doc, gen_module().IAssemblyDoc)


def sketch_manager(doc: Any) -> Any:
    return bind(doc.SketchManager, gen_module().ISketchManager)


def feature_manager(doc: Any) -> Any:
    return bind(doc.FeatureManager, gen_module().IFeatureManager)


def model_doc(doc: Any) -> Any:
    """取得 early-bound `IModelDoc2`（late-bound 文件的部分成員不可呼叫）。"""
    return bind(doc, gen_module().IModelDoc2)


def part_doc(doc: Any) -> Any:
    return bind(doc, gen_module().IPartDoc)


def extension(doc: Any) -> Any:
    return bind(doc.Extension, gen_module().IModelDocExtension)


def selection_manager(doc: Any) -> Any:
    return bind(doc.SelectionManager, gen_module().ISelectionMgr)


def clear_selection(doc: Any) -> None:
    """清除選取；失敗不影響流程（選取只是前置條件）。"""
    try:
        doc.ClearSelection2(True)
    except Exception:  # noqa: BLE001
        logger.debug("ClearSelection2 失敗", exc_info=True)


def selected_count(doc: Any) -> int:
    try:
        return int(selection_manager(doc).GetSelectedObjectCount2(-1))
    except Exception:  # noqa: BLE001
        return 0


def plane_features(doc: Any) -> list[Any]:
    """回傳所有基準面特徵（依特徵樹順序：前、上、右…）。"""
    return [
        feature
        for feature in feature_list(doc)
        if (feature.GetTypeName2() or "") == "RefPlane"
    ]


def find_plane(doc: Any, name: str | None) -> Any:
    """找基準面特徵。

    `name` 可以是名稱（`上基準面` / `平面1`），也可以是語意別名
    `front` / `top` / `right`。省略時回傳第一個基準面（前基準面）。
    """
    planes = plane_features(doc)
    if not planes:
        raise SWError("文件中找不到任何基準面")

    if name is None or str(name).strip() == "":
        return planes[0]

    key = str(name).strip()
    lowered = key.lower()
    candidates = [key]
    if lowered in PLANE_ALIASES:
        candidates = list(PLANE_ALIASES[lowered])

    for plane in planes:
        try:
            if plane.Name in candidates:
                return plane
        except Exception:  # noqa: BLE001
            continue

    # 名稱對不上時，靠法向量認標準基準面
    if lowered in PLANE_NORMALS:
        target = PLANE_NORMALS[lowered]
        for plane in planes:
            normal = _plane_normal(plane)
            if normal and all(abs(a - b) < 1e-6 for a, b in zip(normal, target)):
                return plane

    names = []
    for plane in planes:
        try:
            names.append(plane.Name)
        except Exception:  # noqa: BLE001
            continue
    raise SWError(
        f"找不到基準面 {key!r}；可用：{', '.join(names)}"
        f"（也可用 front / top / right）"
    )


def _plane_normal(plane: Any) -> tuple[float, float, float] | None:
    try:
        params = plane_params(plane)
    except Exception:  # noqa: BLE001
        return None
    if not params:
        return None
    normal, _ = params
    return tuple(round(value, 6) for value in normal)  # type: ignore[return-value]


def select_plane(doc: Any, name: str | None) -> Any:
    """選取基準面並回傳該特徵（草圖插入前的前置動作）。"""
    plane = find_plane(doc, name)
    clear_selection(doc)
    if not select(plane, append=False):
        raise SWError(f"無法選取基準面 {safe_name(plane)}")
    return plane


def safe_name(obj: Any, default: str = "") -> str:
    try:
        return str(obj.Name)
    except Exception:  # noqa: BLE001
        return default


def feature_count(doc: Any) -> int:
    """特徵樹節點數（用來判斷「插入式 API 是否真的建了東西」）。"""
    return len(feature_list(doc))


def find_feature(doc: Any, name: str) -> Any:
    """依名稱找特徵；找不到回 None。"""
    for feature in feature_list(doc):
        if safe_name(feature) == name:
            return feature
    return None


def last_feature(doc: Any) -> Any:
    features = feature_list(doc)
    return features[-1] if features else None


def bodies(doc: Any) -> list[Any]:
    """回傳零件的實體（每建立／修改特徵後都要重取，指標會失效）。"""
    part = part_doc(doc)
    try:
        return [
            bind(body, gen_module().IBody2)
            for body in to_list(part.GetBodies2(0, True))
        ]
    except Exception:  # noqa: BLE001
        logger.debug("GetBodies2 失敗", exc_info=True)
        return []


def faces(doc: Any) -> list[Any]:
    """回傳所有實體面（early-bound `IFace2`）。"""
    result: list[Any] = []
    module = gen_module()
    for body in bodies(doc):
        try:
            result.extend(bind(face, module.IFace2) for face in to_list(body.GetFaces()))
        except Exception:  # noqa: BLE001
            logger.debug("GetFaces 失敗", exc_info=True)
    return result


def edges(doc: Any) -> list[Any]:
    """回傳所有實體邊（early-bound `IEdge`）。"""
    result: list[Any] = []
    module = gen_module()
    for body in bodies(doc):
        try:
            result.extend(bind(edge, module.IEdge) for edge in to_list(body.GetEdges()))
        except Exception:  # noqa: BLE001
            logger.debug("GetEdges 失敗", exc_info=True)
    return result


def total_face_count(doc: Any) -> int:
    return len(faces(doc))


def total_edge_count(doc: Any) -> int:
    return len(edges(doc))


def select_faces_by_box(
    doc: Any,
    predicate,
    append: bool = False,
    limit: int | None = None,
) -> int:
    """依包圍盒條件選面；回傳實際選取數。"""
    chosen = []
    for face in faces(doc):
        box = _box_of(face)
        if box is None:
            continue
        if predicate(box):
            chosen.append(face)
            if limit is not None and len(chosen) >= limit:
                break
    if not append:
        clear_selection(doc)
    for index, face in enumerate(chosen):
        select(face, append=bool(append) or index > 0)
    return len(chosen)


def select_edges_by_box(
    doc: Any,
    predicate,
    append: bool = False,
    limit: int | None = None,
) -> int:
    """依包圍盒條件選邊；回傳實際選取數。"""
    chosen = []
    for edge in edges(doc):
        box = _box_of(edge)
        if box is None:
            continue
        if predicate(box):
            chosen.append(edge)
            if limit is not None and len(chosen) >= limit:
                break
    if not append:
        clear_selection(doc)
    for index, edge in enumerate(chosen):
        select(edge, append=bool(append) or index > 0)
    return len(chosen)


def _box_of(entity: Any) -> list[float] | None:
    try:
        return bounding_box(entity)
    except BindingError:
        return None


def feature_name(feature: Any) -> str | None:
    if feature is None:
        return None
    name = safe_name(feature)
    return name or None


def build_error_message(operation: str, warnings: list[str] | None = None) -> SWError:
    detail = f"；{'；'.join(warnings)}" if warnings else ""
    return SWError(f"{operation} 失敗{detail}")
