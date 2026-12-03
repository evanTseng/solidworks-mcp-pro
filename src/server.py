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

if __name__ == "__main__":
    logger.info("啟動 SolidWorks MCP Server on %s:%s", config.SW_HOST, config.SW_PORT)
    sw.start()
    # SW_MCP_TRANSPORT=stdio lets stdio-only MCP clients launch the server directly.
    mcp.run(transport=os.getenv("SW_MCP_TRANSPORT", "streamable-http"))
