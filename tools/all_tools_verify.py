"""全工具真機驗證：逐一呼叫 server 註冊的每個 MCP tool，確認真實 COM 通道可操作。

在有安裝 SolidWorks 的主機上手動執行：

    python -X utf8 tools/all_tools_verify.py          # 結束時關閉本腳本建立的文件
    python -X utf8 tools/all_tools_verify.py --keep   # 保留文件供人工檢查

規則：
- 所有零件／組立件／工程圖都建立在 tempfile.mkdtemp(prefix="sw_all_tools_") 內，
  只儲存這些暫存檔，不開啟、不修改使用者文件。
- 每個 tool 經 FastMCP tool manager 呼叫，與 MCP 實際路徑相同（STA worker）。
- 判定以回傳的特徵數／數量差／輸出檔為準，不只看有沒有例外。
- 已知環境限制（線性／圓周陣列、空爆炸視圖等）以 LIMITED 記錄，不算通過。
- print_drawing 只輸出到檔案（physical_print=False）；不呼叫 DeleteExplodeStep。

狀態：
  PASS          COM 操作成功且結果經驗證
  LIMITED       工具經 COM 執行，但回報文件已記載的限制／安全失敗
  FAIL          例外或結果不符
  BLOCKED       前置工具失敗，無法經 MCP 建立驗證狀態
  NOT_VERIFIED  本腳本未涵蓋（新增 tool 後要補）
"""

from __future__ import annotations

import asyncio
import itertools
import json
import math
import os
import sys
import tempfile
import time
import traceback
from typing import Any, Awaitable, Callable

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))


class Limited(Exception):
    """工具有執行，但回報文件已知的限制或安全失敗。"""


class Blocked(Exception):
    """前置工具失敗，無法經 MCP 路徑建立驗證所需的狀態。"""


class Verifier:
    def __init__(self, tools: dict[str, Any]):
        self.tools = tools
        self.records: list[dict] = []
        self.called: set[str] = set()

    async def call(self, name: str, **kwargs) -> Any:
        tool = self.tools.get(name)
        if tool is None:
            raise RuntimeError(f"未註冊的工具 {name}")
        self.called.add(name)
        raw = await tool.run(kwargs, None)
        if isinstance(raw, tuple):
            raw = raw[1] if isinstance(raw[1], (str, dict)) else raw[0]
        if isinstance(raw, list):  # content blocks
            texts = [getattr(item, "text", None) for item in raw]
            texts = [t for t in texts if t]
            raw = texts[-1] if texts else raw
        return json.loads(raw) if isinstance(raw, str) else raw

    async def check(
        self,
        tool: str,
        label: str,
        factory: Callable[[], Awaitable[str]],
    ) -> bool:
        started = time.perf_counter()
        try:
            detail = await factory()
            status = "PASS"
        except Limited as exc:
            detail, status = str(exc), "LIMITED"
        except Blocked as exc:
            detail, status = str(exc), "BLOCKED"
        except Exception as exc:  # noqa: BLE001
            detail, status = f"{type(exc).__name__}: {exc}", "FAIL"
            traceback.print_exc()
        elapsed = time.perf_counter() - started
        self.records.append(
            {"tool": tool, "label": label, "status": status,
             "detail": str(detail)[:600], "seconds": round(elapsed, 2)}
        )
        print(f"[{status}] {tool} — {label}: {str(detail)[:300]}（{elapsed:.2f}s）")
        return status != "FAIL"


def short(value: Any, limit: int = 400) -> str:
    text = json.dumps(value, ensure_ascii=False, default=str)
    return text if len(text) <= limit else text[:limit] + "…"


def require(condition: bool, result: Any) -> None:
    if not condition:
        raise AssertionError(short(result, 900))


def main() -> int:
    import server
    from sw_connection import SWConnection

    conn = SWConnection()
    conn.start()
    tools = dict(server.mcp._tool_manager._tools)
    v = Verifier(tools)
    call = v.call
    check = v.check

    work = tempfile.mkdtemp(prefix="sw_all_tools_")
    path = lambda name: os.path.join(work, name)  # noqa: E731
    P = path("plate.sldprt")
    M = path("model.sldprt")
    S = path("sketch.sldprt")
    C = path("convert.sldprt")
    R = path("revolve.sldprt")
    A1, B1, C1 = path("plate_a.sldprt"), path("plate_b.sldprt"), path("plate_c.sldprt")
    ASM = path("assembly.sldasm")
    D1, D2, D3 = path("plate.slddrw"), path("aligned.slddrw"), path("assembly.slddrw")
    ours = [P, M, S, C, R, A1, B1, C1, ASM, D1, D2, D3]
    print(f"暫存資料夾: {work}\n")

    def list_titles() -> list[tuple[str, str]]:
        app = conn.get_app()
        docs = app.GetDocuments
        docs = docs() if callable(docs) else docs
        return [(str(d.GetTitle), str(d.GetPathName or "")) for d in (docs or [])]

    pre_existing = asyncio.run(conn.execute(list_titles))

    async def new_part(target: str, rect: list[float], depth: float) -> None:
        created = await call("create_part", output_path=target)
        require(created.get("created") and os.path.isfile(target), created)
        sketch = await call("model_sketch", file_path=target, plane="上基準面", rectangles=[rect])
        require(sketch.get("finished"), sketch)
        feature = await call("extrude", file_path=target, depth=depth)
        require(feature.get("created"), feature)
        saved = await call("save_document", file_path=target)
        require(saved.get("saved"), saved)

    async def run() -> None:
        # ================= Tier 0：文件生命週期 =================
        async def t_list_open():
            result = await call("list_open_documents")
            require(isinstance(result.get("count"), int), result)
            return f"{result['count']} 份開啟文件"
        await check("list_open_documents", "列出開啟文件", t_list_open)

        async def t_create_part():
            result = await call("create_part", output_path=P)
            require(result.get("created") and os.path.isfile(P), result)
            return os.path.basename(P)
        if not await check("create_part", "建立零件", t_create_part):
            return

        async def t_model_sketch():
            result = await call(
                "model_sketch", file_path=P, plane="上基準面",
                rectangles=[[-30, -20, 30, 20]], finish=False,
            )
            require(result.get("segment_count", 0) >= 4, result)
            return f"{result['segment_count']} 個圖元，草圖保持編輯"
        await check("model_sketch", "矩形草圖（不結束）", t_model_sketch)

        async def t_fully_define():
            result = await call("fully_define_sketch", file_path=P)
            require(result.get("completed"), result)
            return short(result, 160)
        await check("fully_define_sketch", "完全定義矩形草圖", t_fully_define)

        async def t_finish():
            result = await call("finish_sketch", file_path=P)
            require(result.get("finished"), result)
            return f"草圖 {result.get('sketch_name') or result.get('name')}"
        await check("finish_sketch", "結束草圖", t_finish)

        async def t_extrude():
            result = await call("extrude", file_path=P, depth=10.0)
            require(result.get("created"), result)
            return f"{result['feature']}，實體 {result.get('body_count_after')}"
        if not await check("extrude", "伸長 10mm", t_extrude):
            return

        async def t_cut():
            await call("model_sketch", file_path=P, plane="上基準面",
                       circles=[[-12, 0, 5], [12, 0, 5]])
            result = await call("cut_extrude", file_path=P, through_all=True)
            require(result.get("created"), result)
            return f"{result['feature']}（兩孔貫穿）"
        await check("cut_extrude", "兩孔貫穿除料", t_cut)

        async def t_rebuild():
            result = await call("rebuild_document", file_path=P, top_only=False)
            require(result.get("rebuilt"), result)
            return short(result, 160)
        await check("rebuild_document", "強制重建", t_rebuild)

        async def t_save():
            before = os.path.getmtime(P)
            result = await call("save_document", file_path=P)
            require(result.get("saved") and os.path.getmtime(P) >= before, result)
            return f"{os.path.getsize(P)} bytes"
        await check("save_document", "儲存暫存零件", t_save)

        async def t_close_open():
            closed = await call("close_document", file_path=P)
            open_paths = [os.path.normcase(p) for _, p in await conn.execute(list_titles)]
            require(os.path.normcase(P) not in open_paths, {"closed": closed, "open": open_paths})
            return "零件已不在開啟清單"
        await check("close_document", "關閉零件", t_close_open)

        async def t_open():
            result = await call("open_document", file_path=P)
            listing = await call("list_open_documents")
            paths = [os.path.normcase(d.get("file_path") or "") for d in listing["documents"]]
            require(os.path.normcase(P) in paths, {"open": result, "list": listing})
            return short(result, 160)
        await check("open_document", "重新開啟零件", t_open)

        # ================= Tier 1：唯讀查詢（零件） =================
        async def t_custom_props():
            result = await call("get_custom_properties", file_path=P)
            require(isinstance(result.get("configs"), list) and result["configs"], result)
            return f"{len(result['configs'])} 個組態"
        await check("get_custom_properties", "讀自訂屬性", t_custom_props)

        expected_volume = (60 * 40 * 10 - 2 * math.pi * 25 * 10) * 1e-9

        async def t_mass():
            result = await call("get_mass_properties", file_path=P)
            require(math.isclose(result["volume"], expected_volume, rel_tol=0.01), result)
            return f"volume={result['volume']:.6e} m³（期望 {expected_volume:.6e}）"
        await check("get_mass_properties", "質量屬性", t_mass)

        async def t_bbox():
            result = await call("get_bounding_box", file_path=P)
            size = sorted(result["total_box"]["size"])
            require(all(math.isclose(a, b, abs_tol=1e-4) for a, b in zip(size, [0.01, 0.04, 0.06])), result)
            return f"size={size} m"
        await check("get_bounding_box", "包圍盒 60×40×10", t_bbox)

        async def t_info():
            result = await call("get_document_info", file_path=P)
            require(result.get("type") == "part" and result.get("configurations"), result)
            return f"active={result.get('active_configuration')} rebuild={result.get('needs_rebuild')}"
        await check("get_document_info", "文件資訊", t_info)

        faces = {}

        async def t_faces():
            result = await call("list_model_faces", file_path=P)
            require(result.get("count", 0) >= 8, result)
            faces["items"] = result["items"]
            return f"{result['count']} 面"
        await check("list_model_faces", "列出面", t_faces)

        async def t_edges():
            result = await call("list_model_edges", file_path=P)
            require(result.get("count", 0) >= 12, result)
            return f"{result['count']} 邊"
        await check("list_model_edges", "列出邊", t_edges)

        async def t_measure():
            planar = [f for f in faces.get("items", []) if f.get("planar")]
            pairs = []
            for a, b in itertools.combinations(planar, 2):
                if all(math.isclose(x, y, rel_tol=0.01, abs_tol=1e-7) for x, y in zip(sorted(a["size"]), sorted(b["size"]))):
                    pairs.append((math.dist(a["center"], b["center"]), a["index"], b["index"]))
            require(bool(pairs), faces)
            expected, first, second = max(pairs)
            result = await call("measure", file_path=P, entities=[f"face:{first}", f"face:{second}"])
            require(result.get("calculated") and math.isclose(result["distance"], expected, abs_tol=1e-5), result)
            return f"face:{first}↔face:{second} = {result['distance']} m"
        await check("measure", "相對平面距離", t_measure)

        async def t_features():
            result = await call("list_model_features", file_path=P)
            modeling = [f for f in result["features"] if not f.get("system")]
            require(len(modeling) >= 3, result)
            return f"{len(modeling)} 個建模特徵"
        await check("list_model_features", "特徵清單", t_features)

        async def t_sketches():
            result = await call("list_sketches", file_path=P)
            items = result.get("sketches") or result.get("items") or []
            require(len(items) >= 2 or result.get("count", 0) >= 2, result)
            return f"{result.get('count', len(items))} 個草圖"
        await check("list_sketches", "草圖清單", t_sketches)

        async def exact_title(target: str) -> str:
            # get_feature_tree 以區分大小寫比對標題；用 list_open_documents 回報的名稱
            listing = await call("list_open_documents")
            for item in listing["documents"]:
                if os.path.normcase(item.get("file_path") or "") == os.path.normcase(target):
                    return item["file_name"]
            raise AssertionError(f"{target} 未開啟：{short(listing)}")

        async def t_tree():
            result = await call("get_feature_tree", doc_name=await exact_title(P))
            features = result.get("features") or []
            require(len(features) >= 3, result)
            return f"{len(features)} 個特徵"
        await check("get_feature_tree", "特徵樹（依文件名）", t_tree)

        async def t_capture_view():
            result = await call("capture_view", doc_name=P, views=["front", "isometric"])
            captures = result.get("captures") or []
            ok = [c for c in captures if c.get("path") and os.path.isfile(c["path"])]
            require(result.get("total_views") == 2 and len(ok) == 2, result)
            return f"{len(ok)} 張截圖"
        await check("capture_view", "front + isometric", t_capture_view)

        async def t_probe_display():
            await call("open_document", file_path=P)
            result = await call("probe_display_api")
            require(isinstance(result, dict) and result, result)
            return short(result, 160)
        await check("probe_display_api", "顯示 API 診斷", t_probe_display)

        # ================= Tier 3：建模（M） =================
        async def t_model_setup():
            created = await call("create_part", output_path=M)
            require(created.get("created"), created)
            await call("model_sketch", file_path=M, plane="上基準面", rectangles=[[-20, -20, 20, 20]])
            result = await call("extrude", file_path=M, depth=20.0)
            require(result.get("created"), result)
            return "40×40×20 方塊"
        if await check("extrude", "建模用方塊", t_model_setup):
            async def t_fillet():
                result = await call("add_fillet", file_path=M, radius=3.0,
                                    edge_filter={"axis": "z", "pick": "max", "count": 1})
                require(result.get("created"), result)
                return f"{result['feature']}，{result['selection']['count']} 條邊"
            await check("add_fillet", "頂層邊 R3", t_fillet)

            async def t_chamfer():
                result = await call("add_chamfer", file_path=M, distance=2.0,
                                    edge_filter={"axis": "z", "pick": "min", "count": 1})
                require(result.get("created"), result)
                return result["feature"]
            await check("add_chamfer", "底層邊 2mm", t_chamfer)

            async def t_shell():
                result = await call("add_shell", file_path=M, thickness=2.0,
                                    face_filter={"axis": "z", "pick": "max", "count": 1})
                require(result.get("created"), result)
                return result["feature"]
            await check("add_shell", "頂面開口 2mm", t_shell)

            axis_name: dict[str, str] = {}

            async def t_offset_plane():
                result = await call("insert_ref_plane_offset", file_path=M, base_plane="top", distance=40.0)
                require(result.get("created") and result["ref_plane_count_after"] > result["ref_plane_count_before"], result)
                return result["feature"]
            await check("insert_ref_plane_offset", "上基準面偏移 40", t_offset_plane)

            async def t_axis():
                result = await call("insert_axis", file_path=M, references=["front", "right"])
                require(result["ref_axis_count_after"] > result["ref_axis_count_before"], result)
                axis_name["name"] = result.get("feature") or "基準軸1"
                return f"{axis_name['name']}（前∩右）"
            await check("insert_axis", "兩面交線軸", t_axis)

            async def t_angle_plane():
                result = await call("insert_ref_plane_angle", file_path=M, base_plane="front",
                                    angle=30.0, edge_or_axis=axis_name.get("name"))
                require(result.get("created") and result["ref_plane_count_after"] > result["ref_plane_count_before"], result)
                return f"{result['feature']}（繞 {axis_name.get('name')} 30°）"
            await check("insert_ref_plane_angle", "繞基準軸 30°", t_angle_plane)

            async def t_ref_plane():
                result = await call("insert_ref_plane", file_path=M, references=["right"], distances=[15.0])
                require(result.get("created") and result["ref_plane_count_after"] > result["ref_plane_count_before"], result)
                return result["feature"]
            await check("insert_ref_plane", "右基準面距離 15", t_ref_plane)

            async def ref_points() -> int:
                tree = await call("get_feature_tree", doc_name=await exact_title(M), include_all=True)
                return sum(1 for f in tree.get("features", []) if f.get("type") == "RefPoint")

            async def t_ref_point():
                before = await ref_points()
                result = await call("insert_ref_point", file_path=M, point_type="intersection",
                                    references=[axis_name.get("name", "基準軸1"), "上基準面"])
                after = await ref_points()
                tool_delta = result["reference_count_after"] - result["reference_count_before"]
                require(after > before and tool_delta > 0,
                        {"feature_tree_RefPoint": [before, after], "tool": result})
                return f"RefPoint {before}→{after}"
            await check("insert_ref_point", "交點參考點（特徵樹交叉核對）", t_ref_point)

            async def t_coord():
                result = await call("insert_coordinate_system", file_path=M, origin="原點")
                require(result.get("created") and result["after"] > result["before"], result)
                return result["feature"]
            await check("insert_coordinate_system", "原點座標系統", t_coord)

            async def t_list_ref():
                result = await call("list_reference_geometry", file_path=M)
                kinds = {item["type"] for item in result["items"]}
                expected = {"plane", "axis", "coordinate_system"}
                if await ref_points() > 0:
                    expected.add("point")
                require(expected <= kinds, {"expected": sorted(expected), "result": result})
                return f"{result['count']} 項：{sorted(kinds)}"
            await check("list_reference_geometry", "列出參考幾何", t_list_ref)

            async def t_seed():
                await call("model_sketch", file_path=M, plane="top", circles=[[10, 10, 2]])
                result = await call("extrude", file_path=M, depth=6.0)
                require(result.get("created"), result)
                return result["feature"]
            if await check("extrude", "陣列種子凸塊", t_seed):
                async def t_linear():
                    result = await call("linear_pattern", file_path=M, count=3, spacing=10.0, direction="top")
                    if result.get("created"):
                        require(result["feature_count_after"] > result["feature_count_before"], result)
                        return f"建立 {result['feature']}"
                    require(result["feature_count_after"] == result["feature_count_before"] and result.get("warnings"), result)
                    raise Limited("FeatureLinearPattern5 經 COM 不建特徵；已快速安全失敗並回報警告")
                await check("linear_pattern", "線性陣列", t_linear)

                async def t_circular():
                    result = await call("circular_pattern", file_path=M, count=4, angle=360.0,
                                        axis=axis_name.get("name", "基準軸1"))
                    if result.get("created"):
                        require(result["feature_count_after"] > result["feature_count_before"], result)
                        return f"建立 {result['feature']}"
                    require(result["feature_count_after"] == result["feature_count_before"] and result.get("warnings"), result)
                    raise Limited("FeatureCircularPattern5 經 COM 不建特徵；已快速安全失敗並回報警告")
                await check("circular_pattern", "圓周陣列", t_circular)

                async def t_mirror():
                    result = await call("mirror_features", file_path=M, plane="right")
                    require(result.get("created") and result["feature_count_after"] > result["feature_count_before"], result)
                    return result["feature"]
                await check("mirror_features", "右基準面鏡射", t_mirror)

        # ================= Tier 3.2：草圖修改（S、C） =================
        async def t_sketch_part():
            created = await call("create_part", output_path=S)
            require(created.get("created"), created)
            return "草圖零件"
        if await check("create_part", "草圖修改用零件", t_sketch_part):
            async def t_create_sketch():
                result = await call("create_sketch", file_path=S, plane="上基準面")
                require(result.get("sketch_opened"), result)
                return short(result, 160)
            await check("create_sketch", "上基準面空白草圖", t_create_sketch)

            async def t_sketch_fillet():
                await call("model_sketch", file_path=S, lines=[[-15, 0, 0, 0], [0, 0, 0, 15]], finish=False)
                result = await call("sketch_fillet", file_path=S, segment_indices=[0, 1], radius=2.0)
                require(result.get("created"), result)
                await call("finish_sketch", file_path=S)
                return short(result, 160)
            await check("sketch_fillet", "L 形轉角 R2", t_sketch_fillet)

            async def t_sketch_chamfer():
                await call("create_sketch", file_path=S, plane="前基準面")
                await call("model_sketch", file_path=S, lines=[[-15, 0, 0, 0], [0, 0, 0, 15]], finish=False)
                # chamfer_type=2 是 swSketchChamfer_DistanceEqual；工具預設 0 是距離-角度
                result = await call("sketch_chamfer", file_path=S, segment_indices=[0, 1],
                                    distance=2.0, chamfer_type=2)
                require(result.get("created"), result)
                await call("finish_sketch", file_path=S)
                return short(result, 160)
            await check("sketch_chamfer", "L 形轉角倒角 2", t_sketch_chamfer)

            async def t_trim():
                await call("create_sketch", file_path=S, plane="右基準面")
                await call("model_sketch", file_path=S, lines=[[-20, 0, 20, 0], [0, -10, 0, 10]], finish=False)
                result = await call("trim_sketch", file_path=S, segment_index=0, point=[15.0, 0.0])
                require(result.get("trimmed") or result.get("created") or result.get("success"), result)
                await call("finish_sketch", file_path=S)
                return short(result, 200)
            await check("trim_sketch", "修剪十字線右段", t_trim)

            async def t_offset():
                await call("create_sketch", file_path=S, plane="上基準面")
                await call("model_sketch", file_path=S, rectangles=[[-10, -10, 10, 10]], finish=False)
                result = await call("offset_sketch", file_path=S, segment_indices=[0], distance=3.0, chain=True)
                require(result.get("created") or result.get("offset") or result.get("success"), result)
                await call("finish_sketch", file_path=S)
                return short(result, 200)
            await check("offset_sketch", "矩形鏈偏移 3", t_offset)

        async def t_convert():
            await new_part(C, [-15, -15, 15, 15], 8.0)
            await call("create_sketch", file_path=C, plane="上基準面")
            result = await call("convert_sketch_entities", file_path=C, edge_indices=[0, 1, 2, 3])
            require(result.get("created") or result.get("converted") or result.get("success"), result)
            finished = await call("finish_sketch", file_path=C)
            require(finished.get("finished"), finished)
            return short(result, 200)
        await check("convert_sketch_entities", "模型邊轉換為草圖", t_convert)

        async def t_revolve():
            created = await call("create_part", output_path=R)
            require(created.get("created"), created)
            await call("model_sketch", file_path=R, plane="前基準面",
                       centerlines=[[0, -20, 0, 20]], rectangles=[[10, -10, 20, 10]])
            result = await call("revolve", file_path=R, angle=360.0)
            require(result.get("created"), result)
            return f"{result['feature']}，實體 {result.get('body_count_after')}"
        await check("revolve", "繞中心線 360°", t_revolve)

        # ================= Tier 3：組立件 =================
        names: dict[str, str] = {}

        async def t_plates():
            await new_part(A1, [-15, -15, 15, 15], 6.0)
            await new_part(B1, [-10, -10, 10, 10], 6.0)
            await new_part(C1, [-5, -5, 5, 5], 6.0)
            return "3 個板材"
        if not await check("save_document", "建立並儲存 3 個板材", t_plates):
            return

        async def t_create_asm():
            result = await call("create_assembly", output_path=ASM)
            require(result.get("created") and os.path.isfile(ASM), result)
            return os.path.basename(ASM)
        if not await check("create_assembly", "建立組立件", t_create_asm):
            return

        async def t_add_component():
            result = await call("add_component", part_path=A1, assembly_path=ASM, x=0, y=0, z=0)
            require(result.get("created"), result)
            names["a"] = result["component"]
            return names["a"]
        await check("add_component", "加入板材 A", t_add_component)

        async def t_insert_components():
            result = await call("insert_components", assembly_path=ASM, parts=[
                {"path": B1, "x": 0, "y": 0, "z": 6},
                {"path": C1, "x": 60, "y": 0, "z": 0},
            ])
            items = result.get("components") or result.get("results") or []
            created = [i for i in items if i.get("created")]
            require(len(created) == 2, result)
            names["b"], names["c"] = created[0]["component"], created[1]["component"]
            return f"{names['b']}, {names['c']}"
        await check("insert_components", "一次加入 B、C", t_insert_components)

        async def t_fix():
            result = await call("fix_components", assembly_path=ASM, component_names=[names["a"]], fix=True)
            states = result.get("components") or []
            require(states and all(s.get("fixed") for s in states), result)
            return f"{names['a']} 已固定"
        await check("fix_components", "固定 A", t_fix)

        async def t_interference():
            result = await call("check_interference", assembly_path=ASM)
            require(result.get("component_count", 0) >= 3 and result.get("interference_count", 0) > 0, result)
            return f"{result['component_count']} 元件，干涉 {result['interference_count']} 處"
        await check("check_interference", "全部元件", t_interference)

        async def t_interference_between():
            result = await call("check_interference_between", assembly_path=ASM,
                                component_a=names["a"], component_b=names["c"])
            require("interference_count" in result or "has_interference" in result, result)
            return short(result, 200)
        await check("check_interference_between", "A 與 C（不相交）", t_interference_between)

        async def t_exploded():
            result = await call("create_exploded_view", assembly_path=ASM)
            require(result.get("names"), result)
            if result.get("step_count", 0) == 0:
                raise Limited(f"建立 {result['names']}；COM 無法加入爆炸步驟（文件已記載）")
            return short(result, 160)
        await check("create_exploded_view", "建立爆炸視圖", t_exploded)

        async def t_show():
            shown = await call("show_exploded_view", assembly_path=ASM, show=True)
            collapsed = await call("show_exploded_view", assembly_path=ASM, show=False)
            require(not shown.get("error") and not collapsed.get("error"), {"show": shown, "collapse": collapsed})
            return f"show={short(shown, 120)} collapse={short(collapsed, 120)}"
        await check("show_exploded_view", "顯示／收合", t_show)

        async def t_steps():
            result = await call("list_explode_steps", assembly_path=ASM)
            require(isinstance(result, dict), result)
            return short(result, 200)
        await check("list_explode_steps", "唯讀列出步驟", t_steps)

        transforms: list[dict] = []

        async def t_explode_demo():
            result = await call("explode_demo_by_transform", assembly_path=ASM,
                                component_names=[names["c"]], displacement=20.0, axis="z")
            require(result.get("moved_count", 0) > 0, result)
            transforms.extend(i for i in result["components"] if i.get("moved"))
            return f"移動 {result['moved_count']} 個元件"
        if await check("explode_demo_by_transform", "平移 C 20mm", t_explode_demo):
            async def t_restore():
                result = await call("restore_explode_demo", assembly_path=ASM, transforms=transforms)
                require(all(i.get("restored") for i in result["components"] if i.get("moved")), result)
                return f"還原 {result.get('moved_count')} 個元件"
            await check("restore_explode_demo", "精確還原 C", t_restore)

        async def t_oriented():
            await call("open_document", file_path=ASM)
            result = await call("capture_view_oriented", doc_name=ASM, resolution="low")
            require(result.get("path") and os.path.isfile(result["path"]), result)
            return f"{result['size_bytes']} bytes，{result['components']} 元件"
        await check("capture_view_oriented", "組立件任意角度截圖", t_oriented)

        async def t_mate():
            attempts = []
            for index in range(6):
                try:
                    result = await call("add_mate", assembly_path=ASM, mate_type="parallel",
                                        references=[f"{names['c']}.face:{index}", "top"])
                except Exception as exc:  # noqa: BLE001
                    attempts.append(f"face:{index} {exc}")
                    continue
                if result.get("created") and result["mate_count_after"] > result["mate_count_before"]:
                    return f"{names['c']}.face:{index} ∥ 上基準面（試 {index + 1} 次）"
                attempts.append(f"face:{index} error={result.get('error_status')}")
            raise AssertionError("; ".join(attempts))
        await check("add_mate", "C 的面平行上基準面", t_mate)

        async def t_read_mates():
            await call("open_document", file_path=ASM)
            result = await call("read_assembly_mates", part_name=names["c"])
            require(result.get("total_mates", 0) >= 1, result)
            return f"{result['total_mates']} 個配合"
        await check("read_assembly_mates", "讀 C 的配合", t_read_mates)

        async def t_asm_tree():
            result = await call("get_feature_tree", doc_name=await exact_title(ASM))
            require(result.get("features") is not None, result)
            return f"{len(result['features'])} 個特徵"
        await check("get_feature_tree", "組立件特徵樹", t_asm_tree)

        saved = await call("save_document", file_path=ASM)
        require(saved.get("saved"), saved)

        # ================= Tier 4：模型輸出 =================
        export_dir = path("exports")

        async def t_export_step():
            result = await call("export_to_format", file_path=P, format="step", output_dir=export_dir)
            require(result.get("created") and result.get("size_bytes", 0) > 0, result)
            return f"{result['size_bytes']} bytes via {result.get('api')}"
        await check("export_to_format", "零件 STEP", t_export_step)

        async def t_batch():
            result = await call("batch_export", file_paths=[A1, B1], output_dir=path("batch"), format="step")
            require(result.get("succeeded") == 2 and result.get("failed") == 0, result)
            return "2/2 STEP"
        await check("batch_export", "兩個零件 STEP", t_batch)

        async def t_refs():
            result = await call("check_external_references", file_path=ASM)
            require(result.get("read_only") and result.get("reference_count", 0) >= 3, result)
            return f"{result['reference_count']} 參考，broken={result.get('broken_count')}"
        await check("check_external_references", "組立件相依", t_refs)

        async def t_pack():
            result = await call("pack_and_go", file_path=ASM, destination=path("pack"),
                                include_drawings=False, flatten=True)
            require(result.get("created") and result.get("document_count", 0) >= 4, result)
            note = f"{result['document_count']} 份文件"
            if result.get("api") and "fallback" in str(result.get("api")).lower() or result.get("fallback"):
                raise Limited(f"{note}；原生 GetPackAndGo 被拒，使用相依檔複製 fallback")
            return note
        await check("pack_and_go", "組立件打包", t_pack)

        # ================= Tier 1/2：零件工程圖 D1 =================
        async def t_create_drawing():
            result = await call("create_drawing", paper_size="A3")
            require(isinstance(result, dict) and not result.get("error"), result)
            return short(result, 160)
        if not await check("create_drawing", "A3 工程圖", t_create_drawing):
            return

        view_pos: dict[str, dict] = {}

        async def t_std_views():
            result = await call("insert_standard_views", source_doc=P,
                                views=["front", "top", "right", "isometric"], scale=1.0, paper_size="A3")
            require(result.get("count") == 4, result)
            for item in result["views"]:
                view_pos[item["view"]] = item["position"]
            return "front/top/right/isometric"
        if not await check("insert_standard_views", "四個獨立視圖", t_std_views):
            return
        saved = await call("save_document", output_path=D1)
        require(saved.get("saved") and os.path.isfile(D1), saved)

        view_names: list[str] = []

        async def t_views_detail():
            result = await call("list_views_detail", file_path=D1)
            view_names.extend(i["name"] for i in result["views"] if i.get("name") and i.get("type") not in (1,))
            require(len(view_names) >= 4, result)
            return f"{view_names}"
        if not await check("list_views_detail", "視圖明細", t_views_detail):
            return
        front, top, right, iso = view_names[:4]

        async def t_sheets():
            result = await call("list_sheets_and_views", file_path=D1)
            require(result["sheet_count"] >= 1 and sum(s["view_count"] for s in result["sheets"]) >= 4, result)
            return f"{result['sheet_count']} 圖頁"
        await check("list_sheets_and_views", "圖頁與視圖", t_sheets)

        await call("open_document", file_path=D1)

        # 基準標籤與中斷視圖放在任何其他註記之前：首輪在已有尺寸／符號的視圖上
        # 基準 A 未插入，單獨重測（乾淨視圖）則成功。
        async def t_gtol():
            result = await call("add_datum_and_gtol", file_path=D1, view_name=front,
                                datum_letters=["A"], gtol_text="0.1|A")
            require(result.get("datum_tags_added", 0) > 0 and result.get("gtol_created"), result)
            return "基準 A + 幾何公差"
        await check("add_datum_and_gtol", "基準 A + GTOL（乾淨視圖）", t_gtol)

        async def t_break():
            pos = view_pos["right"]
            result = await call("create_break_view", file_path=D1, view_name=right, direction="horizontal",
                                horizontal_positions=[(pos["y"] - 2) / 1000, (pos["y"] + 2) / 1000])
            require(result.get("view_broken"), result)
            return short(result, 200)
        await check("create_break_view", "右視圖水平中斷", t_break)

        async def dimension_total(target: str) -> int:
            sheets = await call("list_sheets_and_views", file_path=target)
            return sum(view.get("dimension_count") or 0
                       for sheet in sheets["sheets"] for view in sheet["views"])

        async def t_model_dims():
            before = await dimension_total(D1)
            await call("open_document", file_path=D1)
            result = await call("insert_model_dimensions", view_name=None)
            after = await dimension_total(D1)
            require(after > before, {"before": before, "after": after, "result": result})
            return f"視圖尺寸 {before}→{after}"
        await check("insert_model_dimensions", "匯入模型尺寸（以視圖尺寸數判定）", t_model_dims)
        await call("open_document", file_path=D1)

        edges_by_view: dict[str, list] = {}

        async def t_probe_edges():
            result = await call("probe_drawing_edges", view_name=None)
            for item in result["views"]:
                edges_by_view[item["view"]] = item["edges"]
            require(sum(len(e) for e in edges_by_view.values()) > 0, result)
            return ", ".join(f"{k}:{len(e)}" for k, e in edges_by_view.items())
        await check("probe_drawing_edges", "全部視圖邊線", t_probe_edges)

        async def t_add_dimension():
            lines = [e for e in edges_by_view.get(front, []) if e.get("type") == "line" and e.get("start") and e.get("end")]
            horiz = [e for e in lines if abs(e["start"]["y"] - e["end"]["y"]) < 1e-3]
            require(len(horiz) >= 2, {"front_edges": edges_by_view.get(front)})
            low = min(horiz, key=lambda e: e["midpoint"]["y"])
            high = max(horiz, key=lambda e: e["midpoint"]["y"])
            spec = lambda e: {"index": e["index"], "x": e["midpoint"]["x"], "y": e["midpoint"]["y"]}  # noqa: E731
            result = await call("add_dimension", view_name=front, edge1=spec(low), edge2=spec(high))
            require(result.get("status") in ("added", "created", "success", "done") or result.get("created") or result.get("value") is not None, result)
            return short(result, 200)
        await check("add_dimension", "前視圖兩水平邊距離", t_add_dimension)

        async def t_auto_ref():
            result = await call("auto_add_reference_dimensions", view_name=top, phase="all")
            added = result.get("dimensions_added")
            require(added is not None and added > 0, result)
            return short(result, 200)
        await check("auto_add_reference_dimensions", "上視圖外形與圓", t_auto_ref)

        async def t_sheet_props():
            result = await call("set_sheet_properties", file_path=D1, revision_table=True,
                                revision_position="top_right", revision_value="A")
            require(any("修訂表" in c for c in result.get("changes", [])), result)
            return result["changes"]
        await check("set_sheet_properties", "修訂表 + 版次 A", t_sheet_props)

        async def t_centers():
            result = await call("add_center_lines_and_marks", file_path=D1, max_marks=20)
            require(result.get("total_center_marks_added", 0) > 0, result)
            return f"中心記號 {result['total_center_marks_added']}、中心線 {result.get('total_center_lines_added')}"
        await check("add_center_lines_and_marks", "自動中心記號", t_centers)

        # 孔表必須在孔標註之前：SW 2024 同一視圖已有孔標註時 InsertHoleTable2 不建表
        async def t_hole_table():
            result = await call("insert_hole_table", file_path=D1, view_name=top, x=0.30, y=0.25)
            require(result.get("created") and result.get("holes_selected", 0) >= 2, result)
            listing = await call("list_tables", file_path=D1)
            return f"{result['holes_selected']} 孔；工程圖表格 {listing['table_count']} 張"
        await check("insert_hole_table", "上視圖孔表（孔標註之前）", t_hole_table)

        async def t_hole_callouts():
            result = await call("add_hole_callouts", file_path=D1, view_name=top)
            created = result.get("callouts_created", 0)
            require(created > 0, result)
            return f"{created} 個孔標註；警告 {len(result.get('warnings', []))} 則"
        await check("add_hole_callouts", "上視圖兩孔", t_hole_callouts)

        async def t_surface():
            result = await call("add_surface_finish", file_path=D1, view_name=front, roughness="3.2")
            require(result.get("surface_finish_created"), result)
            return "Ra 3.2"
        await check("add_surface_finish", "表面粗糙度", t_surface)

        async def t_weld():
            result = await call("add_weld_symbol", file_path=D1, view_name=front,
                                weld_type="fillet", size="3", length="20")
            require(result.get("weld_created"), result)
            return "fillet 3/20"
        await check("add_weld_symbol", "熔接符號", t_weld)

        async def t_note():
            result = await call("add_note", file_path=D1, text="ALL TOOLS VERIFY", x=0.05, y=0.05)
            require(result.get("created"), result)
            return f"positioned={result.get('positioned')}"
        await check("add_note", "文字註記", t_note)

        async def t_rev_symbol():
            result = await call("add_revision_symbol", file_path=D1, view_name=front, count=1, x=0.15, y=0.05)
            require(result.get("created") == 1, result)
            return "1 個修訂符號"
        await check("add_revision_symbol", "修訂符號", t_rev_symbol)

        async def t_jog():
            result = await call("add_multi_jog_leader", file_path=D1, view_name=front,
                                points=[[0.08, 0.06, 0.0], [0.10, 0.08, 0.0], [0.13, 0.08, 0.0]])
            require(result.get("created"), result)
            return "3 點引線"
        await check("add_multi_jog_leader", "多段引線", t_jog)

        table_index: dict[str, int] = {}

        async def t_general_table():
            result = await call("insert_general_table", file_path=D1, x=0.02, y=0.28, rows=3, columns=3, title="VERIFY")
            require(result.get("created") or (result.get("rows") == 3 and result.get("columns") == 3), result)
            return short(result, 160)
        await check("insert_general_table", "3×3 一般表格", t_general_table)

        async def t_list_tables():
            result = await call("list_tables", file_path=D1)
            tables = result.get("tables") or []
            require(len(tables) >= 1, result)
            general = [t for t in tables if not t.get("is_bom")]
            table_index["general"] = (general[-1] if general else tables[-1]).get("index", len(tables) - 1)
            return f"{len(tables)} 張表"
        await check("list_tables", "零件圖表格", t_list_tables)

        async def t_export_table():
            target = path("general_table.csv")
            result = await call("export_table", file_path=D1, output_path=target, export_format="csv",
                                table_index=table_index.get("general", 0))
            out = result.get("output_path") or target
            require(os.path.isfile(out) and os.path.getsize(out) > 0, result)
            return f"{os.path.basename(out)} {os.path.getsize(out)} bytes"
        await check("export_table", "一般表格 → CSV", t_export_table)

        async def t_section():
            pos = view_pos["front"]
            result = await call("insert_section_view", parent_view=front, label="A",
                                section_line={"start": {"x": pos["x"] - 45, "y": pos["y"]},
                                              "end": {"x": pos["x"] + 45, "y": pos["y"]}})
            require(isinstance(result, dict) and (result.get("status") in ("created", "inserted", "success") or result.get("view") or result.get("view_name")), result)
            return short(result, 200)
        await check("insert_section_view", "前視圖剖面 A", t_section)

        async def t_detail():
            pos = view_pos["top"]
            result = await call("insert_detail_view", parent_view=top, label="B", radius=10.0,
                                center={"x": pos["x"] - 12, "y": pos["y"]})
            require(isinstance(result, dict) and (result.get("status") in ("created", "inserted", "success") or result.get("view") or result.get("view_name")), result)
            return short(result, 200)
        await check("insert_detail_view", "上視圖局部放大 B", t_detail)

        async def t_aux():
            result = await call("create_auxiliary_view", file_path=D1, reference_view=front, edge_index=0,
                                x=0.33, y=0.22)
            require(result.get("created"), result)
            return short(result, 200)
        await check("create_auxiliary_view", "前視圖輔助視圖", t_aux)

        async def t_crop():
            result = await call("crop_view", file_path=D1, view_name=iso, crop_type=0, use_outline=True)
            require(result.get("cropped"), result)
            return f"輪廓 {result.get('profile_segments')} 段"
        await check("crop_view", "等角視圖裁切", t_crop)

        async def t_breakout():
            result = await call("create_break_out_section", file_path=D1, view_name=top, depth=0.005)
            require(result.get("created"), result)
            return f"sections={result.get('sections_after')}"
        await check("create_break_out_section", "上視圖局部剖視", t_breakout)

        async def t_capture_drawing():
            await call("open_document", file_path=D1)
            result = await call("capture_drawing", resolution="low")
            require(result.get("size_bytes", 0) > 0, result)
            return f"{result['size_bytes']} bytes"
        await check("capture_drawing", "工程圖截圖", t_capture_drawing)

        async def t_pdf():
            target = path("plate.pdf")
            await call("open_document", file_path=D1)
            result = await call("save_as_pdf", output_path=target)
            require(os.path.isfile(target) and os.path.getsize(target) > 0, result)
            return f"{os.path.getsize(target)} bytes"
        await check("save_as_pdf", "輸出 PDF", t_pdf)

        async def t_dxf():
            result = await call("export_to_format", file_path=D1, format="dxf", output_dir=export_dir)
            require(result.get("created") and result.get("size_bytes", 0) > 0, result)
            return f"{result['size_bytes']} bytes"
        await check("export_to_format", "工程圖 DXF", t_dxf)

        async def t_print():
            target = path("plate.prn")
            result = await call("print_drawing", file_path=D1, printer="NPI3C8C0C (HP LaserJet P2055dn)",
                                output_path=target, pages=[[1, 1]], physical_print=False)
            require(result.get("created") and result.get("size_bytes", 0) > 0, result)
            return f"FILE: {result['size_bytes']} bytes"
        await check("print_drawing", "只列印到檔案", t_print)

        async def t_save_drawing():
            await call("open_document", file_path=D1)
            before = os.path.getmtime(D1)
            result = await call("save_drawing")
            require(os.path.getmtime(D1) >= before and not result.get("error"), result)
            return short(result, 160)
        await check("save_drawing", "儲存暫存工程圖", t_save_drawing)

        # ================= 投影對齊與自訂角度視圖 D2 =================
        async def t_aligned():
            await call("create_drawing", paper_size="A3")
            result = await call("insert_standard_views_aligned", source_doc=P)
            saved = await call("save_document", output_path=D2)
            require(saved.get("saved"), saved)
            details = await call("list_views_detail", file_path=D2)
            require(details["view_count"] >= 3, {"insert": result, "views": details})
            return f"{details['view_count']} 個投影對齊視圖"
        await check("insert_standard_views_aligned", "第一角法三視圖", t_aligned)

        async def t_custom_view():
            result = await call("insert_custom_view", source_doc=P, orientation={"x": 30, "y": 45, "z": 0},
                                position={"x": 320, "y": 220})
            require(isinstance(result, dict) and (result.get("view") or result.get("view_name") or result.get("status") in ("created", "inserted")), result)
            return short(result, 200)
        await call("open_document", file_path=D2)
        await check("insert_custom_view", "XYZ 自訂角度", t_custom_view)
        saved = await call("save_document", file_path=D2)
        require(saved.get("saved"), saved)

        # ================= 組立件工程圖 D3：氣球與 BOM =================
        async def t_asm_drawing():
            await call("create_drawing", paper_size="A3")
            result = await call("insert_standard_views", source_doc=ASM, views=["isometric"], scale=1.0, paper_size="A3")
            require(result.get("count") == 1, result)
            saved = await call("save_document", output_path=D3)
            require(saved.get("saved"), saved)
            return "等角視圖"
        if not await check("insert_standard_views", "組立件等角視圖", t_asm_drawing):
            return
        details = await call("list_views_detail", file_path=D3)
        asm_view = [i["name"] for i in details["views"] if i.get("name")][-1]
        await call("open_document", file_path=D3)

        async def t_balloon():
            result = await call("insert_balloon", view_name=asm_view)
            balloons = result.get("balloons") or []
            require(len(balloons) > 0 or result.get("count", 0) > 0, result)
            return f"{len(balloons) or result.get('count')} 顆氣球"
        await check("insert_balloon", "自動氣球", t_balloon)

        async def t_bom():
            result = await call("insert_bom_table", view_name=asm_view, x=20.0, y=280.0)
            require(result.get("status") == "done" and (result.get("rows") or 0) >= 4, result)
            return f"組態 {result.get('configuration')}，{result['rows']} 列（含表頭）"
        bom_ok = await check("insert_bom_table", "Top-Level BOM（3 個元件）", t_bom)

        async def t_sort():
            if not bom_ok:
                raise Blocked("insert_bom_table 失敗；表格工具只認得經 MCP 插入並登記的表格")
            listing = await call("list_tables", file_path=D3)
            bom = [t for t in listing.get("tables", []) if t.get("is_bom")]
            require(bom, listing)
            result = await call("sort_bom_table", file_path=D3, table_index=bom[0].get("index", 0),
                                column_index=1, ascending=False, sort_method="literal")
            rows = (result.get("column_values_after") or [])[1:]
            require(result.get("applied") and len(rows) >= 3 and rows == sorted(rows, reverse=True), result)
            return f"名稱欄 {result['column_values_before'][1:]} → {rows}"
        await check("sort_bom_table", "BOM 依名稱遞減", t_sort)

        async def t_export_bom():
            if not bom_ok:
                raise Blocked("insert_bom_table 失敗")
            target = path("bom.csv")
            listing = await call("list_tables", file_path=D3)
            index = next(t["index"] for t in listing["tables"] if t.get("is_bom"))
            await call("export_table", file_path=D3, output_path=target, export_format="csv", table_index=index)
            with open(target, encoding="utf-8", errors="replace") as fh:
                lines = [line for line in fh.read().splitlines() if line.strip()]
            require(len(lines) >= 4, lines)
            return f"{len(lines)} 行"
        await check("export_table", "BOM → CSV", t_export_bom)

        async def t_list_balloons():
            result = await call("list_balloons", file_path=D3)
            if result.get("balloon_count", 0) == 0 and result.get("warnings"):
                raise Limited(f"IView::GetNotes 對模型視圖回 0：{result['warnings']}")
            require(result.get("balloon_count", 0) > 0, result)
            return f"{result['balloon_count']} 顆氣球"
        await check("list_balloons", "列出氣球", t_list_balloons)

        async def t_stacked():
            result = await call("add_stacked_balloon", file_path=D3, view_name=asm_view, edge_indices=[0, 1])
            require(result.get("created") or result.get("notes_after", 0) > result.get("notes_before", 0), result)
            return f"edges={result.get('edges_selected')} notes {result.get('notes_before')}→{result.get('notes_after')}"
        await check("add_stacked_balloon", "堆疊氣球", t_stacked)

        async def t_edit_balloon():
            result = await call("edit_balloon_properties", file_path=D3, view_name=asm_view,
                                balloon_index=0, text="9")
            if result.get("balloon_count", 0) == 0:
                raise Limited(f"無法在模型視圖列舉氣球註記：{result.get('warnings')}")
            require(result.get("changes"), result)
            return f"changes={result['changes']}"
        await check("edit_balloon_properties", "改第一顆氣球文字", t_edit_balloon)

        # ================= 收尾：close_document 關閉所有暫存文件 =================
        async def t_close_all():
            for target in reversed(ours):
                if os.path.isfile(target):
                    await call("close_document", file_path=target)
            listing = await call("list_open_documents")
            leftovers = [d for d in listing["documents"]
                         if os.path.normcase(d.get("file_path") or "").startswith(os.path.normcase(work))]
            unsaved = [d for d in listing["documents"] if not d.get("file_path")]
            require(not leftovers and not unsaved, listing)
            return f"剩餘開啟 {listing['count']} 份（皆非暫存文件）"
        if "--keep" not in sys.argv:
            await check("close_document", "關閉全部暫存文件", t_close_all)

    try:
        asyncio.run(run())
    finally:
        if "--keep" not in sys.argv:
            def cleanup():
                app = conn.get_app()
                closed = []
                for title, doc_path in list_titles():
                    if doc_path and os.path.normcase(doc_path).startswith(os.path.normcase(work)):
                        app.CloseDoc(title)
                        closed.append(title)
                    elif not doc_path and (title, doc_path) not in pre_existing:
                        app.CloseDoc(title)  # 未儲存的暫存工程圖
                        closed.append(title)
                return closed
            try:
                leftover = asyncio.run(conn.execute(cleanup))
                if leftover:
                    print(f"\n清理關閉：{leftover}")
            except Exception as exc:  # noqa: BLE001
                print(f"\n清理失敗（請手動關閉、勿存檔）：{exc}")
        conn.shutdown()

    order = {"FAIL": 0, "BLOCKED": 1, "NOT_VERIFIED": 2, "LIMITED": 3, "PASS": 4}
    per_tool: dict[str, str] = {}
    for record in v.records:
        current = per_tool.get(record["tool"])
        if current is None or order[record["status"]] < order[current]:
            per_tool[record["tool"]] = record["status"]
    for name in tools:
        per_tool.setdefault(name, "NOT_VERIFIED")

    counts = {status: sum(1 for s in per_tool.values() if s == status) for status in order}
    print(f"\n===== {len(per_tool)} 個工具：" + "、".join(f"{k} {v}" for k, v in counts.items()) + " =====")
    for status in ("FAIL", "BLOCKED", "NOT_VERIFIED", "LIMITED"):
        listed = sorted(n for n, s in per_tool.items() if s == status)
        if listed:
            print(f"{status}: {', '.join(listed)}")

    report = {
        "workdir": work,
        "tool_count": len(per_tool),
        "summary": counts,
        "per_tool": dict(sorted(per_tool.items())),
        "checks": v.records,
    }
    report_path = os.path.join(work, "all_tools_report.json")
    with open(report_path, "w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2)
    print(f"報告: {report_path}")
    return 0 if not (counts["FAIL"] or counts["BLOCKED"] or counts["NOT_VERIFIED"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
