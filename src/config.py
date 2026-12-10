"""從 .env 載入 MCP Server 設定。"""

import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

ROOT = Path(__file__).resolve().parents[1]

SW_HOST = os.getenv("SW_MCP_HOST", "127.0.0.1")
SW_PORT = int(os.getenv("SW_MCP_PORT", "8080"))
SMB_SHARE_PATH = os.getenv("SW_MCP_SMB_PATH", r"C:\mcp-share")
SMB_CLIENT_PATH = os.getenv("SW_MCP_SMB_CLIENT_PATH", "")
TEMPLATE_PATH = os.getenv("SW_MCP_TEMPLATE", "")
DEFAULT_PAPER_SIZE = os.getenv("SW_MCP_PAPER_SIZE", "A3")
MAX_BASE64_SIZE = int(os.getenv("SW_MCP_MAX_BASE64", "1048576"))

# MCP 關閉／重建連線時如何處理 SolidWorks 程序：
#   owned  只關閉 MCP 自己啟動的 SolidWorks（預設，不動使用者手動開的實例）
#   always 一律關閉 MCP 連上的 SolidWorks（未存檔的修改會遺失）
#   never  只釋放 COM 連線，不關閉 SolidWorks
SW_EXIT_POLICIES = ("owned", "always", "never")
SW_EXIT_POLICY = os.getenv("SW_MCP_SW_EXIT_POLICY", "owned").strip().lower()
if SW_EXIT_POLICY not in SW_EXIT_POLICIES:
    raise ValueError(
        f"SW_MCP_SW_EXIT_POLICY 必須是 {', '.join(SW_EXIT_POLICIES)}，收到 {SW_EXIT_POLICY!r}"
    )
# 正常關閉 SolidWorks（ExitApp）的等待秒數，逾時才強制結束程序
SW_EXIT_TIMEOUT = float(os.getenv("SW_MCP_SW_EXIT_TIMEOUT", "15"))
# 逾時後上一個操作仍佔住 COM worker 超過這個秒數，才視為卡死並重建連線
STUCK_TIMEOUT = float(os.getenv("SW_MCP_STUCK_TIMEOUT", "300"))
# 每個 server 程序的 session 記錄檔所在資料夾（用於下次啟動時清理殘留）
SESSION_DIR = Path(os.getenv("SW_MCP_SESSION_DIR", str(ROOT / "logs")))
