"""SolidWorks COM 連線管理 — 專用 COM Worker Thread。

所有 SolidWorks COM 操作都必須在同一個 STA 執行緒中執行。
此模組提供 SWConnection，透過 queue 將 COM 操作派發到專用執行緒。
"""

from __future__ import annotations

import asyncio
import logging
import threading
from concurrent.futures import Future
from typing import Any, Callable

import pythoncom
import win32com.client

from errors import SWConnectionError, SWNotRunningError, SWTimeoutError

logger = logging.getLogger(__name__)

COM_TIMEOUT = 30
# SolidWorks 首次啟動／冷連線可能超過 10 秒，啟動等待需比後續呼叫寬鬆。
START_TIMEOUT = 120

_SHUTDOWN = object()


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

    @classmethod
    def get_instance(cls) -> SWConnection:
        if cls._instance is None:
            raise SWConnectionError("SWConnection 尚未建立")
        return cls._instance

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(
            target=self._worker_loop,
            name="sw-com-worker",
            daemon=True,
        )
        self._thread.start()
        self._ready.wait(timeout=START_TIMEOUT)
        if not self._ready.is_set():
            self._running = False
            raise SWNotRunningError("COM Worker Thread 啟動逾時")

    def _worker_loop(self) -> None:
        pythoncom.CoInitialize()
        self._worker_thread_id = threading.get_ident()
        try:
            self._init_com()
            self._ready.set()
            logger.info("COM Worker Thread 已啟動")
            while self._running:
                self._queue_event.wait(timeout=1.0)
                self._queue_event.clear()
                self._process_queue()
        except Exception as e:
            logger.error("COM Worker Thread 異常: %s", e)
            self._ready.set()
        finally:
            self._sw_app = None
            pythoncom.CoUninitialize()
            logger.info("COM Worker Thread 已結束")

    def _init_com(self) -> None:
        try:
            # 優先嘗試 early-binding（EnsureDispatch），可提供更好的介面解析。
            # 若 type library 不可用則 fallback 到 late-binding（Dispatch）。
            # 注意：即使 early-binding，ActiveDoc 仍回傳 IModelDoc2，
            # IDrawingDoc 專屬方法（如 GetCurrentSheet）需用替代方案。
            try:
                self._sw_app = win32com.client.gencache.EnsureDispatch(
                    "SldWorks.Application"
                )
                logger.info("SolidWorks COM 連線成功（early-binding）")
            except Exception:
                self._sw_app = win32com.client.Dispatch("SldWorks.Application")
                logger.info("SolidWorks COM 連線成功（late-binding）")
            self._sw_app.Visible = True
        except Exception as e:
            raise SWNotRunningError(
                f"無法連線到 SolidWorks，請確認 SolidWorks 已啟動: {e}"
            ) from e

    def _process_queue(self) -> None:
        with self._queue_lock:
            tasks = list(self._queue)
            self._queue.clear()
        for item in tasks:
            if item is _SHUTDOWN:
                self._running = False
                return
            func, args, kwargs, future = item
            try:
                result = func(*args, **kwargs)
                future.set_result(result)
            except Exception as e:
                future.set_exception(e)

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
        if not self._running:
            raise SWConnectionError("COM Worker Thread 未啟動")
        timeout = COM_TIMEOUT if timeout is None else float(timeout)
        if timeout <= 0:
            raise ValueError(f"timeout 必須為正數: {timeout}")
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
            raise SWTimeoutError(
                f"COM 操作逾時（{timeout:g}s）: {func.__name__}"
            ) from e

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

    def shutdown(self) -> None:
        if not self._running:
            return
        with self._queue_lock:
            self._queue.append(_SHUTDOWN)
        self._queue_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=5)
        self._running = False
        logger.info("SWConnection 已關閉")
