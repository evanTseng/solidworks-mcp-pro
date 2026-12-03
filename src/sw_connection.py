"""SolidWorks COM 連線管理 — 專用 COM Worker Thread。

所有 SolidWorks COM 操作都必須在同一個 STA 執行緒中執行。
此模組提供 SWConnection，透過 queue 將 COM 操作派發到專用執行緒。

## 連線生命週期

- **擁有權**：連線前後各列一次 `SLDWORKS.exe`，多出來的就是 MCP 自己啟動的
  實例（owned）；接上原本就在執行的實例則不是 owned。
- **關閉**：`shutdown()` 依 `config.SW_EXIT_POLICY` 決定是否關閉 SolidWorks：
  先 `CloseAllDocuments(True)` + `ExitApp()`（不存檔），逾時才強制結束程序。
- **重建**：工具呼叫遇到斷線類 HRESULT、SolidWorks 程序已結束、或逾時後健康
  檢查失敗時，**下一次**呼叫前自動 `reset()`。失敗的那次操作不會自動重做。
- **殘留清理**：每個 server 在 `config.SESSION_DIR` 寫一份 session 記錄；
  `cleanup_stale_sessions()` 在啟動時結束「已不存在的 server」留下的 SolidWorks。

每次重建都會遞增 generation；卡在 COM 呼叫裡被放棄的舊 worker 若之後返回，
看到 generation 不同就只釋放自己的物件並結束，不會再處理佇列。
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import threading
import time
from concurrent.futures import Future
from pathlib import Path
from typing import Any, Callable

import pythoncom
import win32com.client

import config
import sw_process
from errors import SWConnectionError, SWNotRunningError, SWTimeoutError

logger = logging.getLogger(__name__)

COM_TIMEOUT = 30
# SolidWorks 首次啟動／冷連線可能超過 10 秒，啟動等待需比後續呼叫寬鬆。
START_TIMEOUT = 120
# 逾時後的健康檢查：讀一個無副作用的屬性
HEALTH_TIMEOUT = 10
# 停止 worker 執行緒的等待秒數
JOIN_TIMEOUT = 5

# COM 物件已失效的 HRESULT（signed 32-bit）
DISCONNECT_HRESULTS = {
    -2147417848,  # RPC_E_DISCONNECTED
    -2147023174,  # RPC_S_SERVER_UNAVAILABLE
    -2147023170,  # RPC_S_CALL_FAILED
    -2147220995,  # CO_E_OBJNOTCONNECTED
    -2147417851,  # RPC_E_SERVERFAULT
}

_SHUTDOWN = object()


def is_disconnect_error(exc: BaseException | None) -> bool:
    """例外（或其 cause／context）是否表示 COM 伺服器已斷線。

    很多 tool 會把 com_error 轉成 SWError(str(exc))，因此除了 args[0]，
    也比對訊息裡的 HRESULT 數字。
    """
    seen = 0
    while exc is not None and seen < 5:
        args = getattr(exc, "args", ()) or ()
        if args and isinstance(args[0], int) and args[0] in DISCONNECT_HRESULTS:
            return True
        text = str(exc)
        if any(str(code) in text for code in DISCONNECT_HRESULTS):
            return True
        exc = exc.__cause__ or exc.__context__
        seen += 1
    return False


def _member(obj: Any, name: str) -> Any:
    value = getattr(obj, name)
    return value() if callable(value) else value


class SWConnection:
    """SolidWorks COM 連線管理（Singleton）。"""

    _instance: SWConnection | None = None
    _lock = threading.Lock()

    def __new__(cls) -> SWConnection:
        with cls._lock:
            if cls._instance is None:
                cls._instance = super().__new__(cls)
                cls._instance._initialized = False
            return cls._instance

    def __init__(self) -> None:
        if self._initialized:
            return
        self._initialized = True
        self._thread: threading.Thread | None = None
        self._queue: list = []
        self._queue_event = threading.Event()
        self._queue_lock = threading.Lock()
        self._sw_app: Any = None
        self._ready = threading.Event()
        self._running = False
        # COM 物件只屬於建立它的 STA 執行緒；其他執行緒呼叫會得到
        # RPC_E_WRONG_THREAD，且 late-binding 會把它變成看似「沒有這個方法」的
        # AttributeError。記錄執行緒 id 以便及早給出可診斷的錯誤。
        self._worker_thread_id: int | None = None
        self._generation = 0
        self._started = False
        self._init_error: str | None = None
        self._reset_reason: str | None = None
        self._suspect = False
        self._busy: tuple[str, float] | None = None
        self._exit_on_shutdown = False
        self._lifecycle_lock = threading.RLock()
        self._sw_pid: int | None = None
        self._sw_created: int | None = None
        self._owned = False
        self._abandoned: list[Any] = []

    @classmethod
    def get_instance(cls) -> SWConnection:
        if cls._instance is None:
            raise SWConnectionError("SWConnection 尚未建立")
        return cls._instance

    # ------------------------------------------------------------------
    # 啟動
    # ------------------------------------------------------------------

    def start(self) -> None:
        """啟動 COM worker 並連線；連線失敗時立即拋出原因（不再只靠逾時）。"""
        with self._lifecycle_lock:
            if self._running:
                return
            self._started = True
            self._start_worker()

    def _start_worker(self) -> None:
        self._generation += 1
        generation = self._generation
        self._ready = threading.Event()
        self._init_error = None
        self._reset_reason = None
        self._suspect = False
        self._busy = None
        self._running = True
        self._thread = threading.Thread(
            target=self._worker_loop,
            args=(generation,),
            name=f"sw-com-worker-{generation}",
            daemon=True,
        )
        self._thread.start()
        self._ready.wait(timeout=START_TIMEOUT)
        if not self._ready.is_set():
            # worker 卡在 Dispatch（通常是接上已無回應的 SolidWorks）；放棄它
            self._running = False
            self._generation += 1
            raise SWNotRunningError(self._hung_start_message())
        if self._init_error:
            self._running = False
            raise SWNotRunningError(self._init_error)
        self._write_session()

    def _hung_start_message(self) -> str:
        pids = sw_process.list_pids()
        return (
            f"連線 SolidWorks 逾時（{START_TIMEOUT}s），SolidWorks 可能無回應"
            f"（執行中的 SLDWORKS.exe PID：{pids or '無'}）。"
            f"SW_MCP_SW_EXIT_POLICY={config.SW_EXIT_POLICY} 不會結束非 MCP 啟動的實例；"
            f"請手動關閉 SolidWorks 後再試。"
        )

    def _worker_loop(self, generation: int) -> None:
        pythoncom.CoInitialize()
        app = None
        try:
            if generation != self._generation:
                return
            self._worker_thread_id = threading.get_ident()
            app, pid, owned = self._connect()
            if generation != self._generation:
                return  # 啟動已被放棄：只釋放自己的物件
            self._sw_app = app
            self._sw_pid = pid
            self._sw_created = sw_process.creation_time(pid) if pid else None
            self._owned = owned
            self._ready.set()
            logger.info(
                "COM Worker Thread 已啟動（SolidWorks PID=%s，%s）",
                pid, "MCP 啟動" if owned else "既有實例",
            )
            while self._running and generation == self._generation:
                self._queue_event.wait(timeout=1.0)
                self._queue_event.clear()
                self._process_queue(generation)
        except Exception as e:
            if generation == self._generation:
                self._init_error = self._init_error or f"COM Worker Thread 異常: {e}"
                logger.error("%s", self._init_error)
                self._ready.set()
        finally:
            if generation == self._generation:
                if self._exit_on_shutdown and self._sw_app is not None:
                    self._close_solidworks(self._sw_app)
                self._sw_app = None
                self._running = False
                self._fail_pending("COM Worker Thread 已結束")
            elif app is not None and self._sw_app is app:
                self._sw_app = None  # 只釋放自己建立的 COM 物件，不碰新 worker 的
            app = None
            try:
                pythoncom.CoUninitialize()
            except Exception:  # noqa: BLE001
                pass
            logger.info("COM Worker Thread 已結束（generation %s）", generation)

    def _connect(self) -> tuple[Any, int | None, bool]:
        before = set(sw_process.list_pids())
        try:
            # 優先嘗試 early-binding（EnsureDispatch），可提供更好的介面解析。
            # 若 type library 不可用則 fallback 到 late-binding（Dispatch）。
            # 注意：即使 early-binding，ActiveDoc 仍回傳 IModelDoc2，
            # IDrawingDoc 專屬方法（如 GetCurrentSheet）需用替代方案。
            try:
                app = win32com.client.gencache.EnsureDispatch("SldWorks.Application")
                logger.info("SolidWorks COM 連線成功（early-binding）")
            except Exception:
                app = win32com.client.Dispatch("SldWorks.Application")
                logger.info("SolidWorks COM 連線成功（late-binding）")
            app.Visible = True
            _member(app, "RevisionNumber")  # 健康檢查：失效的實例在這裡就會失敗
        except Exception as e:
            self._init_error = f"無法連線到 SolidWorks，請確認 SolidWorks 已啟動: {e}"
            raise SWNotRunningError(self._init_error) from e

        pid = None
        try:
            value = _member(app, "GetProcessID")
            pid = int(value) if isinstance(value, int) else None
        except Exception:  # noqa: BLE001
            pid = None
        if pid is None:
            new = [p for p in sw_process.list_pids() if p not in before]
            pid = new[0] if len(new) == 1 else None
        owned = pid is not None and pid not in before
        return app, pid, owned

    # ------------------------------------------------------------------
    # 派送
    # ------------------------------------------------------------------

    def _process_queue(self, generation: int) -> None:
        with self._queue_lock:
            if generation != self._generation:
                return
            tasks = list(self._queue)
            self._queue.clear()
        for item in tasks:
            if item is _SHUTDOWN:
                self._running = False
                return
            func, args, kwargs, future = item
            self._busy = (getattr(func, "__name__", "?"), time.monotonic())
            try:
                result = func(*args, **kwargs)
                _set_future(future, result=result)
            except Exception as e:
                if is_disconnect_error(e) and generation == self._generation:
                    self._reset_reason = f"COM 連線已失效：{e}"
                    logger.warning("%s；下一次呼叫會重建連線", self._reset_reason)
                _set_future(future, error=e)
            finally:
                if generation == self._generation:
                    self._busy = None

    def _fail_pending(self, reason: str) -> None:
        with self._queue_lock:
            tasks = list(self._queue)
            self._queue.clear()
        for item in tasks:
            if item is not _SHUTDOWN:
                _set_future(item[3], error=SWConnectionError(reason))

    async def _dispatch(self, func: Callable, args: tuple, kwargs: dict, timeout: float) -> Any:
        future: Future = Future()
        with self._queue_lock:
            self._queue.append((func, args, kwargs, future))
        self._queue_event.set()
        loop = asyncio.get_running_loop()
        try:
            return await asyncio.wait_for(
                loop.run_in_executor(None, future.result, timeout),
                timeout=timeout + 5,
            )
        except (asyncio.TimeoutError, TimeoutError) as e:
            self._suspect = True
            raise SWTimeoutError(
                f"COM 操作逾時（{timeout:g}s）: {getattr(func, '__name__', func)}"
            ) from e

    async def execute(
        self,
        func: Callable,
        *args: Any,
        timeout: float | None = None,
        **kwargs: Any,
    ) -> Any:
        """將 callable 派發到 COM Worker Thread 執行。

        timeout 為此呼叫的逾時秒數，未指定時使用 COM_TIMEOUT（30s）。
        建模、批次轉檔等長操作請明確指定較大的值。
        """
        if not self._started:
            raise SWConnectionError("COM Worker Thread 未啟動")
        timeout = COM_TIMEOUT if timeout is None else float(timeout)
        if timeout <= 0:
            raise ValueError(f"timeout 必須為正數: {timeout}")
        await self._ensure_ready()
        return await self._dispatch(func, args, kwargs, timeout)

    async def _ensure_ready(self) -> None:
        """呼叫前確認連線可用；必要時重建（不重做先前失敗的操作）。"""
        loop = asyncio.get_running_loop()
        reason = self._needs_reset()
        if reason is None and self._suspect:
            busy = self._busy
            if busy is not None:
                name, since = busy
                elapsed = time.monotonic() - since
                stuck_after = config.STUCK_TIMEOUT
                if elapsed < stuck_after:
                    raise SWTimeoutError(
                        f"SolidWorks 仍在處理上一個操作 {name}（已執行 {elapsed:.0f}s）；"
                        f"請稍後再試。超過 {stuck_after:.0f}s 仍未完成會自動重建連線"
                    )
                reason = f"上一個操作 {name} 已佔用 {elapsed:.0f}s，視為卡死"
            else:
                try:
                    await self._dispatch(self._probe, (), {}, HEALTH_TIMEOUT)
                    self._suspect = False
                except SWTimeoutError:
                    reason = f"健康檢查逾時（{HEALTH_TIMEOUT}s）"
                except Exception as e:  # noqa: BLE001
                    if not is_disconnect_error(e):
                        raise
                    reason = f"健康檢查失敗：{e}"
        if reason is not None:
            await loop.run_in_executor(None, self.reset, reason)

    def _needs_reset(self) -> str | None:
        if not self._running:
            return self._init_error or "COM 連線未建立"
        if self._reset_reason:
            return self._reset_reason
        if self._sw_pid and not sw_process.is_alive(self._sw_pid, self._sw_created):
            return f"SolidWorks 程序已結束（PID {self._sw_pid}）"
        return None

    def _probe(self) -> str:
        return str(_member(self.get_app(), "RevisionNumber"))

    # ------------------------------------------------------------------
    # 重建與關閉
    # ------------------------------------------------------------------

    def reset(self, reason: str = "手動重建") -> None:
        """放棄目前連線並建立新連線。

        舊 worker 卡在 COM 呼叫時收不回來；依關閉規則結束對應的 SolidWorks
        讓 RPC 返回，仍收不回就放棄該執行緒（daemon）。
        """
        with self._lifecycle_lock:
            logger.warning("重建 SolidWorks COM 連線：%s", reason)
            old_thread = self._thread
            old_pid, old_created = self._sw_pid, self._sw_created
            may_kill = self._may_close(self._owned)

            self._exit_on_shutdown = False
            self._running = False
            self._generation += 1
            self._fail_pending(f"COM 連線重建中：{reason}")
            self._queue_event.set()
            if old_thread is not None and old_thread.is_alive():
                old_thread.join(timeout=JOIN_TIMEOUT)

            if old_pid and sw_process.is_alive(old_pid, old_created):
                if may_kill:
                    if sw_process.terminate(old_pid, old_created):
                        logger.info("已結束失效的 SolidWorks（PID %s）", old_pid)
                    else:
                        logger.warning("無法結束 SolidWorks（PID %s）", old_pid)
                else:
                    logger.warning(
                        "SolidWorks（PID %s）不是 MCP 啟動的，依 %s 規則保留",
                        old_pid, config.SW_EXIT_POLICY,
                    )
            if old_thread is not None and old_thread.is_alive():
                old_thread.join(timeout=JOIN_TIMEOUT)
                if old_thread.is_alive():
                    logger.warning("舊 COM worker 仍卡在呼叫中，已放棄該執行緒")
                    # 保留參考，避免在錯誤的執行緒釋放 STA COM 物件
                    self._abandoned.append(self._sw_app)

            self._remove_session()
            self._sw_app = None
            self._sw_pid = self._sw_created = None
            self._owned = False
            self._start_worker()

    def _may_close(self, owned: bool) -> bool:
        policy = config.SW_EXIT_POLICY
        return policy == "always" or (policy == "owned" and owned)

    def _close_solidworks(self, app: Any) -> None:
        """在 worker 執行緒內正常關閉 SolidWorks；不存任何檔案。"""
        try:
            app.CloseAllDocuments(True)  # True = 包含未存檔文件，直接關閉不存檔
        except Exception as e:  # noqa: BLE001
            logger.warning("CloseAllDocuments 失敗: %s", e)
        try:
            app.ExitApp()
            logger.info("已要求 SolidWorks 結束（PID %s）", self._sw_pid)
        except Exception as e:  # noqa: BLE001
            logger.warning("ExitApp 失敗: %s", e)

    def shutdown(self, timeout: float | None = None) -> None:
        """停止 worker、釋放 COM；依關閉規則結束 SolidWorks 程序。

        可重複呼叫。`timeout` 為等待 SolidWorks 正常結束的秒數。
        """
        with self._lifecycle_lock:
            if not self._started:
                return
            self._started = False
            wait = config.SW_EXIT_TIMEOUT if timeout is None else float(timeout)
            pid, created = self._sw_pid, self._sw_created
            close = bool(pid) and self._may_close(self._owned) and sw_process.is_alive(pid, created)
            self._exit_on_shutdown = close

            thread = self._thread
            if thread is not None and thread.is_alive():
                with self._queue_lock:
                    self._queue.append(_SHUTDOWN)
                self._queue_event.set()
                thread.join(timeout=max(JOIN_TIMEOUT, wait))
                if thread.is_alive():
                    self._generation += 1  # 卡住的 worker 之後返回也不再處理佇列
            self._running = False
            self._fail_pending("SWConnection 已關閉")

            if close:
                if sw_process.wait_exit(pid, wait):
                    logger.info("SolidWorks 已結束（PID %s）", pid)
                elif sw_process.terminate(pid, created):
                    logger.warning("SolidWorks 未在 %.0fs 內結束，已強制結束（PID %s）", wait, pid)
                else:
                    logger.error("無法結束 SolidWorks（PID %s）", pid)
            elif pid:
                logger.info(
                    "保留 SolidWorks（PID %s，%s，規則 %s）",
                    pid, "MCP 啟動" if self._owned else "既有實例", config.SW_EXIT_POLICY,
                )
            self._remove_session()
            self._sw_pid = self._sw_created = None
            self._owned = False
            self._exit_on_shutdown = False
            logger.info("SWConnection 已關閉")

    # ------------------------------------------------------------------
    # session 記錄與殘留清理
    # ------------------------------------------------------------------

    @staticmethod
    def _session_path(server_pid: int | None = None) -> Path:
        return Path(config.SESSION_DIR) / f"sw_session_{server_pid or os.getpid()}.json"

    def _write_session(self) -> None:
        if not self._sw_pid:
            return
        record = {
            "server_pid": os.getpid(),
            "server_created": sw_process.creation_time(os.getpid()),
            "sw_pid": self._sw_pid,
            "sw_created": self._sw_created,
            "owned": self._owned,
            "written_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        }
        try:
            path = self._session_path()
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(record), encoding="utf-8")
        except OSError as e:
            logger.warning("無法寫入 session 記錄: %s", e)

    def _remove_session(self) -> None:
        try:
            self._session_path().unlink(missing_ok=True)
        except OSError as e:
            logger.warning("無法刪除 session 記錄: %s", e)

    @staticmethod
    def cleanup_stale_sessions() -> dict:
        """清理已不存在的 server 留下的 SolidWorks（啟動時呼叫，在 start() 之前）。

        - server 仍在執行：只回報，不動它（可能是另一個 HTTP／stdio server）。
        - server 已不存在：依關閉規則結束它記錄的 SolidWorks（需映像檔與建立
          時間都相符），再刪除記錄檔。
        """
        report: dict = {"terminated": [], "kept": [], "active_servers": [], "invalid": []}
        directory = Path(config.SESSION_DIR)
        if not directory.is_dir():
            return report
        policy = config.SW_EXIT_POLICY
        for path in sorted(directory.glob("sw_session_*.json")):
            try:
                record = json.loads(path.read_text(encoding="utf-8"))
                server_pid = int(record["server_pid"])
            except (OSError, ValueError, KeyError, TypeError):
                report["invalid"].append(path.name)
                path.unlink(missing_ok=True)
                continue
            if server_pid == os.getpid():
                continue
            if sw_process.is_alive(server_pid, record.get("server_created")):
                report["active_servers"].append(server_pid)
                logger.warning(
                    "另一個 MCP server 仍在執行（PID %s），不處理它的 SolidWorks", server_pid
                )
                continue
            sw_pid = record.get("sw_pid")
            sw_created = record.get("sw_created")
            if sw_pid and sw_process.is_alive(sw_pid, sw_created):
                close = policy == "always" or (policy == "owned" and record.get("owned"))
                if close and sw_process.terminate(sw_pid, sw_created):
                    report["terminated"].append(sw_pid)
                    logger.warning(
                        "已結束上一個 MCP server（PID %s）殘留的 SolidWorks（PID %s）",
                        server_pid, sw_pid,
                    )
                else:
                    report["kept"].append(sw_pid)
            path.unlink(missing_ok=True)
        return report

    # ------------------------------------------------------------------
    # COM 物件存取
    # ------------------------------------------------------------------

    def get_app(self) -> Any:
        if self._sw_app is None:
            raise SWNotRunningError("SolidWorks COM 連線不可用")
        worker_id = self._worker_thread_id
        current = threading.get_ident()
        if worker_id is not None and current != worker_id:
            raise SWConnectionError(
                f"SolidWorks COM 物件只能在其 Worker Thread 使用"
                f"（目前執行緒 {current}，Worker {worker_id}）。"
                f"請改用 sw.execute(func, ...) 將呼叫派送到 Worker Thread。"
            )
        return self._sw_app

    def get_active_doc(self) -> Any:
        app = self.get_app()
        doc = app.ActiveDoc
        if doc is None:
            raise SWConnectionError("目前沒有開啟的文件")
        return doc

    def status(self) -> dict:
        """目前連線狀態（診斷與驗證腳本用；不碰 COM）。"""
        return {
            "running": self._running,
            "generation": self._generation,
            "sw_pid": self._sw_pid,
            "owned": self._owned,
            "policy": config.SW_EXIT_POLICY,
            "init_error": self._init_error,
            "reset_reason": self._reset_reason,
        }


def _set_future(future: Future, result: Any = None, error: BaseException | None = None) -> None:
    """設定 future；已被設定過（例如重建時已判失敗）就略過。"""
    if future.done():
        return
    try:
        if error is not None:
            future.set_exception(error)
        else:
            future.set_result(result)
    except Exception:  # noqa: BLE001 - InvalidStateError
        pass
