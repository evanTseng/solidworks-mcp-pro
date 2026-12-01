"""Tier 4 真機驗證：只使用 %TEMP% 測試文件與輸出。"""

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


def _templates():
    base = r"C:\ProgramData\SolidWorks\SOLIDWORKS 2024\templates"
    part = glob.glob(os.path.join(base, "*.PRTDOT"))
    assembly = glob.glob(os.path.join(base, "*.ASMDOT"))
    drawing = glob.glob(os.path.join(base, "*.DRWDOT"))
    return (
        part[0] if part else None,
        assembly[0] if assembly else None,
        drawing[0] if drawing else None,
    )


def main() -> int:
    import server
    from sw_connection import SWConnection

    conn = SWConnection()
    conn.start()
    workdir = tempfile.mkdtemp(prefix="sw_tier4_")
    part_tpl, asm_tpl, drawing_tpl = _templates()
    if not all((part_tpl, asm_tpl, drawing_tpl)):
        print("找不到 SolidWorks 2024 範本")
        return 1

    tools = dict(server.mcp._tool_manager._tools)
    created_titles: list[str] = []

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

    async def new_doc(template: str, path: str):
        def create():
            app = conn.get_app()
            doc = app.NewDocument(template, 0, 0, 0)
            if doc is None:
                raise RuntimeError(f"NewDocument 回傳 None: {template}")
            doc.SaveAs(path)
            if not os.path.isfile(path):
                raise RuntimeError(f"SaveAs 未產生 {path}")
            return str(doc.GetTitle)
        title = await conn.execute(create, timeout=120)
        created_titles.append(title)
        return path

    async def save_doc(path: str):
        def save():
            app = conn.get_app()
            doc = app.GetOpenDocumentByName(path) or app.GetOpenDocumentByName(os.path.basename(path))
            if doc is None:
                raise RuntimeError(f"找不到要儲存的暫存文件 {path}")
            if not doc.SaveAs(path):
                raise RuntimeError(f"SaveAs 更新暫存文件失敗：{path}")
            return True
        return await conn.execute(save, timeout=120)

    async def build_part(path: str, size: float):
        await new_doc(part_tpl, path)
        sketch = await call(
            "model_sketch",
            file_path=path,
            plane="上基準面",
            rectangles=[[-size/2, -size/2, size/2, size/2]],
        )
        assert sketch["finished"], sketch
        feature = await call("extrude", file_path=path, depth=8.0)
        assert feature["created"], feature
        await save_doc(path)

    async def run():
        part_a = os.path.join(workdir, "tier4_a.SLDPRT")
        part_b = os.path.join(workdir, "tier4_b.SLDPRT")
        await build_part(part_a, 30.0)
        await build_part(part_b, 20.0)

        export_dir = os.path.join(workdir, "exports")
        os.makedirs(export_dir, exist_ok=True)

        for fmt in ("step", "iges", "stl", "parasolid"):
            async def export_one(format_name=fmt):
                result = await call(
                    "export_to_format",
                    file_path=part_a,
                    format=format_name,
                    output_dir=export_dir,
                )
                assert result["created"] and result["size_bytes"] > 0, result
                return f"{format_name}: {result['size_bytes']} bytes via {result['api']}"
            await check(f"export_to_format {fmt}", export_one)

        asm_path = os.path.join(workdir, "tier4_asm.SLDASM")
        await new_doc(asm_tpl, asm_path)
        a = await call("add_component", assembly_path=asm_path, part_path=part_a, x=0, y=0, z=0)
        b = await call("add_component", assembly_path=asm_path, part_path=part_b, x=40, y=0, z=0)
        assert a["created"] and b["created"]
        await save_doc(asm_path)

        async def references():
            result = await call("check_external_references", file_path=asm_path)
            assert result["read_only"], result
            assert result["reference_count"] >= 2, result
            return f"{result['reference_count']} references, broken={result['broken_count']}"
        await check("check_external_references", references)

        async def pack():
            destination = os.path.join(workdir, "pack")
            result = await call(
                "pack_and_go",
                file_path=asm_path,
                destination=destination,
                include_drawings=False,
                flatten=True,
            )
            assert result["created"] and result["document_count"] >= 3, result
            return f"{result['document_count']} documents"
        await check("pack_and_go", pack)

        async def batch():
            destination = os.path.join(workdir, "batch")
            result = await call(
                "batch_export",
                file_paths=[part_a, part_b],
                output_dir=destination,
                format="step",
            )
            assert result["succeeded"] == 2 and result["failed"] == 0, result
            return "2/2 STEP"
        await check("batch_export", batch)

        drawing_path = os.path.join(workdir, "tier4_drawing.SLDDRW")
        await call("create_drawing", template_path=drawing_tpl, paper_size="A3")
        views = await call(
            "insert_standard_views",
            source_doc=part_a,
            views=["front", "top", "right"],
            scale=1.0,
            paper_size="A3",
        )
        assert views["count"] == 3, views

        def save_drawing():
            doc = conn.get_app().ActiveDoc
            doc.SaveAs(drawing_path)
            return str(doc.GetTitle)
        drawing_title = await conn.execute(save_drawing, timeout=120)
        created_titles.append(drawing_title)

        for fmt in ("dxf", "dwg"):
            async def export_drawing(format_name=fmt):
                result = await call(
                    "export_to_format",
                    file_path=drawing_path,
                    format=format_name,
                    output_dir=export_dir,
                )
                assert result["created"] and result["size_bytes"] > 0, result
                return f"{format_name}: {result['size_bytes']} bytes"
            await check(f"export_to_format {fmt}", export_drawing)

        async def print_file():
            target = os.path.join(workdir, "tier4_print.prn")
            result = await call(
                "print_drawing",
                file_path=drawing_path,
                printer="NPI3C8C0C (HP LaserJet P2055dn)",
                output_path=target,
                pages=[[1, 1]],
                physical_print=False,
            )
            assert result["created"] and result["size_bytes"] > 0, result
            return f"{result['size_bytes']} bytes"
        await check("print_drawing to file", print_file)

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
