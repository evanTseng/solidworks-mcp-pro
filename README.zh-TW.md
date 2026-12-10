![solidworks-mcp-pro banner](assets/banner-solidworks-mcp-pro.svg)

# solidworks-mcp-pro

[![CI](https://github.com/evanTseng/solidworks-mcp-pro/actions/workflows/ci.yml/badge.svg)](https://github.com/evanTseng/solidworks-mcp-pro/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](pyproject.toml)

[English](README.md) | 繁體中文

讓 Claude——或任何支援 Streamable HTTP 的 MCP client——操作 **SolidWorks 2024 SP05** 出工程圖的 MCP server，透過 pywin32 COM API，從區網即可呼叫。

開零件、建第一角法標準視圖、加尺寸標註與氣球、插 BOM 表、輸出 PDF — 全部在 Claude 對話中完成。

## 功能

**100 個 tools**，涵蓋已完成的 Phase 1～7：

| 類別 | 數量 | 範圍 |
|------|----:|------|
| 核心出圖流程 | 25 | 原生文件生命週期、文件、視圖、尺寸、氣球、BOM、截圖、PDF、組立分析 |
| 唯讀工程查詢 | 6 | 屬性、質量、包圍盒、圖頁視圖、文件健康、量測 |
| Tier 2 工程圖補完 | 22 | 圖頁設定、中心記號／線、GTOL、符號、註記、表格、進階視圖 |
| Tier 3 建模與組立 | 40 | 草圖建立／修改、特徵、參考幾何、元件、配合、干涉、爆炸視覺化 |
| Tier 4 輸出與整合 | 5 | 多格式匯出、安全列印、批次匯出、Pack and Go、外部參考 |

下方參考表目前列出原始核心 tools。Tier 2／3 的完整狀態與驗證結果見
[`docs/roadmap-priority.md`](docs/roadmap-priority.md) 與
[`docs/tier2-tier3-completion-review.md`](docs/tier2-tier3-completion-review.md)。

## 架構

```
Claude Code ◄── Streamable HTTP ──► src/server.py (FastMCP)
                                         │
                                    async tool handlers
                                         │
                                    sw.execute(func)  ← asyncio + Future
                                         │
                                    COM Worker Thread (STA, singleton)
                                         │
                                    pywin32 COM → SolidWorks 2024 SP05
```

SolidWorks COM 必須在同一個 STA 執行緒操作。所有 tool handler 是 async，將 COM callable 派發到專用的 worker thread，用 `concurrent.futures.Future` 橋接回 async。

## 系統需求

- Windows 10/11 主機，已安裝 **SolidWorks 2024 SP05**
- **Python 3.10+**
- 支援 Streamable HTTP 的 MCP client（如 Claude Code、Codex CLI、Gemini CLI、Cursor，見[相容的 MCP clients](#相容的-mcp-clients)），與主機在同一個**信任區網**
- 選用：工程圖模板（`.drwdot`）與 SMB 共享資料夾（放大型截圖／PDF）

> 僅在 SolidWorks 2024 SP05 實測過。COM API 大致穩定，其他版本可能可用但不保證。

## 快速開始

### 1. 安裝（在 SolidWorks 主機上）

```powershell
git clone https://github.com/evanTseng/solidworks-mcp-pro.git
cd solidworks-mcp-pro
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
```

<details>
<summary>離線安裝（主機無網路時）</summary>

在有網路的機器上：

```powershell
pip download -d ./wheels -r requirements.txt
```

把 repo（含 `wheels/`）複製到 SolidWorks 主機後：

```powershell
.venv\Scripts\pip install --no-index --find-links wheels -r requirements.txt
```

</details>

### 2. 設定

```powershell
Copy-Item .env.example .env
# 編輯 .env — 變數說明見下方「設定」
```

Server 預設只綁 `127.0.0.1`（僅限本機）。若 MCP client 在區網的另一台機器上，請在 `.env` 把 `SW_MCP_HOST` 設為這台 SolidWorks 主機的區網 IP。

### 3. 啟動

```powershell
.venv\Scripts\python src\server.py
```

### 4. 從 Claude Code 連線（client 端）

```bash
claude mcp add --transport http solidworks http://<sw-host>:8080/mcp
```

接著直接對 Claude 說：「開啟 bracket.sldprt，建第一角法三視圖加尺寸標註，輸出 PDF。」

## 相容的 MCP clients

任何支援 **Streamable HTTP**、且在你的機器（或區網內）執行的 MCP client 都能連線。已查證的例子：

| Client | 設定 |
|--------|------|
| Claude Code | `claude mcp add --transport http solidworks http://<sw-host>:8080/mcp` |
| Codex CLI | `config.toml`：`[mcp_servers.solidworks]`<br>`url = "http://<sw-host>:8080/mcp"` |
| Gemini CLI | `gemini mcp add --transport http solidworks http://<sw-host>:8080/mcp` |
| Cursor | `mcp.json`：`{ "mcpServers": { "solidworks": { "url": "http://<sw-host>:8080/mcp" } } }` |
| VS Code Copilot | `.vscode/mcp.json`：`{ "servers": { "solidworks": { "type": "http", "url": "http://<sw-host>:8080/mcp" } } }` |
| Cline | `cline_mcp_settings.json`：`{ "mcpServers": { "solidworks": { "type": "streamableHttp", "url": "http://<sw-host>:8080/mcp" } } }` |
| Windsurf | `~/.codeium/windsurf/mcp_config.json`：`{ "mcpServers": { "solidworks": { "serverUrl": "http://<sw-host>:8080/mcp" } } }` |
| Continue / Zed / JetBrains AI Assistant / opencode / Goose | 見各自的 MCP 文件（`url` / `uri` 欄位） |

Agent 框架也可以：OpenAI Agents SDK（`MCPServerStreamableHttp`）、LangChain（`langchain-mcp-adapters`）。

> 雲端代理連線的 connector 連不到僅限區網的 server：Claude Desktop / claude.ai 的 custom connectors 與 Anthropic Messages API 的 MCP connector 都是從廠商雲端發起連線——而這正是信任區網安全模型要擋下的。

## 設定

所有設定從 `.env` 載入（範本見 `.env.example`）：

| 變數 | 預設值 | 說明 |
|------|--------|------|
| `SW_MCP_HOST` | `127.0.0.1` | Server 綁定位址；預設只限本機，區網連線請設為本機的區網 IP |
| `SW_MCP_PORT` | `8080` | Server 埠號 |
| `SW_MCP_TRANSPORT` | `streamable-http` | MCP 傳輸方式：`streamable-http`，或 `stdio`（由只支援 stdio 的 client 以子行程啟動 server，此時不使用 host／port） |
| `SW_MCP_SMB_PATH` | `C:\mcp-share` | Server 端資料夾，放超過 base64 上限的截圖／PDF |
| `SW_MCP_SMB_CLIENT_PATH` | （空） | 同一個資料夾在 client 端看到的路徑（如 `U:\mcp-share`），用於改寫回傳路徑 |
| `SW_MCP_TEMPLATE` | （空） | `create_drawing` 使用的工程圖模板（`.drwdot`） |
| `SW_MCP_PAPER_SIZE` | `A3` | 預設圖紙大小 |
| `SW_MCP_MAX_BASE64` | `1048576` | 截圖以 base64 內嵌回傳的大小上限（bytes），超過則存共享資料夾 |
| `SW_MCP_SW_EXIT_POLICY` | `owned` | server 關閉或重建連線時如何處理 SolidWorks：`owned` 只關閉 server 自己啟動的實例；`always` 一律關閉（未存檔修改會遺失）；`never` 只釋放 COM |
| `SW_MCP_SW_EXIT_TIMEOUT` | `15` | 等待 SolidWorks 正常結束的秒數，逾時才強制結束 |
| `SW_MCP_STUCK_TIMEOUT` | `300` | COM 逾時後，上一個操作仍佔住連線超過此秒數，才視為卡死並重建連線 |
| `SW_MCP_SESSION_DIR` | `logs/` | 每個 server 的 session 記錄，用來清理當掉的 server 留下的 SolidWorks |

## 安全性

**本 server 沒有任何認證機制。**能連到這個埠的人就能操作你的 SolidWorks 並透過它讀寫檔案。

- 只部署在**信任的區網** — 絕不把埠暴露到公網
- 預設綁 `127.0.0.1`，只有本機能連；需要區網連線時，綁定特定區網介面，不要用 `0.0.0.0`
- 可加作業系統防火牆規則，限制只有已知 client IP 能連

## Tool 參考

### 檔案操作

| Tool | 說明 |
|------|------|
| `open_document` | 開啟 SolidWorks 文件（`.sldprt` / `.sldasm` / `.slddrw`） |
| `close_document` | 關閉指定文件 |
| `list_open_documents` | 列出所有目前開啟的文件 |

### 出圖視圖

| Tool | 說明 |
|------|------|
| `create_drawing` | 從模板建立新工程圖文件 |
| `insert_standard_views` | 插入獨立標準視圖（無投影關聯、可自訂比例） |
| `insert_standard_views_aligned` | 第一角法自動建立前／上／右三視圖（投影關聯、自動縮放） |
| `insert_section_view` | 在父視圖上建立剖面圖 |
| `insert_detail_view` | 在父視圖上建立局部放大圖 |
| `insert_custom_view` | 插入具名視角或任意 XYZ 旋轉角度視圖 |

### 標註

| Tool | 說明 |
|------|------|
| `insert_model_dimensions` | 匯入模型尺寸到工程圖視圖 |
| `probe_drawing_edges` | 查詢視圖可見邊線（index／類型／mm 座標），供標尺寸前定位 |
| `add_dimension` | 對查詢到的邊線加線性／直徑／半徑／角度尺寸 |
| `auto_add_reference_dimensions` | 自動加參考尺寸（外形 + 圓形），適用無參數化尺寸的幾何 |
| `insert_balloon` | 在組立件工程圖視圖插入氣球標註（可指定零件過濾） |
| `insert_bom_table` | 插入 BOM 表（Top-Level Only） |

### 輸出

| Tool | 說明 |
|------|------|
| `capture_drawing` | 截取目前工程圖為 JPEG（base64 內嵌或共享資料夾路徑） |
| `capture_view` | 從 3D 模型截取多角度截圖 |
| `save_as_pdf` | 將目前工程圖輸出為 PDF |
| `save_drawing` | 儲存目前工程圖（`.slddrw`） |

### 組立件分析

| Tool | 說明 |
|------|------|
| `read_assembly_mates` | 讀取組立件中指定零件的所有配合關係 |
| `get_feature_tree` | 讀取文件的特徵樹 |

## 文件

- [100 個 tools 完整參考](docs/tool-reference.md)
- [操作手冊](docs/operations-guide.md)
- [本機 Kiro 部署](docs/local-deployment.md)
- [故障排除](docs/troubleshooting.md)
- [Tier 0～4 active 規格](docs/specs/)
- [測試操作手冊](docs/testing-guide.md)
- [100-tool 測試追蹤矩陣](docs/test-matrix.md)
- [Coverage 報告](docs/coverage-report.md)

## 開發

```powershell
# 跑全部測試（不需要 SolidWorks — COM 層全部 mock）
.venv\Scripts\pytest tests/ -v
```

行為契約在 `docs/specs/` — `status: active` 的 spec 描述已出貨功能的預期行為。設計歷程在 `docs/plans/`。

開發環境設定與 PR 規範見 [CONTRIBUTING.md](CONTRIBUTING.md)。

## 授權

[MIT](LICENSE)。本專案衍生自 [haunchen/solidworks-mcp](https://github.com/haunchen/solidworks-mcp)，
依原 MIT 授權條款散布，原始著作權聲明保留於 [LICENSE](LICENSE)。

## 商標聲明

SOLIDWORKS 是 Dassault Systèmes 的註冊商標。本專案是獨立的開源專案，與 Dassault Systèmes 沒有任何關係，也未經其認可或贊助。使用本專案需要自行取得合法的 SOLIDWORKS 授權。
