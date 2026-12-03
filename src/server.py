"""SolidWorks MCP Server 入口。"""

import logging
import os

from mcp.server.fastmcp import FastMCP

import config
from sw_connection import SWConnection

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
)
logger = logging.getLogger(__name__)

mcp = FastMCP(
    "solidworks",
    host=config.SW_HOST,
    port=config.SW_PORT,
)
sw = SWConnection()


def register_all_tools() -> None:
    """註冊所有 MCP tools。"""
    from tools.file_ops import register_tools as register_file_ops
    from tools.drawing import register_tools as register_drawing
    from tools.annotation import register_tools as register_annotation
    from tools.export import register_tools as register_export
    from tools.assembly import register_tools as register_assembly
    from tools.query import register_tools as register_query
    from tools.sheet_ops import register_tools as register_sheet_ops
    from tools.symbols import register_tools as register_symbols
    from tools.notes import register_tools as register_notes
    from tools.table_ops import register_tools as register_table_ops
    from tools.views_extra import register_tools as register_views_extra
    from tools.balloons import register_tools as register_balloons
    from tools.sketch_ops import register_tools as register_sketch_ops
    from tools.feature_ops import register_tools as register_feature_ops
    from tools.modify_ops import register_tools as register_modify_ops
    from tools.pattern_ops import register_tools as register_pattern_ops
    from tools.refgeom_ops import register_tools as register_refgeom_ops
    from tools.assembly_ops import register_tools as register_assembly_ops
    from tools.interference_ops import register_tools as register_interference_ops
    from tools.tier4_ops import register_tools as register_tier4_ops

    register_file_ops(mcp, sw)
    register_drawing(mcp, sw)
    register_annotation(mcp, sw)
    register_export(mcp, sw)
    register_assembly(mcp, sw)
    register_query(mcp, sw)
    register_sheet_ops(mcp, sw)
    register_symbols(mcp, sw)
    register_notes(mcp, sw)
    register_table_ops(mcp, sw)
    register_views_extra(mcp, sw)
    register_balloons(mcp, sw)
    # Tier 3：建模寫入類
    register_sketch_ops(mcp, sw)
    register_feature_ops(mcp, sw)
    register_modify_ops(mcp, sw)
    register_pattern_ops(mcp, sw)
    register_refgeom_ops(mcp, sw)
    register_assembly_ops(mcp, sw)
    register_interference_ops(mcp, sw)
    # Tier 4：輸出與資料整合
    register_tier4_ops(mcp, sw)


register_all_tools()


def _shutdown_connection(timeout: float | None = None) -> None:
    """釋放 COM 並依 SW_MCP_SW_EXIT_POLICY 關閉 SolidWorks；可重複呼叫。"""
    try:
        sw.shutdown(timeout=timeout)
    except Exception:  # noqa: BLE001 - 關閉流程不可再拋例外
        logger.exception("關閉 SolidWorks 連線失敗")


def _install_exit_handlers() -> None:
    """讓 Ctrl+C、Ctrl+Break、關閉主控台視窗、登出／關機都會走清理流程。

    程序被強制結束（工作管理員、taskkill /F）時無法執行任何清理；
    那種情況由下次啟動時的 cleanup_stale_sessions() 處理。
    """
    import atexit
    import signal

    atexit.register(_shutdown_connection)

    if hasattr(signal, "SIGBREAK"):
        def _on_break(signum, frame):  # noqa: ARG001
            raise KeyboardInterrupt
        signal.signal(signal.SIGBREAK, _on_break)

    try:
        import win32api
        import win32con
    except ImportError:  # pragma: no cover - 非 Windows
        return

    def _on_console_event(event: int) -> bool:
        if event in (
            win32con.CTRL_CLOSE_EVENT,
            win32con.CTRL_LOGOFF_EVENT,
            win32con.CTRL_SHUTDOWN_EVENT,
        ):
            # Windows 只給約 5 秒，縮短等待；來不及的交給下次啟動清理
            _shutdown_connection(timeout=2)
        return False  # 交回預設處理（Ctrl+C／Ctrl+Break 由 Python 處理）

    win32api.SetConsoleCtrlHandler(_on_console_event, True)


def main() -> None:
    transport = os.getenv("SW_MCP_TRANSPORT", "streamable-http")
    logger.info(
        "啟動 SolidWorks MCP Server（%s）on %s:%s",
        transport, config.SW_HOST, config.SW_PORT,
    )
    _install_exit_handlers()
    report = SWConnection.cleanup_stale_sessions()
    if report["terminated"] or report["active_servers"] or report["invalid"]:
        logger.info("殘留 session 清理結果：%s", report)
    try:
        sw.start()
    except Exception as exc:  # noqa: BLE001 - 仍啟動 MCP；下一次 tool 呼叫會重試連線
        logger.error("SolidWorks 連線失敗，第一次 tool 呼叫時會再試：%s", exc)
    try:
        # SW_MCP_TRANSPORT=stdio lets stdio-only MCP clients launch the server directly.
        mcp.run(transport=transport)
    finally:
        _shutdown_connection()


if __name__ == "__main__":
    main()
