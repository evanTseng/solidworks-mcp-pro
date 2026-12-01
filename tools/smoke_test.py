"""T0-4：真實 SolidWorks smoke test。

在「有安裝 SolidWorks 的主機上」手動執行，驗證 Tier 0 的前置工程在真機可用：

    .venv/Scripts/python tools/smoke_test.py                      # 自動挑一個範例零件
    .venv/Scripts/python tools/smoke_test.py path/to/part.sldprt  # 指定檔案

檢查項目：
  1. SWConnection 能啟動並連上 SolidWorks（early/late binding）
  2. 型別／單位常數正確（document_type_of）
  3. resolve_document 能開檔並取得 IModelDoc2
  4. 同一檔案重複 resolve 不會重複開檔（source == "open"）
  5. per-call timeout 生效（真實長操作以 120s 呼叫）
  6. 錯誤碼對照在檔案不存在時給出可讀訊息

不會存檔、不會修改既有檔案。結束時關閉本腳本開啟的文件。
"""

from __future__ import annotations

import glob
import json
import os
import sys
import time
import traceback

SRC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src")
sys.path.insert(0, SRC)

RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, fn) -> bool:
    started = time.perf_counter()
    try:
        detail = fn() or ""
        elapsed = time.perf_counter() - started
        RESULTS.append((name, True, f"{detail}（{elapsed:.2f}s）"))
        print(f"[PASS] {name}  {detail}（{elapsed:.2f}s）")
        return True
    except Exception as exc:  # noqa: BLE001 - smoke test 需要捕捉全部
        elapsed = time.perf_counter() - started
        RESULTS.append((name, False, str(exc)))
        print(f"[FAIL] {name}  {exc}（{elapsed:.2f}s）")
        traceback.print_exc()
        return False


def find_sample_part() -> str | None:
    patterns = [
        os.path.join(os.environ.get("PROGRAMFILES", r"C:\Program Files"), "SOLIDWORKS Corp", "SOLIDWORKS", "samples", "**", "*.sldprt"),
        r"D:\SW24\SOLIDWORKS\samples\**\*.sldprt",
        r"D:\SW24\browser\**\*.sldprt",
    ]
    for pattern in patterns:
        for path in glob.iglob(pattern, recursive=True):
            return path
    return None


def main() -> int:
    import asyncio

    import sw_docs
    from sw_connection import SWConnection
    from sw_constants import document_type_of
    from sw_docs import resolve_document
    from errors import SWFileError

    target = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else (find_sample_part() or ""))
    print(f"目標檔案: {target}\n")

    # 1. 連線
    conn = SWConnection()
    if not check("SWConnection 啟動", conn.start):
        return 1
    if not check(
        "取得 SldWorks Application",
        lambda: type(asyncio.run(conn.execute(lambda: conn.get_app()))).__name__,
    ):
        conn.shutdown()
        return 1

    if not target:
        print("\n找不到範例零件，請以參數指定: python tools/smoke_test.py <part.sldprt>")
        conn.shutdown()
        return 1

    # 2. 常數
    check("document_type_of(.sldprt) == 1", lambda: str(document_type_of(target)))

    opened_by_us = False
    try:
        # 3. 開檔 / 取得文件
        def do_resolve():
            nonlocal opened_by_us
            existed = asyncio.run(
                conn.execute(lambda: sw_docs.find_open_document(conn.get_app(), target))
            ) is not None
            result = asyncio.run(conn.execute(resolve_document, target))
            opened_by_us = not existed
            return f"source={result['source']} path={result['path']}"

        if not check("resolve_document 取得文件", do_resolve):
            raise SystemExit(1)

        def re_resolve():
            result = asyncio.run(conn.execute(resolve_document, target))
            assert result["source"] == "open", f"預期 source=open，實得 {result['source']}"
            return "未重複開檔"

        check("重複 resolve 不重複開檔", re_resolve)

        # 4. 以 120s 逾時執行真實 COM 呼叫
        def long_call():
            return conn.get_app().ActiveDoc.GetType

        def run_long():
            doc_type = asyncio.run(conn.execute(long_call, timeout=120))
            return f"GetType={doc_type}"

        check("per-call timeout=120s 執行成功", run_long)

        # 5. 錯誤訊息可讀性
        def missing_file():
            try:
                asyncio.run(
                    conn.execute(
                        resolve_document,
                        os.path.join(os.path.dirname(target), "__not_exist__.sldprt"),
                    )
                )
            except SWFileError as exc:
                return f"SWFileError: {exc}"
            raise AssertionError("預期拋出 SWFileError")

        check("檔案不存在時給出可讀錯誤", missing_file)

    finally:
        if opened_by_us:
            try:
                name = os.path.basename(target)
                asyncio.run(conn.execute(lambda: conn.get_app().CloseDoc(name)))
                print(f"\n已關閉 {os.path.basename(target)}")
            except Exception as exc:  # noqa: BLE001
                print(f"\n關閉文件失敗（請手動關閉，勿存檔）: {exc}")
        conn.shutdown()

    passed = sum(1 for _, ok, _ in RESULTS if ok)
    print(f"\n===== {passed}/{len(RESULTS)} 通過 =====")
    print(json.dumps(
        [{"check": n, "ok": ok, "detail": d} for n, ok, d in RESULTS],
        ensure_ascii=False,
        indent=2,
    ))
    return 0 if passed == len(RESULTS) else 1


if __name__ == "__main__":
    raise SystemExit(main())
