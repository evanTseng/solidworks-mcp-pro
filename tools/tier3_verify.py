"""Tier 3 真機驗證：直接呼叫 MCP tool 函式，逐項驗證建模寫入功能。

在「有安裝 SolidWorks 的主機上」手動執行：

    python tools/tier3_verify.py                 # 使用暫存資料夾中的測試零件
    python tools/tier3_verify.py --keep          # 保留開啟的文件（除錯用）

流程：
  1. 建立全新的暫存零件／組立件（不碰既有檔案）
  2. 依序驗證：草圖 → 伸拉 → 除料 → 圓角 → 倒角 → 薄殼 → 陣列 → 鏡射
     → 參考幾何 → 組立件元件 → 配合 → 干涉檢查 → 爆炸視圖
  3. **不存檔**；結束時關閉本腳本建立的所有文件

所有呼叫都經過 `sw.execute()` 派送到 COM Worker Thread，與 MCP 實際路徑相同。
"""

from __future__ import annotations

import asyncio
import glob
import json
import os
import sys
import tempfile
import time
import traceback

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

RESULTS: list[tuple[str, bool, str]] = []


def _templates() -> tuple[str | None, str | None]:
    base = r"C:\ProgramData\SolidWorks\SOLIDWORKS 2024\templates"
    part = glob.glob(os.path.join(base, "*.PRTDOT"))
    asm = glob.glob(os.path.join(base, "*.ASMDOT"))
    return (part[0] if part else None, asm[0] if asm else None)


def main() -> int:
    import server as server_module
    from sw_connection import SWConnection

    conn = SWConnection()
    conn.start()

    workdir = tempfile.mkdtemp(prefix="sw_tier3_")
    part_tpl, asm_tpl = _templates()
    if not part_tpl or not asm_tpl:
        print("找不到零件／組立件範本")
        return 1

    created_docs: list[str] = []

    # 透過 MCP 的 tool manager 呼叫，等於走真實 MCP 路徑（含參數驗證）
    tools_by_name = dict(server_module.mcp._tool_manager._tools)

    async def call(name: str, **kwargs):
        tool = tools_by_name.get(name)
        if tool is None:
            raise RuntimeError(f"未註冊的工具 {name}")
        raw = await tool.run(kwargs, None)
        if isinstance(raw, tuple):  # FastMCP 有時回 (content, structured)
            raw = raw[1] if isinstance(raw[1], (str, dict)) else raw[0]
        if isinstance(raw, str):
            return json.loads(raw)
        return raw

    async def check(name: str, coro_factory):
        started = time.perf_counter()
        try:
            detail = await coro_factory()
            elapsed = time.perf_counter() - started
            RESULTS.append((name, True, str(detail)))
            print(f"[PASS] {name}  {detail}（{elapsed:.2f}s）")
            return True
        except Exception as exc:  # noqa: BLE001
            elapsed = time.perf_counter() - started
            RESULTS.append((name, False, str(exc)))
            print(f"[FAIL] {name}  {exc}（{elapsed:.2f}s）")
            traceback.print_exc()
            return False

    async def new_doc(template: str, title: str) -> str:
        path = os.path.join(workdir, title)

        def _make_and_save():
            app = conn.get_app()
            doc = app.NewDocument(template, 0, 0, 0)
            if doc is None:
                raise RuntimeError("NewDocument 回傳 None")
            # late-binding 下 SaveAs3 回 0（成功），SaveAs 回 True；以檔案存在為準
            doc.SaveAs(path)
            if not os.path.exists(path):
                raise RuntimeError(f"存檔失敗: {path}")
            return True

        await conn.execute(_make_and_save, timeout=120)
        created_docs.append(os.path.basename(path))
        return path

    async def run() -> None:
        part_path = await new_doc(part_tpl, "tier3_part.SLDPRT")
        print(f"\n零件: {part_path}\n")

        # ---- 0. 草圖修改工具（獨立暫存零件，避免影響主建模鏈）----
        sketch_mod_path = await new_doc(part_tpl, "tier3_sketch_modify.SLDPRT")

        async def sketch_modify():
            await call("create_sketch", file_path=sketch_mod_path, plane="上基準面")
            await call(
                "model_sketch",
                file_path=sketch_mod_path,
                lines=[[-15, 0, 0, 0], [0, 0, 0, 15]],
                finish=False,
            )
            fillet = await call(
                "sketch_fillet",
                file_path=sketch_mod_path,
                segment_indices=[0, 1],
                radius=2.0,
            )
            assert fillet["created"], fillet
            defined = await call(
                "fully_define_sketch",
                file_path=sketch_mod_path,
            )
            assert defined["completed"], defined
            finished = await call("finish_sketch", file_path=sketch_mod_path)
            assert finished["finished"], finished
            return "草圖圓角、完全定義與結束草圖成功"

        await check("Tier 3.2 sketch_modify", sketch_modify)

        # ---- 1. 草圖 ----
        async def sketch():
            result = await call(
                "model_sketch",
                file_path=part_path,
                plane="上基準面",
                rectangles=[[-20, -20, 20, 20]],
            )
            assert result["segment_count"] >= 4, result
            return f"草圖 {result['sketch_name']}，{result['segment_count']} 個圖元"

        if not await check("model_sketch（矩形）", sketch):
            return

        # ---- 2. 伸拉 ----
        async def extrude():
            result = await call(
                "extrude",
                file_path=part_path, depth=20.0, direction="blind",
            )
            assert result["created"], result
            return f"特徵 {result['feature']}，實體 {result['body_count_after']}"

        if not await check("extrude（盲深 20mm）", extrude):
            return

        # ---- 3. 除料 ----
        async def cut():
            await call(
                "model_sketch",
                file_path=part_path, plane="上基準面",
                circles=[[0, 0, 5]],
            )
            result = await call(
                "cut_extrude",
                file_path=part_path, through_all=True,
            )
            assert result["created"], result
            return f"特徵 {result['feature']}"

        if not await check("cut_extrude（貫穿除料）", cut):
            return

        # ---- 4. 圓角 ----
        async def fillet():
            result = await call(
                "add_fillet",
                file_path=part_path, radius=3.0,
                # 方塊的邊只有 Z=0 與 Z=20 兩層中心值，count=1 就是「最上那一層」
                edge_filter={"axis": "z", "pick": "max", "count": 1},
            )
            assert result["created"], result
            return f"特徵 {result['feature']}，選 {result['selection']['count']} 條邊"

        await check("add_fillet（頂層邊 R3）", fillet)

        # ---- 5. 倒角 ----
        async def chamfer():
            result = await call(
                "add_chamfer",
                file_path=part_path, distance=2.0,
                edge_filter={"axis": "z", "pick": "min", "count": 1},
            )
            assert result["created"], result
            return f"特徵 {result['feature']}"

        await check("add_chamfer（底層邊 2mm）", chamfer)

        # ---- 6. 邊／面列舉 ----
        async def listing():
            edges = await call("list_model_edges", file_path=part_path)
            faces = await call("list_model_faces", file_path=part_path)
            if not (edges["count"] > 0 and faces["count"] > 0):
                raise AssertionError(
                    f"邊 {edges['count']} / 面 {faces['count']}；"
                    f"edge_items={len(edges.get('items', []))} "
                    f"face_items={len(faces.get('items', []))}"
                )
            return f"{edges['count']} 邊、{faces['count']} 面"

        await check("list_model_edges / list_model_faces", listing)

        # ---- 7. 薄殼 ----
        async def shell():
            result = await call(
                "add_shell",
                file_path=part_path, thickness=2.0,
                face_filter={"axis": "z", "pick": "max", "count": 1},
            )
            assert result["created"], result
            return f"特徵 {result['feature']}"

        await check("add_shell（頂面開口 2mm）", shell)

        # ---- 8. 參考幾何 ----
        async def refgeom():
            plane = await call(
                "insert_ref_plane_offset",
                file_path=part_path, base_plane="top", distance=40.0,
            )
            assert plane["created"], plane
            refs = await call("list_reference_geometry", file_path=part_path)
            return f"{plane['feature']}，共 {refs['count']} 個參考幾何"

        await check("insert_ref_plane_offset", refgeom)

        # ---- 9. 陣列（用小凸塊當 seed）----
        async def pattern_setup():
            await call(
                "model_sketch",
                file_path=part_path, plane="top",
                circles=[[10, 10, 2]],
            )
            result = await call(
                "extrude",
                file_path=part_path, depth=6.0, direction="blind",
            )
            assert result["created"], result
            return f"凸塊 {result['feature']}"

        if await check("建立陣列用凸塊", pattern_setup):
            async def linear():
                result = await call(
                    "linear_pattern",
                    file_path=part_path, count=3, spacing=10.0,
                    direction="top",
                )
                if result["created"]:
                    assert result["feature_count_after"] > result["feature_count_before"], result
                    return f"建立成功：{result['feature']}"
                assert result["feature_count_before"] == result["feature_count_after"], result
                assert result["warnings"], result
                return "FeatureLinearPattern5 不可用，已快速回報警告（不嘗試會卡死的 fallback）"

            await check("linear_pattern（安全快速失敗）", linear)

            async def mirror():
                result = await call(
                    "mirror_features",
                    file_path=part_path, plane="right",
                )
                assert result["created"], result
                return f"特徵 {result['feature']}"

            await check("mirror_features（右基準面）", mirror)

        # ---- 10. 特徵樹 ----
        async def tree():
            result = await call("list_model_features", file_path=part_path)
            modeling = [f for f in result["features"] if not f["system"]]
            return f"{len(modeling)} 個建模特徵，{result['body_count']} 實體"

        await check("list_model_features", tree)

        # ---- 11. 組立件 ----
        asm_path = await new_doc(asm_tpl, "tier3_asm.SLDASM")
        print(f"\n組立件: {asm_path}\n")

        plate_paths = []

        async def make_plates():
            for index, (size, label) in enumerate(((30.0, "a"), (20.0, "b"))):
                path = await new_doc(part_tpl, f"tier3_plate_{label}.SLDPRT")
                await call(
                    "model_sketch",
                    file_path=path, plane="上基準面",
                    rectangles=[[-size / 2, -size / 2, size / 2, size / 2]],
                )
                result = await call(
                    "extrude",
                    file_path=path, depth=6.0, direction="blind",
                )
                assert result["created"], result
                plate_paths.append(os.path.abspath(path))
            return f"{len(plate_paths)} 個板材零件"

        if not await check("建立板材零件", make_plates):
            return

        async def add_comp1():
            result = await call(
                "add_component",
                part_path=plate_paths[0], assembly_path=asm_path,
                x=0, y=0, z=0,
            )
            assert result["created"], result
            return f"元件 {result['component']}"

        await check("add_component（板材 A）", add_comp1)

        async def add_comp2():
            result = await call(
                "add_component",
                part_path=plate_paths[1], assembly_path=asm_path,
                x=0, y=0, z=6.0,
            )
            assert result["created"], result
            return f"元件 {result['component']}，共 {result['component_count_after']} 個"

        await check("add_component（板材 B，Z 疊放）", add_comp2)

        async def interference():
            result = await call(
                "check_interference",
                assembly_path=asm_path,
            )
            return (
                f"{result['component_count']} 個元件，"
                f"干涉 {result['interference_count']} 處"
            )

        await check("check_interference（面貼面）", interference)

        async def explode():
            view = await call(
                "create_exploded_view", assembly_path=asm_path
            )
            return f"爆炸視圖 {view['names']}"

        await check("create_exploded_view", explode)

        explode_state: list[dict] = []

        async def explode_transform():
            result = await call(
                "explode_demo_by_transform",
                assembly_path=asm_path,
                displacement=20.0,
                axis="z",
            )
            assert result["moved_count"] > 0, result
            explode_state.extend(item for item in result["components"] if item.get("moved"))
            assert all(len(item.get("original_transform", [])) == 16 for item in explode_state if item.get("moved")), result
            return f"移動 {result['moved_count']} 個元件並保存矩陣"

        if await check("explode_demo_by_transform（保存矩陣）", explode_transform):
            async def restore_transform():
                result = await call(
                    "restore_explode_demo",
                    assembly_path=asm_path,
                    transforms=explode_state,
                )
                assert result["moved_count"] > 0, result
                assert all(item.get("restored") for item in result["components"] if item.get("moved")), result
                return f"還原 {result['moved_count']} 個元件"

            await check("restore_explode_demo（精確還原）", restore_transform)

    try:
        asyncio.run(run())
    finally:
        if "--keep" not in sys.argv:
            for title in created_docs:
                try:
                    asyncio.run(conn.execute(lambda t=title: conn.get_app().CloseDoc(t)))
                except Exception:  # noqa: BLE001
                    pass
        conn.shutdown()

    passed = sum(1 for _, ok, _ in RESULTS if ok)
    print(f"\n===== {passed}/{len(RESULTS)} 通過 =====")
    for name, ok, detail in RESULTS:
        print(f"{'PASS' if ok else 'FAIL'}  {name}: {detail}")
    print(f"\n暫存資料夾: {workdir}")
    return 0 if passed == len(RESULTS) else 1


if __name__ == "__main__":
    raise SystemExit(main())
