"""Tier 1 真機驗證：六個唯讀 query，僅使用 %TEMP% 測試文件。"""

from __future__ import annotations

import asyncio
import glob
import itertools
import json
import math
import os
import sys
import tempfile
import time
import traceback

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

RESULTS: list[tuple[str, bool, str]] = []


def _templates():
    base = r"C:\ProgramData\SolidWorks\SOLIDWORKS 2024\templates"
    parts = glob.glob(os.path.join(base, "*.PRTDOT"))
    drawings = glob.glob(os.path.join(base, "*.DRWDOT"))
    return (parts[0] if parts else None, drawings[0] if drawings else None)


def main() -> int:
    import server
    from sw_connection import SWConnection

    conn = SWConnection()
    conn.start()
    part_tpl, drawing_tpl = _templates()
    if not part_tpl or not drawing_tpl:
        print("找不到 SolidWorks 2024 零件／工程圖範本")
        return 1

    workdir = tempfile.mkdtemp(prefix="sw_tier1_")
    part_path = os.path.join(workdir, "tier1_box.SLDPRT")
    drawing_path = os.path.join(workdir, "tier1_box.SLDDRW")
    created_titles: list[str] = []
    tools = dict(server.mcp._tool_manager._tools)

    async def call(name: str, **kwargs):
        raw = await tools[name].run(kwargs, None)
        if isinstance(raw, tuple):
            raw = raw[1] if isinstance(raw[1], (str, dict)) else raw[0]
        return json.loads(raw) if isinstance(raw, str) else raw

    async def check(name: str, factory):
        started = time.perf_counter()
        try:
            detail = await factory()
            RESULTS.append((name, True, str(detail)))
            print(f"[PASS] {name}  {detail}（{time.perf_counter()-started:.2f}s）")
            return True
        except Exception as exc:  # noqa: BLE001
            RESULTS.append((name, False, str(exc)))
            print(f"[FAIL] {name}  {exc}（{time.perf_counter()-started:.2f}s）")
            traceback.print_exc()
            return False

    async def prepare():
        def new_part():
            doc = conn.get_app().NewDocument(part_tpl, 0, 0, 0)
            if doc is None:
                raise RuntimeError("NewDocument(part) 回傳 None")
            doc.SaveAs(part_path)
            return str(doc.GetTitle)
        created_titles.append(await conn.execute(new_part, timeout=120))

        sketch = await call(
            "model_sketch",
            file_path=part_path,
            plane="上基準面",
            rectangles=[[-20, -15, 20, 15]],
        )
        assert sketch["finished"], sketch
        feature = await call("extrude", file_path=part_path, depth=10.0)
        assert feature["created"], feature

        def add_property_and_save():
            app = conn.get_app()
            doc = app.GetOpenDocumentByName(part_path) or app.GetOpenDocumentByName(os.path.basename(part_path))
            names = doc.GetConfigurationNames
            if callable(names):
                names = names()
            config_name = str(list(names)[0])
            cpm = doc.Extension.CustomPropertyManager(config_name)
            if cpm is None:
                raise RuntimeError(f"取不到組態 {config_name!r} 的 CustomPropertyManager")
            cpm.Add3("Tier1Verify", 30, "OK", 1)
            if not doc.SaveAs(part_path):
                raise RuntimeError("暫存零件儲存失敗")
            return True
        await conn.execute(add_property_and_save, timeout=120)

    async def run():
        await prepare()

        async def custom_properties():
            result = await call("get_custom_properties", file_path=part_path)
            props = [prop for config in result["configs"] for prop in config["properties"]]
            assert any(item["name"] == "Tier1Verify" and item["resolved"] == "OK" for item in props), result
            return f"{len(props)} properties"
        await check("get_custom_properties", custom_properties)

        async def mass():
            result = await call("get_mass_properties", file_path=part_path)
            assert result["mass"] > 0 and result["volume"] > 0, result
            assert math.isclose(result["volume"], 0.04 * 0.03 * 0.01, rel_tol=0.02), result
            return f"mass={result['mass']} kg volume={result['volume']} m^3"
        await check("get_mass_properties", mass)

        async def bounding_box():
            result = await call("get_bounding_box", file_path=part_path)
            dimensions = sorted(result["total_box"]["size"])
            expected = [0.01, 0.03, 0.04]
            assert all(math.isclose(a, b, rel_tol=0.02, abs_tol=1e-5) for a, b in zip(dimensions, expected)), result
            return f"size={dimensions} m"
        await check("get_bounding_box", bounding_box)

        async def document_info():
            result = await call("get_document_info", file_path=part_path)
            assert result["type"] == "part" and result["is_saved"], result
            assert result["configurations"], result
            assert result["active_configuration"] in result["configurations"], result
            return f"active={result['active_configuration']} rebuild={result['needs_rebuild']}"
        await check("get_document_info", document_info)

        async def measurement():
            listing = await call("list_model_faces", file_path=part_path)
            planar = [item for item in listing["items"] if item.get("planar")]
            candidates = []
            for left, right in itertools.combinations(planar, 2):
                if all(math.isclose(a, b, rel_tol=0.01, abs_tol=1e-7) for a, b in zip(sorted(left["size"]), sorted(right["size"]))):
                    distance = math.dist(left["center"], right["center"])
                    candidates.append((distance, left["index"], right["index"]))
            if not candidates:
                raise AssertionError(f"找不到相對平面：{listing}")
            expected_distance, first, second = max(candidates)
            result = await call(
                "measure",
                file_path=part_path,
                entities=[f"face:{first}", f"face:{second}"],
            )
            assert result["calculated"] and result["distance"] is not None, result
            assert math.isclose(result["distance"], expected_distance, rel_tol=0.02, abs_tol=1e-5), result
            return f"face:{first} ↔ face:{second} = {result['distance']} m"
        await check("measure indexed faces", measurement)

        await call("create_drawing", template_path=drawing_tpl, paper_size="A3")
        inserted = await call(
            "insert_standard_views",
            source_doc=part_path,
            views=["front", "top"],
            scale=1.0,
            paper_size="A3",
        )
        assert inserted["count"] == 2, inserted

        def save_drawing():
            doc = conn.get_app().ActiveDoc
            doc.SaveAs(drawing_path)
            return str(doc.GetTitle)
        created_titles.append(await conn.execute(save_drawing, timeout=120))

        async def sheets_views():
            result = await call("list_sheets_and_views", file_path=drawing_path)
            assert result["sheet_count"] >= 1, result
            assert sum(sheet["view_count"] for sheet in result["sheets"]) >= 2, result
            return f"{result['sheet_count']} sheet(s), {sum(s['view_count'] for s in result['sheets'])} views"
        await check("list_sheets_and_views", sheets_views)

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
    print(f"暫存資料夾: {workdir}")
    return 0 if passed == len(RESULTS) else 1


if __name__ == "__main__":
    raise SystemExit(main())
