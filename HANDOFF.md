# HANDOFF — solidworks-mcp-pro 交接文件

_最後更新：2026-11-29_

給接手的 AI／工程師：先讀這份，再讀 `CLAUDE.md`（架構、指令、COM 慣例）與
`docs/roadmap-priority.md`（唯一權威的排程）。這份文件只記「現況、地雷、下一步」，
不重複 CLAUDE.md 的內容。

---

## 0. 動手前先做：版控基線

這個資料夾目前**不是 git repo**（`git status` 會回 "not a git repository"）。
在讓新的 AI 改 code 之前，先建立基線，否則它改壞時你無法 diff／回滾：

```powershell
cd solidworks-mcp-pro
git init
git add -A
git commit -m "baseline before AI handoff"
```

- 工作區根目錄的 `_t/` 是除錯用的一次性 probe 腳本（100+ 個），**不要納入版控**，
  也不要當成產品程式碼參考。此資料夾未隨本專案複製，若在本機執行請自建。
- `.env` 含內網 IP、SMB 共享路徑，**不要 commit**（`.gitignore` 已排除）。

---

## 1. 直接貼給新 AI 的開場白

把 `<專案路徑>` 換成實際路徑（含 `solidworks-mcp-pro`）：

```text
你現在接手一個既有專案：solidworks-mcp-pro，路徑是 <專案路徑>。

請先只做這三件事，不要改任何程式碼：
1. 讀 HANDOFF.md、CLAUDE.md、docs/roadmap-priority.md
2. 用 10 行內跟我確認：這個專案在做什麼、目前完成到哪、有哪些已知地雷與未完成項
3. 列出你認為這次調整需要先確認的問題（最多 3 個）

我確認後會告訴你這次要改什麼。屆時請先給計畫（要改哪些檔案、怎麼驗證），
我同意後才動手。

工作規則：
- 一次只做一個可驗證的變更，改完跑 python -m pytest tests/ -q
- 不要重寫架構、不要改 tool 的註冊方式、不要動 _t/
- 驗證 SolidWorks 時只開檔、操作、確認，不要存檔
- 絕對不要呼叫 IConfiguration::DeleteExplodeStep
- 結束前更新 HANDOFF.md 的「目前狀態」與「下一步」
```

---

## 2. 專案現況

**一句話**：透過 pywin32 COM 橋接 SolidWorks，讓 MCP client（Claude Code、Codex、
Cursor…）從區網呼叫工具來出工程圖、查詢模型、建模與組裝。

| 項目 | 狀態 |
|---|---|
| 架構 | FastMCP（Streamable HTTP）→ async tool handlers → `sw.execute()` → 單一 STA COM worker thread → SolidWorks |
| Tool 數 | 100 個（程式碼實際註冊數） |
| Phase 1~3（出圖／標註／組立分析／進階視圖） | 完成 |
| Phase 4（唯讀查詢）、Phase 5 / Tier 2（工程圖補完） | **完成；真機 10/10** |
| Phase 6 / Tier 3（建模寫入、組裝、干涉、爆炸） | **完成；真機 20/20** |
| Tier 4（多格式匯出、列印、批次、Pack-and-Go、外部參考） | **完成；真機 10/10** |
| 單元測試 | 396/396 通過；分檔執行維持低記憶體 |
| 真機驗證 | Tier 0 smoke 7/7 + MCP lifecycle 7/7；Tier 1 6/6；Tier 2 10/10；Tier 3 20/20；Tier 4 10/10 |
| 開發／驗證機 | SolidWorks 2024 SP05（32.150.0048） |

目標與真機驗證版本均為 **SolidWorks 2024 SP05**。其他版本未重新驗證。

---

## 3. 執行與驗證

```powershell
# 安裝
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt

# 設定（填入內網 IP、SMB 路徑、圖框模板）
Copy-Item .env.example .env

# 啟動 server（需在裝有 SolidWorks 的主機）
.venv\Scripts\python src\server.py
```

Client 端（例：Claude Code）：

```bash
claude mcp add --transport http solidworks http://<sw-host>:8080/mcp
```

測試與驗證：

```powershell
python -m pytest tests/ -q            # 單元測試（mock COM，不必開 SolidWorks）
python -X utf8 tools/smoke_test.py             # 真機：Tier 0 COM 基礎，7 項
python -X utf8 tools/tier0_lifecycle_verify.py # MCP-only Part/Assembly/Drawing 生命週期，7 項
python -X utf8 tools/tier1_verify.py           # 真機：Tier 1 唯讀查詢，6 項
python -X utf8 tools/tier2_verify.py  # 真機：Tier 2 暫存工程圖 10 項
python -X utf8 tools/tier3_verify.py  # 真機：Tier 3 全鏈 20 項
python -X utf8 tools/tier4_verify.py  # 真機：Tier 4 輸出與資料整合 10 項
```

- `test_tier3_modeling.py` 需要 pywin32；沒有 pywin32 的機器整檔會 skip。
- 依賴只能離線安裝（SW 主機僅區網）：`pip download -d ./wheels -r requirements.txt`。
- 檔案是 UTF-8。Windows console 直接印中文會變亂碼，讀檔請指定 UTF-8。

---

## 4. 不能踩的規則

完整清單與 late-binding 陷阱表在 `CLAUDE.md`，以下是會直接弄壞東西的幾條：

1. **COM 只能在單一 STA worker thread 使用**。`sw.get_app()` / `sw.get_active_doc()`
   只能出現在 `sw.execute()` 派送的函式裡，否則會拿到 `RPC_E_WRONG_THREAD`，
   late-binding 下還會變成看似「沒有這個方法」的 `AttributeError`。
2. **所有 COM 呼叫都走 `sw.execute(func, ...)`**；預設逾時 30 秒，建模／批次可
   per-call 覆寫（例如 `timeout=120`）。
3. **插入式 API 回 `None` 不代表失敗**（`InsertSketch`、`FeatureFillet3`、
   `InsertFeatureShell`…）。一律用 `feature_count()` 前後差或 `Get*Count` 判定。
4. **late-binding 下多數成員是「屬性」不是方法**；讀值優先用 `safe_get()`，
   加 `()` 會拋 `'X' object is not callable`。
5. **建立特徵後，舊的 body／face／edge 指標會失效**，要重新 `GetBodies2` 取得。
6. **真機驗證不要存檔**。Tier 2 的操作會改寫 `.slddrw`；測試副本要放在原檔同一
   資料夾，複製到別處會斷參考（錯誤碼 65536）。
7. **絕對不要呼叫 `IConfiguration::DeleteExplodeStep`**，實測會讓 SolidWorks 卡死
   超過 5 分鐘。
8. `gencache.EnsureDispatch("SldWorks.Application")` 在這台機器必定失敗；要走
   `src/sw_binding.py` 的 gen_py + `QueryInterface` 路徑。

---

## 5. 已知問題（交接時仍未解）

### 5.1 測試狀態

- 2026-12-01 全部測試：**396/396 通過**（含先前一直失敗的 3 個 `test_custom_view`）。
- 那 3 個失敗是真 bug，不是測試問題：`bind()` 對「已經早期繫結過的物件」再呼叫
  一次 `interface(...)`，`IModelDoc2` 沒有 `QueryInterface`，於是拋
  `BindingError: 'bool' object has no attribute 'QueryInterface'`。
  同一條路徑也會讓 `capture_view` / `capture_view_oriented` 在 `_ensure_shaded()`
  之後失敗。修法：`bind()` 遇到已綁定或非 COM 物件時原樣回傳；
  `_ensure_shaded()` / `_apply_orientation()` 改為回傳綁定後的 `IModelDoc2`，
  呼叫端沿用同一個綁定物件，不再重綁 late-bound 文件。
- 先前兩個 mate 測試會讓 `MagicMock` 無限產生子節點並吃盡記憶體，現已改成
  有限、可循環偵測的測試；`_mate_features()` 本身也有 500 項安全上限。
- 建議在記憶體較小的主機逐檔執行 pytest；本次最高單一 Python 行程 95.4 MB。
- `resolve_document(path)` 現在預設會 `ActivateDoc3` 啟用目標文件。多文件同時開啟時，
  SolidWorks 寫入 API 常只操作 ActiveDoc，不能只拿到正確 COM 物件卻不啟用。

### 5.2 功能限制（是環境限制，不是 bug，別重複嘗試）

- `linear_pattern` / `circular_pattern`：`FeatureLinearPattern5` /
  `FeatureCircularPattern5` 經 COM 一律回 `None` 且不建特徵。另試過
  `CreateDefinition(swFmLPattern) + CreateFeature`，會讓 SolidWorks 停止回應，
  **不得在線上工具重試**。工具會快速回 `created=False` + 警告；請用
  `mirror_features` 或逐一建立特徵。
- 爆炸視圖：只能建立空的「爆炸視圖1」；逐階 API 全失敗。替代方案是
  `explode_demo_by_transform`，其回傳值含原始 4×4 矩陣；必須保存並傳給
  `restore_explode_demo` 精確還原。
- 原生 `IModelDocExtension::GetPackAndGo` 在本機 COM server 拒絕 0 參數呼叫。
  工具會安全退回 `GetDocumentDependencies2` + 相依檔複製。fallback 僅支援
  `flatten=True` 且不可使用 prefix/suffix，避免改名後破壞參考。
- `print_drawing` 預設禁止送實體列印；必須指定 `output_path`，或明確設定
  `physical_print=True`。真機驗證只使用 FILE: port 產生 `.prn`。
- `DeleteExplodeStep`：禁用（見上）。

### 5.3 文件狀態

README 已更新為 SolidWorks 2024 SP05 與 100 tools。完整操作與驗證文件：

- `docs/tool-reference.md`：100-tool generated reference
- `docs/operations-guide.md`、`docs/troubleshooting.md`
- `docs/specs/tier0-infrastructure.md` ～ `tier4-integration.md`
- `docs/testing-guide.md`、`docs/test-matrix.md`、`docs/coverage-report.md`
- `docs/tier2-tier3-completion-review.md`、`docs/tier4-completion-review.md`

文件裡的 tool 數不再寫死：`tools/generate_tool_reference.py` 與
`tools/generate_test_matrix.py` 直接從原始碼產生，測試也從 `_tool_nodes()`
推算期望值，新增 tool 後只要重新產生就不會再有 98 / 100 對不上的問題。

---

## 6. 下一步建議

1. ~~建立 Git baseline~~ 已完成：`baseline before AI handoff`（132 個檔案，
   `.env` / `__pycache__` / `.pytest_cache` / `logs/` / `_t/` 均未納入版控）。
2. 補齊 README 的 100-tool 詳細參考表與使用範例。
3. 強化部署安全：MCP 認證／反向代理、限制來源 IP、輸出路徑 allowlist。
4. 將分檔低記憶體測試策略加入 CI，並保留 Tier 0～4 真機驗證清單。

如果使用者要的是「調整既有行為」而不是新功能：

1. 在 `src/tools/*.py` 找到對應 tool（用 function name 搜尋）。
2. 看該模組的 `register_tools(mcp, sw)` 與內層同步函式 `_xxx()`。
3. 只改內層邏輯，維持 `sw.execute()` 派發與 `SWError → ToolError` 的慣例。
4. 在 `tests/` 補對應測試；真機再用 `smoke_test.py` 驗一次。

---

## 7. 檔案地圖

| 路徑 | 作用 |
|---|---|
| `src/server.py` | FastMCP 入口、註冊所有 tools |
| `src/sw_connection.py` | COM worker thread、`execute()`、逾時 |
| `src/sw_binding.py` | gen_py 早期繫結、`bind()`、`QueryInterface` |
| `src/sw_docs.py` | 依路徑取得文件（`resolve_document`） |
| `src/sw_constants.py` | 文件類型、開啟選項、錯誤碼對照 |
| `src/tools/*.py` | 各類 tool（drawing / annotation / query / sketch / feature…） |
| `src/tools/model_common.py` | 建模共用（單位、平面、選取、特徵數） |
| `src/tools/tier4_ops.py` | 多格式匯出、列印、批次、Pack and Go、外部參考 |
| `tests/` | pytest（mock COM） |
| `tools/smoke_test.py` | Tier 0 真機煙霧測試（7 項） |
| `tools/tier0_lifecycle_verify.py` | MCP-only Part／Assembly／Drawing 建立、重建、儲存、關閉 |
| `tools/tier1_verify.py` | Tier 1 六個唯讀 query 真機驗證 |
| `tools/tier2_verify.py` | Tier 2 暫存工程圖真機驗證（10 項，不動使用者檔案） |
| `tools/tier3_verify.py` | Tier 3 全鏈真機驗證（20 項，不動使用者檔案） |
| `tools/tier4_verify.py` | Tier 4 暫存輸出與資料整合真機驗證（10 項） |
| `docs/roadmap-priority.md` | 權威排程與各階段狀態 |
| `docs/tool-reference.md` | 由原始碼產生的 100-tool 完整操作參考 |
| `docs/operations-guide.md` / `troubleshooting.md` | 操作與故障排除 |
| `docs/test-matrix.md` / `coverage-report.md` | 測試追蹤與 coverage |
| `docs/specs/tier*.md` | Tier 0～4 active 行為規格 |
| `docs/plans/` | 每個功能的設計與實作紀錄 |
| `_t/`（工作區根目錄） | 一次性 probe 腳本與測試產物，非產品碼 |

---

## 8. 交接協議

- **小步**：一次一個可驗證的變更，改完就跑測試；不要一次動多個模組。
- **可回滾**：每個工作段落做一次 commit（前提是 §0 已建立 git 基線）。
- **不改架構**：tool 註冊、`sw.execute()` 派發、STA worker 是硬約束。
- **不碰 `_t/`**、不 commit `.env`、不在驗證時存檔。
- **更新本文件**：每次工作結束，把「目前狀態」「已知問題」「下一步」改成最新。
