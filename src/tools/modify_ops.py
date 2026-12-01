"""Tier 3.3：修飾特徵 — 圓角（Fillet）、倒角（Chamfer）、薄殼（Shell）。

這三個都是「對已選取的邊／面做修改」，因此前置條件一律是**先選取實體幾何**。
本模組提供兩種指定方式：

1. **明確選取**：`edges` / `faces` 傳入實體的邊索引或面索引（見 `list_edges` /
   `list_faces` 回傳的 `index`）。
2. **幾何條件**：用 `edge_filter` / `face_filter` 依包圍盒挑選，例如
   「z 最高的四條邊」＝ `{"axis": "z", "pick": "max", "count": 4}`。

## 實測簽章（SW 2024 SP5）

`IFeatureManager::FeatureFillet3`（14 參數）::

    FeatureFillet3(
        Options, R1, R2, Rho, Ftyp, OverflowType, ConicRhoType,
        Radii, Dist2Arr, RhoArr, SetBackDistances,
        PointRadiusArray, PointDist2Array, PointRhoArray,
    )

`R1` 是主半徑（公尺），`Radii` 是**額外**的半徑陣列。

**關鍵陷阱**：所有被選取的邊會共用 `R1`。若在 `Radii` 裡塞入其它半徑值，
實測會讓整個呼叫失敗（回 `None`），因此本工具一律把 `Radii` 及其餘陣列
傳空 tuple，採「**所有邊同一個半徑**」的形式；需要不同半徑請分次呼叫。

`IFeatureManager::InsertFeatureChamfer`（8 參數）::

    InsertFeatureChamfer(
        Options, ChamferType, Width, Angle, OtherDist,
        VertexChamDist1, VertexChamDist2, VertexChamDist3,
    )

注意 `InsertFeatureChamfer` 只掛在 `IFeatureManager`，`IModelDoc2` 上沒有
（會拋 `AttributeError`）。

`IModelDoc2::InsertFeatureShell`（2 參數）::

    InsertFeatureShell(Thickness, Outward)

注意 Shell 在 `IFeatureManager` 上**不存在**（`InsertFeatureShell` 只掛在
`IModelDoc2`），必須透過 early-bound `IModelDoc2` 呼叫。移出的面要先選取。
"""

from __future__ import annotations

import json
import logging
from typing import Any

from mcp.server.fastmcp import FastMCP

from errors import SWError, ToolError
from sw_binding import bind, bounding_box, feature_list, gen_module, select
from sw_connection import SWConnection
from sw_docs import resolve_document
from tools.model_common import (
    MM,
    SYSTEM_FEATURE_TYPES,
    bodies,
    clear_selection,
    edges,
    faces,
    feature_manager,
    feature_count,
    feature_name,
    last_feature,
    model_doc,
    require_part,
    select_edges_by_box,
    select_faces_by_box,
)
from tools.query_common import rnd

logger = logging.getLogger(__name__)

MODIFY_TIMEOUT = 180

#: `swFeatureFilletType_e`
FILLET_TYPES = {
    "simple": 0,     # 等半徑圓角
    "variable": 1,   # 可變半徑
    "face": 2,       # 面圓角
    "full_round": 3, # 完全圓角
}

#: `swChamferType_e`
CHAMFER_TYPES = {
    "equal_distance": 0,      # 等距倒角
    "distance_angle": 1,      # 距離-角度
    "distance_distance": 2,   # 距離-距離
    "vertex": 3,              # 頂點倒角
}

#: `swFeatureFilletOptions_e` 常用位元
FILLET_OPTIONS = {
    "none": 0,
    "propagate_to_tangent": 1,   # 沿相切面延伸
    "uniform_radius": 2,
    "keep_feature": 4,
}


def _box_filter(
    axis: str = "z",
    pick: str = "max",
    count: int | None = None,
    min_size: float | None = None,
) -> dict:
    """驗證並正規化幾何篩選條件（給 `select_*_by_box` 用）。

    全部參數都有預設值：tool 的 `edge_filter` / `face_filter` 是使用者傳入的
    dict，只需填想篩選的欄位（例如 `{"axis": "z", "pick": "max", "count": 4}`）。
    """
    axis = (axis or "z").strip().lower()
    if axis not in ("x", "y", "z"):
        raise SWError(f"篩選軸必須是 x/y/z，收到 {axis!r}")
    pick = (pick or "max").strip().lower()
    if pick not in ("max", "min"):
        raise SWError(f"篩選方式必須是 max/min，收到 {pick!r}")
    return {"axis": axis, "pick": pick, "count": count, "min_size": min_size}


def _pick_predicate(criteria: dict):
    """依 `_box_filter` 條件產生「包圍盒 -> bool」的述詞。

    先算出所有實體幾何的極值，再挑「中心最靠某端」的層數。
    `count` 是「最多選幾個**不同中心值（層數）**」，不是個數：例如方塊的
    12 條邊只有 Z=0 與 Z=20 兩個中心值，`count=4, pick=max` 等同
    `count=2`（兩層全選，共 12 條）。
    `count=None` 表示**不篩選**，全部幾何都通過——只給
    `{"axis": "z", "pick": "max"}` 時仍會是所有邊，若要只取頂層請明確寫 `count=1`。
    `min_size`（公釐）以**包圍盒最大邊長**判斷：整體都小於門檻的細小幾何
    （小圓角、碎面）會被淘汰；一條很長但厚度為 0 的退化邊最大邊長仍達標，
    所以不會被濾掉。
    """
    axis_index = {"x": 0, "y": 1, "z": 2}[criteria["axis"]]
    pick = criteria["pick"]
    count = criteria["count"]
    min_size = criteria["min_size"]

    def predicate_factory(centers: list[float]):
        # 以 1µm 為單位去除浮點雜訊後分組
        grouped = sorted({round(c, 6) for c in centers}, reverse=(pick == "max"))
        threshold = None
        if grouped and count is not None:
            # 取第 min(count, 層數) 個中心值當門檻；count 大於層數時用最後一層
            # （也就是最寬鬆的那一層），而不是退化成極值只選一層
            wanted = int(count)
            index = min(max(wanted, 1), len(grouped)) - 1
            threshold = grouped[index]

        def predicate(box: list[float]) -> bool:
            low = box[axis_index]
            high = box[axis_index + 3]
            if min_size is not None:
                dims = [box[i + 3] - box[i] for i in range(3)]
                if max(abs(d) for d in dims) < float(min_size) * MM:
                    # 包圍盒是公尺，min_size 對外是公釐，所以在這裡才換算
                    return False
            if threshold is None:
                return True
            center = (low + high) / 2.0
            if pick == "max":
                return center >= threshold - 1e-6
            return center <= threshold + 1e-6

        return predicate

    return predicate_factory


def _collect_boxes(entities: list[Any]) -> list[tuple[Any, list[float]]]:
    result = []
    for entity in entities:
        try:
            box = bounding_box(entity)
        except Exception:  # noqa: BLE001
            box = None
        if box:
            result.append((entity, box))
    return result


def _select_geometry(
    doc: Any,
    kind: str,
    indexes: list[int] | None,
    criteria: dict | None,
) -> dict:
    """依索引或幾何條件選取邊／面，回傳選取摘要。"""
    clear_selection(doc)
    entities = edges(doc) if kind == "edge" else faces(doc)
    if not entities:
        raise SWError("零件中沒有實體幾何可選取；請先建立實體特徵")

    chosen_info: list[dict] = []

    if indexes:
        for index in indexes:
            index = int(index)
            if index < 0 or index >= len(entities):
                raise SWError(
                    f"{kind} 索引 {index} 超出範圍（共 {len(entities)} 個）"
                )
            entity = entities[index]
            select(entity, append=bool(chosen_info))
            chosen_info.append({"index": index})
    elif criteria:
        axis_index = {"x": 0, "y": 1, "z": 2}[criteria["axis"]]
        entries = _collect_boxes(entities)
        if not entries:
            raise SWError(f"無法取得 {kind} 的包圍盒")
        centers = [(box[axis_index] + box[axis_index + 3]) / 2.0 for _, box in entries]
        predicate = _pick_predicate(criteria)(centers)
        for index, (entity, box) in enumerate(entries):
            if predicate(box):
                select(entity, append=bool(chosen_info))
                chosen_info.append({"index": index, "box": [rnd(v) for v in box]})
    else:
        raise SWError(f"必須指定 {kind} 索引（indexes）或幾何條件（{kind}_filter）")

    if not chosen_info:
        raise SWError(f"沒有選到任何 {kind}；請放寬篩選條件")
    return {"kind": kind, "count": len(chosen_info), "items": chosen_info}


def _fillet(
    file_path: str | None,
    radius: float,
    edge_indexes: list[int] | None,
    edge_filter: dict | None,
    face_indexes: list[int] | None,
    face_filter: dict | None,
    fillet_type: str,
    propagate: bool,
) -> dict:
    resolved = resolve_document(file_path)
    doc = resolved["doc"]
    require_part(doc)
    model = model_doc(doc)

    if radius is None or float(radius) <= 0:
        raise SWError(f"圓角半徑必須為正數，收到 {radius!r}")
    radius_m = float(radius) * MM

    ftype_key = (fillet_type or "simple").strip().lower()
    if ftype_key not in FILLET_TYPES:
        raise SWError(
            f"不支援的圓角類型 {fillet_type!r}；可用：{', '.join(sorted(FILLET_TYPES))}"
        )
    ftype = FILLET_TYPES[ftype_key]

    selection: dict
    if face_indexes or face_filter:
        selection = _select_geometry(
            doc,
            "face",
            face_indexes,
            _box_filter(**(face_filter or {})) if face_filter else None,
        )
    else:
        selection = _select_geometry(
            doc,
            "edge",
            edge_indexes,
            _box_filter(**(edge_filter or {})) if edge_filter else None,
        )

    # 實測：IModelDoc2.FeatureFillet3（9 參數）會真的建立特徵並回傳錯誤碼 0/1；
    # IFeatureManager.FeatureFillet3（14 參數）則一律回傳 None 且不建特徵。
    # 9 參數重載的順序是 (Radius, PropagateToFace, Ftyp, OverflowType,
    # ConicRhoType, Options, Radii, SetBack, RollAlongEdges)。
    before_features = feature_count(doc)
    status = model.FeatureFillet3(
        radius_m,          # Radius
        bool(propagate),   # PropagateToFace
        int(ftype),        # Ftyp
        0,                 # OverflowType
        0,                 # ConicRhoType
        0,                 # Options
        (),                # Radii：全部邊共用同一個半徑，留空
        False,             # SetBack
        False,             # RollAlongEdges
    )
    created = feature_count(doc) > before_features
    feature = _last_solid_feature(doc) if created else None

    readback = _fillet_readback(feature)
    return {
        "file_path": resolved["path"],
        "source": resolved["source"],
        "operation": "fillet",
        "created": created,
        "feature": feature_name(feature),
        "radius_mm": rnd(radius, 6),
        "type": ftype_key,
        "selection": selection,
        "readback": readback,
        "status": status,
        "warnings": [] if created else [
            f"FeatureFillet3 未建立特徵（回傳碼 {status!r}）：半徑可能大於"
            f"相鄰面尺寸，或選取的邊不相鄰於實體"
        ],
    }


def _fillet_readback(feature: Any) -> dict | None:
    """讀回圓角特徵的定義，用來確認真的套用了半徑。"""
    if feature is None:
        return None
    try:
        data = bind(feature.GetDefinition(), gen_module().ISimpleFilletFeatureData2)
    except Exception:  # noqa: BLE001
        return None
    result: dict = {}
    for attr in ("DefaultRadius", "Type"):
        try:
            result[attr] = rnd(getattr(data, attr))
        except Exception:  # noqa: BLE001
            continue
    try:
        result["edge_count"] = int(data.GetEdgeCount())
    except Exception:  # noqa: BLE001
        pass
    return result or None


def _chamfer(
    file_path: str | None,
    distance: float,
    angle: float,
    edge_indexes: list[int] | None,
    edge_filter: dict | None,
    chamfer_type: str,
    other_distance: float | None,
) -> dict:
    resolved = resolve_document(file_path)
    doc = resolved["doc"]
    require_part(doc)
    model = model_doc(doc)

    if distance is None or float(distance) <= 0:
        raise SWError(f"倒角距離必須為正數，收到 {distance!r}")
    key = (chamfer_type or "equal_distance").strip().lower()
    if key not in CHAMFER_TYPES:
        raise SWError(
            f"不支援的倒角類型 {chamfer_type!r}；可用：{', '.join(sorted(CHAMFER_TYPES))}"
        )

    selection = _select_geometry(
        doc,
        "edge",
        edge_indexes,
        _box_filter(**(edge_filter or {})) if edge_filter else None,
    )

    other_m = (
        float(other_distance) * MM
        if other_distance is not None
        else float(distance) * MM
    )
    # InsertFeatureChamfer 掛在 IFeatureManager（IModelDoc2 上沒有）
    feature = feature_manager(doc).InsertFeatureChamfer(
        0,                          # Options
        CHAMFER_TYPES[key],         # ChamferType
        float(distance) * MM,       # Width
        float(angle),               # Angle（度）
        other_m,                    # OtherDist
        0.0, 0.0, 0.0,              # VertexChamDist1..3
    )

    return {
        "file_path": resolved["path"],
        "source": resolved["source"],
        "operation": "chamfer",
        "created": feature is not None,
        "feature": feature_name(feature),
        "type": key,
        "distance_mm": rnd(distance, 6),
        "angle_deg": rnd(angle, 6),
        "other_distance_mm": rnd(other_m * 1000.0, 6),
        "selection": selection,
        "warnings": [] if feature is not None else [
            "InsertFeatureChamfer 回傳 None：距離可能大於相鄰面尺寸"
        ],
    }


def _last_solid_feature(doc: Any) -> Any:
    """特徵樹尾端第一個「造型特徵」（略過基準面、實體資料夾等系統節點）。"""
    for feature in reversed(feature_list(doc)):
        if feature.GetTypeName2() not in SYSTEM_FEATURE_TYPES:
            return feature
    return None


def _shell(
    file_path: str | None,
    thickness: float,
    outward: bool,
    face_indexes: list[int] | None,
    face_filter: dict | None,
) -> dict:
    resolved = resolve_document(file_path)
    doc = resolved["doc"]
    require_part(doc)
    model = model_doc(doc)

    if thickness is None or float(thickness) <= 0:
        raise SWError(f"薄殼厚度必須為正數，收到 {thickness!r}")

    before_bodies = len(bodies(doc))
    before_features = feature_count(doc)
    selection: dict | None = None
    if face_indexes or face_filter:
        selection = _select_geometry(
            doc,
            "face",
            face_indexes,
            _box_filter(**(face_filter or {})) if face_filter else None,
        )
    else:
        clear_selection(doc)

    feature = model.InsertFeatureShell(float(thickness) * MM, bool(outward))
    # InsertFeatureShell 成功時回傳 None（實測），要用特徵數前後差判定
    created = feature is not None or feature_count(doc) > before_features
    if feature is None and created:
        feature = _last_solid_feature(doc)

    return {
        "file_path": resolved["path"],
        "source": resolved["source"],
        "operation": "shell",
        "created": created,
        "feature": feature_name(feature),
        "thickness_mm": rnd(thickness, 6),
        "outward": bool(outward),
        "removed_faces": selection,
        "body_count": len(bodies(doc)),
        "body_count_before": before_bodies,
        "warnings": [] if created else [
            "InsertFeatureShell 未建立特徵：厚度可能大於實體最小尺寸，或實體不是封閉的"
        ],
    }


def _geometry_listing(file_path: str | None, kind: str) -> dict:
    """列出實體的邊或面（含索引、包圍盒），供後續用 indexes 指定。"""
    resolved = resolve_document(file_path)
    doc = resolved["doc"]
    require_part(doc)

    entities = edges(doc) if kind == "edge" else faces(doc)
    boxes = _collect_boxes(entities)
    items = []
    for index, (entity, box) in enumerate(boxes):
        record = {
            "index": index,
            "center": [rnd((box[i] + box[i + 3]) / 2.0) for i in range(3)],
            "size": [rnd(box[i + 3] - box[i]) for i in range(3)],
        }
        if kind == "face":
            try:
                surf = bind(entity.GetSurface(), gen_module().ISurface)
                record["planar"] = bool(surf.IsPlane())
            except Exception:  # noqa: BLE001
                record["planar"] = None
        items.append(record)

    return {
        "file_path": resolved["path"],
        "source": resolved["source"],
        "kind": kind,
        "count": len(items),
        "items": items,
    }


def register_tools(mcp: FastMCP, sw: SWConnection) -> None:
    async def _dispatch(func, *args, **kwargs):
        try:
            return await sw.execute(func, *args, timeout=MODIFY_TIMEOUT, **kwargs)
        except SWError as exc:
            raise ToolError(str(exc)) from exc
        except Exception as exc:  # noqa: BLE001
            raise ToolError(f"未預期錯誤: {exc}") from exc

    @mcp.tool()
    async def add_fillet(
        file_path: str | None = None,
        radius: float = 2.0,
        edge_indexes: list[int] | None = None,
        edge_filter: dict | None = None,
        face_indexes: list[int] | None = None,
        face_filter: dict | None = None,
        fillet_type: str = "simple",
        propagate: bool = True,
    ) -> str:
        """對實體邊或面建立圓角（單位：公釐）。

        選取方式二選一：
        - `edge_indexes`：邊索引清單（先用 list_model_edges 取得）
        - `edge_filter`：幾何條件，如 {"axis": "z", "pick": "max", "count": 4}
          表示「z 最高的 4 條邊」
        要對面做圓角則用 `face_indexes` / `face_filter`。

        注意：所有邊共用同一個半徑；需要不同半徑請分次呼叫。

        Args:
            file_path: 零件路徑；省略則用作用中文件。
            radius: 圓角半徑（公釐）。
            edge_indexes: 邊索引清單。
            edge_filter: 邊的幾何篩選條件（axis/pick/count/min_size）。
            face_indexes: 面索引清單（面圓角）。
            face_filter: 面的幾何篩選條件。
            fillet_type: "simple"（等半徑）/"face"（面圓角）/"full_round"。
            propagate: 是否沿相切面延伸。

        Returns:
            JSON 字串，含特徵名稱與圓角定義讀回值。
        """
        result = await _dispatch(
            _fillet,
            file_path,
            radius,
            edge_indexes,
            edge_filter,
            face_indexes,
            face_filter,
            fillet_type,
            propagate,
        )
        return json.dumps(result, ensure_ascii=False)

    @mcp.tool()
    async def add_chamfer(
        file_path: str | None = None,
        distance: float = 1.0,
        angle: float = 45.0,
        edge_indexes: list[int] | None = None,
        edge_filter: dict | None = None,
        chamfer_type: str = "equal_distance",
        other_distance: float | None = None,
    ) -> str:
        """對實體邊建立倒角（單位：公釐／度）。

        Args:
            file_path: 零件路徑；省略則用作用中文件。
            distance: 倒角距離（公釐）。
            angle: 倒角角度（度），distance_angle 類型使用。
            edge_indexes: 邊索引清單（先用 list_model_edges 取得）。
            edge_filter: 邊的幾何篩選條件（axis/pick/count/min_size）。
            chamfer_type: "equal_distance"/"distance_angle"/"distance_distance"。
            other_distance: 第二個距離（公釐）；省略時等於 distance。

        Returns:
            JSON 字串，含特徵名稱與選取摘要。
        """
        result = await _dispatch(
            _chamfer,
            file_path,
            distance,
            angle,
            edge_indexes,
            edge_filter,
            chamfer_type,
            other_distance,
        )
        return json.dumps(result, ensure_ascii=False)

    @mcp.tool()
    async def add_shell(
        file_path: str | None = None,
        thickness: float = 2.0,
        outward: bool = False,
        face_indexes: list[int] | None = None,
        face_filter: dict | None = None,
    ) -> str:
        """把實體挖成薄殼（單位：公釐）。

        指定要移出的面（開口）或不指定（完全中空密閉殼）。

        Args:
            file_path: 零件路徑；省略則用作用中文件。
            thickness: 殼厚（公釐）。
            outward: True 向外加厚，False 向內挖薄（預設）。
            face_indexes: 要移出的面索引清單。
            face_filter: 要移出的面的幾何篩選條件，如
                {"axis": "z", "pick": "max", "count": 1} 表示頂面。

        Returns:
            JSON 字串，含特徵名稱與實體數。
        """
        result = await _dispatch(
            _shell, file_path, thickness, outward, face_indexes, face_filter
        )
        return json.dumps(result, ensure_ascii=False)

    @mcp.tool()
    async def list_model_edges(file_path: str | None = None) -> str:
        """列出實體的所有邊（索引、中心、尺寸），供圓角／倒角選取。"""
        result = await _dispatch(_geometry_listing, file_path, "edge")
        return json.dumps(result, ensure_ascii=False)

    @mcp.tool()
    async def list_model_faces(file_path: str | None = None) -> str:
        """列出實體的所有面（索引、中心、尺寸、是否平面），供薄殼／面圓角選取。"""
        result = await _dispatch(_geometry_listing, file_path, "face")
        return json.dumps(result, ensure_ascii=False)
