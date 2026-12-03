"""真機驗證：MCP 關閉後清掉 SolidWorks／COM session，啟動或中途失效時重建連線。

    python -X utf8 tools/lifecycle_verify.py

**會真的結束 SolidWorks 程序。** 開始前若 SolidWorks 正在執行且有開啟的文件，
腳本會直接中止；沒有文件時會先以 ExitApp 正常關閉它，讓之後的 SolidWorks 都由
MCP 啟動（owned）。不開啟、不儲存任何使用者檔案。

使用獨立的埠（8765）與暫存 session 資料夾，不影響正在使用 8080 的 server。

檢查項目：
  1. HTTP：Ctrl+Break 正常關閉 → SolidWorks 結束、session 記錄刪除
  2. stdio：client 關閉 → SolidWorks 結束
  3. 強制結束 server → SolidWorks 殘留、session 記錄保留
  4. 重新啟動 → 清掉殘留的 SolidWorks，建立新連線
  5. 執行中 SolidWorks 被結束 → 下一次呼叫自動重建
  6. 執行中 SolidWorks 卡住（暫停程序）→ 逾時、回報忙碌、卡死後自動重建
  7. 正常關閉 → SolidWorks 結束
"""

from __future__ import annotations

import asyncio
import ctypes
import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamablehttp_client

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import sw_process  # noqa: E402

PORT = 8765
ENDPOINT = f"http://127.0.0.1:{PORT}/mcp"
STUCK_TIMEOUT = 45
WORK = Path(tempfile.mkdtemp(prefix="sw_lifecycle_"))
SESSION_DIR = WORK / "sessions"
RESULTS: list[tuple[str, bool, str]] = []


def server_env() -> dict:
    env = dict(os.environ)
    env.update({
        "SW_MCP_HOST": "127.0.0.1",
        "SW_MCP_PORT": str(PORT),
        "SW_MCP_SESSION_DIR": str(SESSION_DIR),
        "SW_MCP_SW_EXIT_POLICY": "owned",
        "SW_MCP_SW_EXIT_TIMEOUT": "20",
        "SW_MCP_STUCK_TIMEOUT": str(STUCK_TIMEOUT),
        "PYTHONIOENCODING": "utf-8",
    })
    return env


def check(name: str, ok: bool, detail: str) -> None:
    RESULTS.append((name, ok, detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}  {detail}", flush=True)
    if not ok:
        raise AssertionError(f"{name}: {detail}")


def sessions() -> list[dict]:
    if not SESSION_DIR.is_dir():
        return []
    return [json.loads(p.read_text(encoding="utf-8")) for p in SESSION_DIR.glob("sw_session_*.json")]


def wait_until(predicate, timeout: float, step: float = 0.5) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(step)
    return predicate()


def port_open() -> bool:
    with socket.socket() as sock:
        sock.settimeout(0.5)
        return sock.connect_ex(("127.0.0.1", PORT)) == 0


# ---------------------------------------------------------------- 前置檢查

def precheck() -> None:
    pids = sw_process.list_pids()
    if not pids:
        print("前置檢查：SolidWorks 未執行", flush=True)
        return
    import pythoncom
    import win32com.client

    pythoncom.CoInitialize()
    try:
        app = win32com.client.Dispatch("SldWorks.Application")
        docs = app.GetDocuments
        docs = docs() if callable(docs) else docs
        titles = [str(d.GetTitle) for d in (docs or [])]
        if titles:
            raise SystemExit(
                f"SolidWorks 正在執行且有開啟的文件 {titles}；請先自行存檔並關閉後再執行驗證。"
            )
        print(f"前置檢查：SolidWorks（PID {pids}）沒有開啟文件，先正常關閉", flush=True)
        app.ExitApp()
        app = None
    finally:
        pythoncom.CoUninitialize()
    for pid in pids:
        if not sw_process.wait_exit(pid, 60):
            raise SystemExit(f"SolidWorks（PID {pid}）未在 60 秒內結束，請手動關閉後再試")


# ---------------------------------------------------------------- server

class HttpServer:
    def __init__(self, label: str):
        self.label = label
        self.log = WORK / f"server_{label}.log"
        self.proc: subprocess.Popen | None = None

    def start(self) -> None:
        handle = open(self.log, "wb")
        self.proc = subprocess.Popen(
            [sys.executable, "-X", "utf8", str(ROOT / "src" / "server.py")],
            cwd=ROOT, env=server_env(), stdout=handle, stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,
        )
        if not wait_until(lambda: port_open() or self.proc.poll() is not None, 180):
            raise AssertionError(f"{self.label}: server 未開始監聽")
        if self.proc.poll() is not None:
            raise AssertionError(f"{self.label}: server 已結束\n{self.text()}")

    def graceful_stop(self, timeout: float = 90) -> bool:
        os.kill(self.proc.pid, signal.CTRL_BREAK_EVENT)
        try:
            self.proc.wait(timeout=timeout)
            return True
        except subprocess.TimeoutExpired:
            return False

    def kill(self) -> None:
        self.proc.kill()
        self.proc.wait(timeout=30)

    def text(self) -> str:
        return self.log.read_text(encoding="utf-8", errors="replace") if self.log.exists() else ""


async def http_call(name: str, **kwargs):
    async with streamablehttp_client(ENDPOINT, timeout=120, sse_read_timeout=300) as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()
            result = await session.call_tool(name, kwargs)
            text = "\n".join(getattr(item, "text", "") for item in result.content)
            return (not result.isError), text


def call(name: str, **kwargs):
    return asyncio.run(http_call(name, **kwargs))


def current_sw() -> tuple[int | None, int | None]:
    records = sessions()
    if len(records) != 1:
        return None, None
    return records[0]["sw_pid"], records[0].get("sw_created")


def wait_new_session(old_pid: int | None, timeout: float = 30) -> tuple[int | None, int | None]:
    wait_until(lambda: current_sw()[0] not in (None, old_pid), timeout)
    return current_sw()


def suspend(pid: int) -> None:
    ntdll = ctypes.WinDLL("ntdll")
    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.OpenProcess.restype = ctypes.c_void_p
    handle = kernel32.OpenProcess(0x0800, False, pid)  # PROCESS_SUSPEND_RESUME
    if not handle:
        raise OSError(f"無法開啟 SolidWorks 程序 {pid}")
    try:
        status = ntdll.NtSuspendProcess(ctypes.c_void_p(handle))
        if status != 0:
            raise OSError(f"NtSuspendProcess 失敗：0x{status & 0xFFFFFFFF:08X}")
    finally:
        kernel32.CloseHandle(ctypes.c_void_p(handle))


# ---------------------------------------------------------------- 檢查項目

def step_http_graceful() -> None:
    server = HttpServer("1_http_graceful")
    server.start()
    ok, text = call("list_open_documents")
    pid, created = current_sw()
    record = sessions()[0] if sessions() else {}
    check("1a HTTP 啟動並連線", ok and pid is not None and record.get("owned") is True,
          f"SolidWorks PID {pid}，owned={record.get('owned')}")
    stopped = server.graceful_stop()
    gone = wait_until(lambda: not sw_process.is_alive(pid, created), 30)
    check("1b Ctrl+Break 關閉後 SolidWorks 結束", stopped and gone and not sessions(),
          f"server 結束={stopped}，SolidWorks 結束={gone}，session 記錄={len(sessions())}")


async def stdio_session() -> tuple[bool, int | None, int | None]:
    params = StdioServerParameters(
        command=sys.executable,
        args=["-X", "utf8", str(ROOT / "src" / "server.py")],
        env={**server_env(), "SW_MCP_TRANSPORT": "stdio"},
        cwd=str(ROOT),
    )
    with open(WORK / "server_2_stdio.log", "w", encoding="utf-8") as errlog:
        async with stdio_client(params, errlog=errlog) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                result = await session.call_tool("list_open_documents", {})
                pid, created = current_sw()
                return (not result.isError), pid, created


def step_stdio_graceful() -> None:
    ok, pid, created = asyncio.run(stdio_session())
    check("2a stdio 啟動並連線", ok and pid is not None, f"SolidWorks PID {pid}")
    gone = wait_until(lambda: not sw_process.is_alive(pid, created), 45)
    check("2b stdio client 關閉後 SolidWorks 結束", gone, f"SolidWorks 結束={gone}")
    # client 若在清理完成前強制結束 server，記錄檔可能殘留；下一次啟動會清掉
    for path in SESSION_DIR.glob("sw_session_*.json"):
        path.unlink()


def step_crash_and_restart() -> HttpServer:
    crashed = HttpServer("3_crash")
    crashed.start()
    ok, _ = call("list_open_documents")
    orphan_pid, orphan_created = current_sw()
    crashed.kill()
    alive = sw_process.is_alive(orphan_pid, orphan_created)
    check("3 強制結束 server 後 SolidWorks 殘留", ok and alive and len(sessions()) == 1,
          f"殘留 SolidWorks PID {orphan_pid}，session 記錄={len(sessions())}")

    server = HttpServer("4_restart")
    server.start()
    cleaned = wait_until(lambda: not sw_process.is_alive(orphan_pid, orphan_created), 30)
    ok, text = call("list_open_documents")
    new_pid, _ = current_sw()
    check("4 重新啟動清掉殘留並建立新連線",
          cleaned and ok and new_pid not in (None, orphan_pid),
          f"殘留 PID {orphan_pid} 已結束={cleaned}，新 SolidWorks PID {new_pid}")
    return server


def step_runtime_killed(server: HttpServer) -> None:
    pid, created = current_sw()
    sw_process.terminate(pid, created)
    ok, text = call("list_open_documents")
    new_pid, _ = wait_new_session(pid)
    check("5 SolidWorks 被結束後下一次呼叫自動重建",
          ok and new_pid not in (None, pid), f"舊 PID {pid} → 新 PID {new_pid}；{text[:80]}")


def step_runtime_hung(server: HttpServer) -> None:
    pid, created = current_sw()
    suspend(pid)
    started = time.monotonic()
    ok1, text1 = call("list_open_documents")
    check("6a SolidWorks 卡住時呼叫逾時", not ok1 and "逾時" in text1,
          f"{time.monotonic() - started:.0f}s：{text1[:80]}")
    ok2, text2 = call("list_open_documents")
    check("6b 卡死判定前回報仍在處理，不重建", not ok2 and "仍在處理" in text2, text2[:100])
    remaining = STUCK_TIMEOUT - (time.monotonic() - started) + 3
    if remaining > 0:
        time.sleep(remaining)
    ok3, text3 = call("list_open_documents")
    new_pid, _ = wait_new_session(pid)
    killed = not sw_process.is_alive(pid, created)
    check("6c 超過卡死秒數後自動重建", ok3 and killed and new_pid not in (None, pid),
          f"卡住的 PID {pid} 已結束={killed}，新 PID {new_pid}")


def step_final_stop(server: HttpServer) -> None:
    pid, created = current_sw()
    stopped = server.graceful_stop()
    gone = wait_until(lambda: not sw_process.is_alive(pid, created), 30)
    check("7 正常關閉後 SolidWorks 結束", stopped and gone and not sessions(),
          f"server 結束={stopped}，SolidWorks 結束={gone}")


def main() -> int:
    print(f"工作資料夾: {WORK}", flush=True)
    if port_open():
        print(f"埠 {PORT} 已被占用，請先釋放", flush=True)
        return 1
    precheck()
    server = None
    try:
        step_http_graceful()
        step_stdio_graceful()
        server = step_crash_and_restart()
        step_runtime_killed(server)
        step_runtime_hung(server)
        step_final_stop(server)
        server = None
    except Exception as exc:  # noqa: BLE001
        if not isinstance(exc, AssertionError):
            traceback.print_exc()
            RESULTS.append(("例外", False, str(exc)))
    finally:
        if server is not None and server.proc and server.proc.poll() is None:
            server.graceful_stop(timeout=60) or server.kill()
        leftover = sw_process.list_pids()
        print(f"\n結束時 SLDWORKS.exe：{leftover or '無'}", flush=True)
    passed = sum(1 for _, ok, _ in RESULTS if ok)
    print(f"===== {passed}/{len(RESULTS)} 通過 =====")
    print(f"server log：{WORK}")
    return 0 if RESULTS and passed == len(RESULTS) else 1


if __name__ == "__main__":
    raise SystemExit(main())
