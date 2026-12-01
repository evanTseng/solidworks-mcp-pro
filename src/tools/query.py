"""Tier 1 唯讀查詢工具。

六個工具都不修改模型，只讀取 SolidWorks 內部已算好的資料：
- get_custom_properties  每組態自訂屬性
- get_mass_properties    質量、體積、表面積、重心、慣性矩
- get_bounding_box       本體外框尺寸與中心
- list_sheets_and_views  工程圖圖頁與視圖
- get_document_info      文件基本資訊與健康狀態
- measure                兩實體間距離／角度

所有 COM 物件都必須在 `sw.execute()` 派送的函式內取得（STA 限制）。
"""

from __future__ import annotations

import json
import logging
from typing import Any

try:
    import pythoncom
    import win32com.client
except ImportError:  # pragma: no cover - 非 Windows 環境僅供測試 import
    pythoncom = None  # type: ignore[assignment]
    win32com = None  # type: ignore[assignment]

from errors import SWError
from mcp.server.fastmcp.exceptions import ToolError
from sw_binding import select
from sw_constants import SW_DOC_ASSEMBLY, SW_DOC_DRAWING, TYPE_NAMES
from sw_docs import resolve_document

from .query_common import (
    LENGTH_DIGITS,
    box_to_dict,
    measure_value,
    rnd,
    rnd_list,
    safe_call,
    safe_get,
    safe_get_or_call,
    to_list,
)
# 圖紙尺寸只有 ISheet::GetSize 可靠，沿用 sheet_ops 的實作避免重複
from .sheet_ops import _read_paper_size
from .model_common import bodies as model_bodies, edges as model_edges, faces as model_faces

logger = logging.getLogger(__name__)

# swCustomInfoType_e：屬性值的型別代碼
# 注意 Add3 寫入時與 GetType2 讀回時的代碼並不一致（實測文字寫 30 讀回 30），
# 因此對未知代碼保留原始數字，不做猜測性轉換。
_CUSTOM_INFO_TYPES = {
    30: "text",
    3: "date",
    5: "number",
    11: "yes/no",
    0: "text",
}


def _byref_bstr(value: str = ""):
    """建立 BSTR byref 變數，供 CustomPropertyManager.Get2 回填使用。"""
    return win32com.client.VARIANT(pythoncom.VT_BYREF | pythoncom.VT_BSTR, value)


def _config_names(doc: Any) -> list[str]:
    """取得文件所有組態名稱；失敗時回傳空清單。

    IModelDoc2.GetConfigurationNames 是 **屬性** 而非方法（不可加括號），
    在部分文件上會拋錯，故以安全方式讀取。
    """
    names = safe_get(doc, "GetConfigurationNames", default=None)
    if names is None:
        return []
    try:
        return [str(n) for n in names]
    except TypeError:
        return []


def _read_custom_properties(doc: Any, config: str) -> dict:
    """讀取單一組態的自訂屬性。

    以 `CustomPropertyManager(config).GetNames` 取得屬性名，再逐項用
    `Get2` 取值。`Get6`/`GetAll3` 在 pywin32 late-binding 下無法封送
    VT_PTR 參數，因此不使用。
    """
    cpm = None
    try:
        cpm = doc.Extension.CustomPropertyManager(config)
    except Exception as exc:  # noqa: BLE001
        logger.debug("取得 CustomPropertyManager(%r) 失敗: %s", config, exc)
        return {"config": config, "properties": [], "count": 0}

    if cpm is None:
        return {"config": config, "properties": [], "count": 0}

    names = safe_get(cpm, "GetNames", default=None)
    if not names:
        return {"config": config, "properties": [], "count": 0}

    properties = []
    for name in names:
        value_text = ""
        resolved = ""
        if pythoncom is not None:
            val = _byref_bstr()
            res = _byref_bstr()
            # Get2 的傳回值恆為 None（雖然型別標為 HRESULT/bool），
            # 真正的結果是它回填到兩個 byref 變數裡。
            safe_call(cpm, "Get2", str(name), val, res, default=None)
            value_text = val.value or ""
            resolved = res.value or ""
        if not value_text:
            # Get 回傳原始字串（不做運算式求值）
            raw = safe_call(cpm, "Get", str(name), default="")
            value_text = "" if raw is None else str(raw)
        if not resolved:
            resolved = value_text

        type_code = safe_call(cpm, "GetType2", str(name), default=None)
        properties.append(
            {
                "name": str(name),
                "value": value_text,
                "resolved": resolved,
                "type": _CUSTOM_INFO_TYPES.get(type_code, type_code),
                # 未連結時 resolved 等於 value；連結到模型或檔案時兩者不同
                "is_linked": resolved != value_text,
            }
        )

    return {"config": config, "properties": properties, "count": len(properties)}


def _get_custom_properties(file_path: str | None, config: str | None) -> dict:
    resolved = resolve_document(file_path)
    doc = resolved["doc"]

    available = _config_names(doc)
    if config:
        targets = [config]
    else:
        targets = available or [""]

    configs = [_read_custom_properties(doc, name) for name in targets]

    return {
        "file_path": resolved["path"],
        "available_configs": available,
        "configs": configs,
        "total_properties": sum(c["count"] for c in configs),
    }


def _moment_of_inertia(mass_prop: Any) -> dict:
    """取得慣性矩張量。

    `IMassProperty2::GetMomentOfInertia(coord_sys)` 需要一個 `VT_I4` 參數
    （座標系索引），回傳 9 個 double 的 3x3 張量，順序為 Row-major：
    Lxx, Lxy, Lxz, Lyx, Lyy, Lyz, Lzx, Lzy, Lzz。
    """
    raw = safe_call(mass_prop, "GetMomentOfInertia", 0, default=None)
    values = to_list(raw)
    if len(values) < 9:
        return {}

    rows = [rnd_list(values[i : i + 3], LENGTH_DIGITS) for i in range(0, 9, 3)]
    return {
        "Lxx": rows[0][0],
        "Lyy": rows[1][1],
        "Lzz": rows[2][2],
        "Lxy": rows[0][1],
        "Lxz": rows[0][2],
        "Lyz": rows[1][2],
        "tensor": rows,
    }


def _get_mass_properties(file_path: str | None, config: str | None) -> dict:
    resolved = resolve_document(file_path)
    doc = resolved["doc"]

    # 指定組態時，先切換組態再計算，否則算的是目前組態
    available = _config_names(doc)
    active = config
    if config and config in available:
        safe_call(doc, "ShowConfiguration2", config, default=None)

    ext = safe_get(doc, "Extension", default=None)
    # IModelDocExtension.CreateMassProperty2 是屬性，回傳 IMassProperty2 物件
    mass_prop = safe_get(ext, "CreateMassProperty2", default=None)
    if mass_prop is None:
        raise SWError("無法建立質量屬性物件（CreateMassProperty2 回傳 None）")

    center = safe_get(mass_prop, "CenterOfMass", default=None)
    moment = _moment_of_inertia(mass_prop)

    return {
        "file_path": resolved["path"],
        "configuration": active,
        "mass": rnd(safe_get(mass_prop, "Mass")),
        "volume": rnd(safe_get(mass_prop, "Volume")),
        "surface_area": rnd(safe_get(mass_prop, "SurfaceArea")),
        "density": rnd(safe_get(mass_prop, "Density")),
        "center_of_mass": rnd_list(center),
        "moment_of_inertia": moment,
        "units": {
            "length": "m",
            "mass": "kg",
            "volume": "m^3",
            "area": "m^2",
            "moment_of_inertia": "kg*m^2",
        },
    }


def _body_boxes(doc: Any) -> list[dict]:
    """逐一讀取本體外框（IBody2::GetBodyBox，零參數、late-binding 可用）。"""
    bodies = safe_call(doc, "GetBodies2", 0, True, default=None)
    if bodies is None:
        bodies = safe_call(doc, "GetBodies", default=None)

    boxes = []
    for index, body in enumerate(to_list(bodies)):
        box = box_to_dict(safe_call(body, "GetBodyBox", default=None))
        if box is None:
            continue
        name = safe_get(body, "Name", default=None)
        boxes.append({"index": index, "name": name, **box})
    return boxes


def _union_boxes(boxes: list[dict]) -> dict | None:
    """把多個外框合併成總外框。"""
    if not boxes:
        return None

    mins = [min(b["min"][axis] for b in boxes) for axis in range(3)]
    maxs = [max(b["max"][axis] for b in boxes) for axis in range(3)]
    flat = mins + maxs
    return box_to_dict(flat)


def _get_bounding_box(file_path: str | None, include_bodies: bool) -> dict:
    resolved = resolve_document(file_path)
    doc = resolved["doc"]

    doc_type = safe_get(doc, "GetType", default=None)
    if doc_type == SW_DOC_DRAWING:
        raise SWError("工程圖沒有實體外框，請改對零件或組立件查詢")

    boxes = _body_boxes(doc)
    total = _union_boxes(boxes)

    result = {
        "file_path": resolved["path"],
        "type": TYPE_NAMES.get(doc_type, str(doc_type)),
        "unit": "m",
        "total_box": total,
        "body_count": len(boxes),
    }
    if include_bodies:
        result["bodies"] = boxes

    if doc_type == SW_DOC_ASSEMBLY and not boxes:
        result["note"] = (
            "組立件元件為輕量化或抑制狀態，無法取得本體外框；"
            "請先將元件設為解除抑制（ResolveAllLightWeightComponents）後重試"
        )

    return result


def _view_info(view: Any, index: int) -> dict:
    """讀取單一視圖的中繼資料。"""
    # IView.ScaleRatio 回傳 (分子, 分母) 的 tuple，例如 (1.0, 2.0)
    ratio = to_list(safe_get(view, "ScaleRatio", default=None))
    numerator = ratio[0] if len(ratio) > 0 else None
    denominator = ratio[1] if len(ratio) > 1 else None
    scale_value = None
    if numerator is not None and denominator:
        scale_value = rnd(float(numerator) / float(denominator), 4)

    return {
        "index": index,
        "name": safe_get(view, "Name", default=None),
        "type": safe_get(view, "Type", default=None),
        "scale": {
            "ratio": [numerator, denominator],
            "decimal": scale_value,
        },
        # IView.GetReferencedModelName 是屬性（回傳路徑字串）
        "referenced_model": safe_get(view, "GetReferencedModelName", default=None),
        "referenced_configuration": safe_get(view, "ReferencedConfiguration", default=None),
        "dimension_count": safe_get(view, "GetDimensionCount", default=0),
        "is_model_loaded": bool(safe_get(view, "IsModelLoaded", default=False)),
    }


def _list_sheets_and_views(file_path: str | None, include_views: bool) -> dict:
    resolved = resolve_document(file_path)
    doc = resolved["doc"]

    doc_type = safe_get(doc, "GetType", default=None)
    if doc_type != SW_DOC_DRAWING:
        raise SWError("此工具僅適用於工程圖（.slddrw）")

    # IDrawingDoc.GetSheetNames 是屬性；IDrawingDoc.Sheet(name) 才是方法
    sheet_names = safe_get(doc, "GetSheetNames", default=None)
    if not sheet_names:
        raise SWError("無法取得圖頁清單")

    sheets = []
    for index, name in enumerate(to_list(sheet_names)):
        sheet = safe_call(doc, "Sheet", name, default=None)
        if sheet is None:
            sheets.append({"index": index, "name": str(name), "views": []})
            continue

        # 尺寸必須用 ISheet::GetSize；GetProperties 的前兩個值不是寬高
        # （carrier.slddrw 回傳 2.0, 13.0）。
        paper = _read_paper_size(sheet)
        sheet_info = {
            "index": index,
            "name": safe_get_or_call(sheet, "GetName", default=str(name)),
            "sheet_format": safe_get(sheet, "GetSheetFormatName", default=None),
            "size": {
                "width": (
                    rnd(paper["width_mm"] / 1000) if paper["width_mm"] else None
                ),
                "height": (
                    rnd(paper["height_mm"] / 1000) if paper["height_mm"] else None
                ),
                "unit": "m",
                "paper": paper["name"],
                "code": paper["code"],
            },
            "views": [],
        }

        if include_views:
            # ISheet.GetViews 是屬性，回傳視圖物件陣列
            views = safe_get(sheet, "GetViews", default=None)
            sheet_info["views"] = [
                _view_info(view, i) for i, view in enumerate(to_list(views))
            ]
            sheet_info["view_count"] = len(sheet_info["views"])

        sheets.append(sheet_info)

    return {
        "file_path": resolved["path"],
        "sheet_count": len(sheets),
        "sheets": sheets,
    }


def _get_document_info(file_path: str | None) -> dict:
    resolved = resolve_document(file_path)
    doc = resolved["doc"]

    doc_type = safe_get(doc, "GetType", default=None)
    ext = safe_get(doc, "Extension", default=None)

    # GetWhatsWrong 回傳 (error_codes, feature_names) 兩組平行陣列
    whats_wrong = to_list(safe_call(ext, "GetWhatsWrong", default=None))
    error_codes = to_list(whats_wrong[0]) if len(whats_wrong) > 0 else []
    feature_names = to_list(whats_wrong[1]) if len(whats_wrong) > 1 else []
    problems = [
        {"feature": str(name), "code": code}
        for name, code in zip(feature_names, error_codes)
    ]

    path = resolved["path"] or safe_get(doc, "GetPathName", default=None)
    active_config = None
    config_mgr = safe_get(doc, "ConfigurationManager", default=None)
    if config_mgr is not None:
        active_config = safe_get(
            safe_get(config_mgr, "ActiveConfiguration", default=None),
            "Name",
            default=None,
        )

    return {
        "title": safe_get(doc, "GetTitle", default=None),
        "file_path": path,
        "type": TYPE_NAMES.get(doc_type, str(doc_type)),
        "is_saved": bool(path),
        "configurations": _config_names(doc),
        "active_configuration": active_config,
        "needs_rebuild": bool(safe_get(ext, "NeedsRebuild2", default=0)),
        # GetWhatsWrongCount 是屬性（回傳 int），不是方法
        "whats_wrong_count": safe_get(ext, "GetWhatsWrongCount", default=0),
        "whats_wrong": problems,
        "is_dirty": bool(safe_get(doc, "GetSaveFlag", default=False)),
        "source": resolved["source"],
    }


def _activate(doc: Any) -> bool:
    """把指定文件切成作用中文件。

    `ISldWorks::ActivateDoc3(name, useUserPreferences, option, errors)` 的
    第 4 個參數是 byref long，必須包成 VARIANT 才不會「類型不符」。
    """
    if pythoncom is None or doc is None:
        return False
    title = safe_get(doc, "GetTitle", default=None)
    if not title:
        return False

    sw_app = _sw_app()
    if sw_app is None:
        return False

    errors = win32com.client.VARIANT(pythoncom.VT_BYREF | pythoncom.VT_I4, 0)
    result = safe_call(sw_app, "ActivateDoc3", title, True, 0, errors, default=None)
    return result is not None


def _sw_app():
    """取得 SldWorks 應用程式物件（僅可在 COM Worker Thread 呼叫）。"""
    from sw_connection import SWConnection

    return SWConnection.get_instance().get_app()


def _parse_entity(token: str) -> dict:
    """解析「實體」字串。

    支援格式：
    - "face:0" / "edge:3"          已選取清單中的第 N 個面／邊線
    - 其他字串                      直接用 SelectByID2 的名稱（如 "Face2"、"Line1@Sketch1"）
    """
    text = (token or "").strip()
    if ":" in text:
        kind, _, index = text.partition(":")
        if kind.lower() in {"face", "edge", "vertex", "body"} and index.isdigit():
            return {"kind": kind.lower(), "index": int(index), "raw": text}
    return {"kind": "name", "index": None, "raw": text}


def _indexed_entities(doc: Any, kind: str) -> list[Any]:
    if kind == "body":
        return model_bodies(doc)
    if kind == "face":
        return model_faces(doc)
    if kind == "edge":
        return model_edges(doc)
    if kind == "vertex":
        vertices = []
        seen = set()
        for edge in model_edges(doc):
            for member in ("GetStartVertex", "GetEndVertex"):
                try:
                    vertex = getattr(edge, member)()
                except Exception:  # noqa: BLE001
                    vertex = None
                if vertex is not None:
                    key = id(getattr(vertex, "_oleobj_", vertex))
                    if key not in seen:
                        seen.add(key)
                        vertices.append(vertex)
        return vertices
    return []


def _select_entities(doc: Any, ext: Any, entities: list[str]) -> int:
    """把具名或索引實體加入同一選取集，回傳成功數量。"""
    selected = 0
    for token in entities:
        parsed = _parse_entity(token)
        if parsed["kind"] == "name":
            for entity_type in ("EDGE", "FACE", "VERTEX"):
                if _select_by_id(
                    ext, parsed["raw"], entity_type, append=selected > 0
                ):
                    selected += 1
                    break
            continue

        available = _indexed_entities(doc, parsed["kind"])
        index = int(parsed["index"])
        if index < 0 or index >= len(available):
            raise SWError(
                f"{parsed['kind']} 索引 {index} 超出範圍（共 {len(available)} 個）"
            )
        if select(available[index], append=selected > 0):
            selected += 1
        else:
            raise SWError(f"無法選取 {parsed['raw']}")
    return selected


def _select_by_id(ext: Any, name: str, entity_type: str, append: bool = False) -> bool:
    """以 SelectByID2 選取具名實體。

    `Callout` 參數是 `VT_BYREF|VT_DISPATCH`，直接傳 None 會得到
    「類型不符」錯誤，因此必須明確包成 VARIANT。
    """
    if pythoncom is None:
        return False
    callout = win32com.client.VARIANT(pythoncom.VT_BYREF | pythoncom.VT_DISPATCH, None)
    try:
        return bool(
            ext.SelectByID2(
                name, entity_type, 0.0, 0.0, 0.0, bool(append), 0, callout, 0
            )
        )
    except Exception as exc:  # noqa: BLE001
        logger.debug("SelectByID2(%r, %s) 失敗: %s", name, entity_type, exc)
        return False


def _measure(file_path: str | None, entities: list[str], clear_selection: bool) -> dict:
    resolved = resolve_document(file_path)
    doc = resolved["doc"]
    ext = safe_get(doc, "Extension", default=None)

    # IMeasure 只對「作用中文件」的選取集生效；非作用中時 Calculate 一律回 False
    _activate(doc)

    if clear_selection:
        safe_call(doc, "ClearSelection2", True, default=None)

    if entities:
        _select_entities(doc, ext, entities)

    # IModelDocExtension.CreateMeasure 是屬性，回傳 IMeasure 物件
    measure = safe_get(ext, "CreateMeasure", default=None)
    if measure is None:
        raise SWError("無法建立量測物件（CreateMeasure 回傳 None）")

    # IMeasure.Calculate 是布林屬性：讀取時即觸發計算，回傳是否成功
    ok = safe_get(measure, "Calculate", default=False)

    # 未成功計算時，各屬性回傳 -1 的哨兵值，不應當成量測結果
    if not ok:
        return {
            "file_path": resolved["path"],
            "requested_entities": list(entities),
            "calculated": False,
            "error": "量測未算出結果：請確認已選取 1～2 個可量測的實體",
        }

    return {
        "file_path": resolved["path"],
        "requested_entities": list(entities),
        "calculated": bool(ok),
        "distance": measure_value(safe_get(measure, "Distance")),
        "normal_distance": measure_value(safe_get(measure, "NormalDistance")),
        "center_distance": measure_value(safe_get(measure, "CenterDistance")),
        "angle": measure_value(safe_get(measure, "Angle"), 4),
        "length": measure_value(safe_get(measure, "Length")),
        "perimeter": measure_value(safe_get(measure, "Perimeter")),
        "area": measure_value(safe_get(measure, "Area")),
        "total_area": measure_value(safe_get(measure, "TotalArea")),
        "diameter": measure_value(safe_get(measure, "Diameter")),
        "radius": measure_value(safe_get(measure, "Radius")),
        "delta": [
            measure_value(safe_get(measure, "DeltaX")),
            measure_value(safe_get(measure, "DeltaY")),
            measure_value(safe_get(measure, "DeltaZ")),
        ],
        "is_parallel": bool(safe_get(measure, "IsParallel", default=False)),
        "is_perpendicular": bool(safe_get(measure, "IsPerpendicular", default=False)),
        "is_intersect": bool(safe_get(measure, "IsIntersect", default=False)),
        "units": {"length": "m", "area": "m^2", "angle": "degree"},
    }


def register_tools(mcp, sw) -> None:
    """把六個唯讀查詢工具註冊到 FastMCP。"""

    async def _dispatch(func, *args, timeout: float | None = None):
        try:
            result = await sw.execute(func, *args, timeout=timeout)
        except SWError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise ToolError(f"查詢失敗: {exc}") from exc
        return json.dumps(result, ensure_ascii=False)

    @mcp.tool()
    async def get_custom_properties(
        file_path: str | None = None,
        config: str | None = None,
    ) -> str:
        """讀取自訂屬性（每組態）。

        Args:
            file_path: 檔案路徑；省略時查詢目前作用中的文件
            config: 只查指定組態；省略時查所有組態
        """
        return await _dispatch(_get_custom_properties, file_path, config)

    @mcp.tool()
    async def get_mass_properties(
        file_path: str | None = None,
        config: str | None = None,
    ) -> str:
        """讀取質量屬性：質量、體積、表面積、密度、重心、慣性矩。

        數值皆為 SI 單位（kg、m^3、m^2、m）。

        Args:
            file_path: 檔案路徑；省略時查詢目前作用中的文件
            config: 指定組態；省略時用目前組態
        """
        return await _dispatch(_get_mass_properties, file_path, config)

    @mcp.tool()
    async def get_bounding_box(
        file_path: str | None = None,
        include_bodies: bool = True,
    ) -> str:
        """讀取實體外框尺寸與中心（模型座標，單位公尺）。

        Args:
            file_path: 檔案路徑；省略時查詢目前作用中的文件
            include_bodies: 是否列出每個本體的個別外框
        """
        return await _dispatch(_get_bounding_box, file_path, include_bodies)

    @mcp.tool()
    async def list_sheets_and_views(
        file_path: str | None = None,
        include_views: bool = True,
    ) -> str:
        """列出工程圖的圖頁與視圖（名稱、型別、比例、尺寸數）。

        Args:
            file_path: 工程圖路徑；省略時查詢目前作用中的文件
            include_views: 是否列出每個圖頁的視圖
        """
        return await _dispatch(_list_sheets_and_views, file_path, include_views)

    @mcp.tool()
    async def get_document_info(file_path: str | None = None) -> str:
        """讀取文件基本資訊：路徑、型別、組態、是否需重建、錯誤特徵。

        Args:
            file_path: 檔案路徑；省略時查詢目前作用中的文件
        """
        return await _dispatch(_get_document_info, file_path)

    @mcp.tool()
    async def measure(
        entities: list[str] | None = None,
        file_path: str | None = None,
        clear_selection: bool = True,
    ) -> str:
        """量測兩實體間距離或角度。

        entities 可傳實體名稱（如 "Line1@Sketch1"、"Face2"），
        或 "face:N"/"edge:N" 指定選取清單中的第 N 個項目。留空則量測
        目前已經選取的實體。

        Args:
            entities: 要量測的實體清單
            file_path: 檔案路徑；省略時用量測目前作用中的文件
            clear_selection: 量測前是否先清除現有選取
        """
        return await _dispatch(_measure, file_path, list(entities or []), clear_selection)
