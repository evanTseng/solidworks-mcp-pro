"""Tier 2 真機驗證：在暫存零件與工程圖上驗證交付級標註工具。

只建立並儲存 %TEMP% 下的測試文件；Tier 2 操作完成後不再存檔，
最後關閉本腳本建立的文件。絕不修改使用者文件。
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
    drawing = glob.glob(os.path.join(base, "*.DRWDOT"))
    return (part[0] if part else None, drawing[0] if drawing else None)


def main() -> int:
    import server as server_module
    from sw_connection import SWConnection

    conn = SWConnection()
    conn.start()
    workdir = tempfile.mkdtemp(prefix="sw_tier2_")
    part_tpl, drawing_tpl = _templates()
    if not part_tpl or not drawing_tpl:
        print("找不到零件／工程圖範本")
        return 1

    created_titles: list[str] = []
    tools = dict(server_module.mcp._tool_manager._tools)

    async def call(name: str, **kwargs):
        tool = tools.get(name)
        if tool is None:
            raise RuntimeError(f"未註冊的工具 {name}")
        raw = await tool.run(kwargs, None)
        if isinstance(raw, tuple):
            raw = raw[1] if isinstance(raw[1], (str, dict)) else raw[0]
        return json.loads(raw) if isinstance(raw, str) else raw

    async def check(name: str, factory):
        started = time.perf_counter()
        try:
            detail = await factory()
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

    async def new_part() -> str:
        path = os.path.join(workdir, "tier2_plate.SLDPRT")

        def create():
            app = conn.get_app()
            doc = app.NewDocument(part_tpl, 0, 0, 0)
            if doc is None:
                raise RuntimeError("NewDocument(part) 回傳 None")
            doc.SaveAs(path)
            if not os.path.exists(path):
                raise RuntimeError("暫存零件存檔失敗")
            return str(doc.GetTitle)

        title = await conn.execute(create, timeout=120)
        created_titles.append(title)
        return path

    async def save_active_drawing(path: str) -> str:
        def save():
            doc = conn.get_app().ActiveDoc
            if doc is None or int(doc.GetType) != 3:
                raise RuntimeError("作用中文件不是工程圖")
            doc.SaveAs(path)
            if not os.path.exists(path):
                raise RuntimeError("暫存工程圖存檔失敗")
            return str(doc.GetTitle)

        title = await conn.execute(save, timeout=120)
        created_titles.append(title)
        return path

    async def run() -> None:
        part_path = await new_part()
        drawing_path = os.path.join(workdir, "tier2_plate.SLDDRW")

        # 建立有外框與圓孔的測試零件，讓中心記號／孔標註有真實幾何可選。
        await call(
            "model_sketch",
            file_path=part_path,
            plane="上基準面",
            rectangles=[[-30, -20, 30, 20]],
        )
        boss = await call("extrude", file_path=part_path, depth=10.0)
        assert boss["created"], boss
        await call(
            "model_sketch",
            file_path=part_path,
            plane="上基準面",
            circles=[[-12, 0, 5], [12, 0, 5]],
        )
        hole = await call("cut_extrude", file_path=part_path, through_all=True)
        assert hole["created"], hole

        created = await call("create_drawing", template_path=drawing_tpl, paper_size="A3")
        views = await call(
            "insert_standard_views",
            source_doc=part_path,
            views=["front", "top", "right", "isometric"],
            scale=1.0,
            paper_size="A3",
        )
        assert views["count"] >= 3, views
        await save_active_drawing(drawing_path)

        details = await call("list_views_detail", file_path=drawing_path)
        names = [item["name"] for item in details["views"] if item.get("name")]
        if not names:
            raise AssertionError(details)
        primary = names[0]
        secondary = names[1] if len(names) > 1 else names[0]
        print(f"\n工程圖: {drawing_path}\n視圖: {names}\n")

        async def sheet_revision():
            result = await call(
                "set_sheet_properties",
                file_path=drawing_path,
                revision_table=True,
                revision_position="top_right",
                revision_value="A",
            )
            assert any("修訂表" in item for item in result["changes"]), result
            return result["changes"]

        await check("set_sheet_properties / revision table", sheet_revision)

        async def centers():
            result = await call(
                "add_center_lines_and_marks",
                file_path=drawing_path,
                max_marks=20,
            )
            assert result["total_center_marks_added"] > 0, result
            assert result["total_center_lines_added"] > 0, result
            return (
                f"中心記號 {result['total_center_marks_added']}、"
                f"中心線 {result['total_center_lines_added']}"
            )

        await check("add_center_lines_and_marks", centers)

        async def datum_gtol():
            result = await call(
                "add_datum_and_gtol",
                file_path=drawing_path,
                view_name=primary,
                datum_letters=["A"],
                gtol_text="0.1|A",
            )
            assert result["datum_tags_added"] > 0, result
            assert result["gtol_created"], result
            return "基準 A + 幾何公差"

        await check("add_datum_and_gtol", datum_gtol)

        async def surface_finish():
            result = await call(
                "add_surface_finish",
                file_path=drawing_path,
                view_name=primary,
                roughness="3.2",
            )
            assert result["surface_finish_created"], result
            return "Ra 3.2"

        await check("add_surface_finish", surface_finish)

        async def weld():
            result = await call(
                "add_weld_symbol",
                file_path=drawing_path,
                view_name=primary,
                weld_type="fillet",
                size="3",
                length="20",
            )
            assert result["weld_created"], result
            return "fillet 3 / 20"

        await check("add_weld_symbol", weld)

        async def note():
            result = await call(
                "add_note",
                file_path=drawing_path,
                view_name=primary,
                text="TIER2 VERIFY",
                x=0.10,
                y=0.10,
                z=0.0,
                attach_to_edge=False,
            )
            assert result["created"], result
            assert result.get("positioned"), result
            return f"created={result['created']} positioned={result.get('positioned')}"

        await check("add_note", note)

        async def revision_symbol():
            result = await call(
                "add_revision_symbol",
                file_path=drawing_path,
                view_name=primary,
                count=1,
                x=0.15,
                y=0.10,
            )
            assert result["created"] == 1, result
            return "1 個修訂符號"

        await check("add_revision_symbol", revision_symbol)

        async def multi_jog():
            result = await call(
                "add_multi_jog_leader",
                file_path=drawing_path,
                view_name=primary,
                points=[[0.08, 0.08, 0.0], [0.10, 0.10, 0.0], [0.13, 0.10, 0.0]],
            )
            assert result["created"], result
            return "3 點多段引線"

        await check("add_multi_jog_leader", multi_jog)

        async def crop():
            result = await call(
                "crop_view",
                file_path=drawing_path,
                view_name=secondary,
                crop_type=0,
                use_outline=True,
            )
            assert result["cropped"], result
            return f"輪廓 {result['profile_segments']} 段"

        await check("crop_view", crop)

        # 局部剖視用另一個未裁切視圖，避免兩種狀態互相干擾。
        breakout_view = names[2] if len(names) > 2 else primary

        async def breakout():
            result = await call(
                "create_break_out_section",
                file_path=drawing_path,
                view_name=breakout_view,
                depth=0.005,
            )
            assert result["created"], result
            return f"sections={result['sections_after']}"

        await check("create_break_out_section", breakout)

    try:
        asyncio.run(run())
    finally:
        for title in reversed(created_titles):
            try:
                asyncio.run(conn.execute(lambda value=title: conn.get_app().CloseDoc(value)))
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
