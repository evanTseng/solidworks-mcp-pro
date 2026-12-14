# HANDOFF — solidworks-mcp-pro 交接文件

_最後更新：2026-12-14_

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
| 單元測試 | 440/440 通過；分檔執行維持低記憶體 |
| 真機驗證 | 2026-12-01 於 solidworks-mcp-pro 重跑：Tier 0 smoke 7/7 + MCP lifecycle 7/7（100 tools）；Tier 1 6/6；Tier 2 10/10；Tier 3 20/20；Tier 4 10/10；截圖工具經 MCP 實測著色正常 |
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

- 2026-12-01 全部測試：**419/419 通過**（5.5 修正後；先前 398）（含先前一直失敗的 3 個 `test_custom_view`，
  以及新增的維運文件／驗證腳本 tool 數檢查、截圖顯示模式回歸測試）。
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
`tools/tier0_lifecycle_verify.py` 也改成從 `src/tools` 推算期望 tool 數；
`test_operational_docs_and_verifiers_do_not_hard_code_stale_tool_count` 會擋下
維運文件或驗證腳本裡殘留的舊數字。

`docs/coverage-report.md` 已於 2026-12-01 依 testing-guide 逐檔重新收集：
398/398、55.3%（6784 statements）。比先前的 57.1% 低，是因為舊報告是在
程式碼較少（6456 statements）時產生的，不是測試變少。

`docs/plans/` 是上游 haunchen/solidworks-mcp 的歷史設計紀錄，保留原文，
裡面的 repo 名稱、issue 連結與 `gh` 指令都指向上游，**不要**批次改成 -pro。

本機部署：`.env`（未納入版控）綁 `127.0.0.1:8080`，輸出目錄為使用者
本機資料夾，範本為 SolidWorks 2024 安裝附的 `工程圖.DRWDOT`。
`src/config.py` 沒有 `.env` 時預設綁 `127.0.0.1`（只限本機）；要讓區網其他主機連線，
必須在 `.env` 明確設定 `SW_MCP_HOST`。

### 5.4 2026-12-01 真機驗證紀錄（solidworks-mcp-pro）

- 環境：SolidWorks Premium 2024 SP5.0（revision 32.5.0），`.env` 綁 `127.0.0.1:8080`。
- 權限：SolidWorks 必須和 MCP server 以**相同權限**執行。原本 `SLDWORKS.exe` 設了
  「以系統管理員身分執行」，server 會在啟動時拿到 `-2147024156`（要求的操作需要
  提升權限），COM worker 直接結束，之後每個 tool 都只回 30 秒逾時。使用者已取消
  該設定，改以一般權限執行後全部通過。見 `docs/troubleshooting.md`。
- 結果：smoke 7/7、Tier 0 MCP lifecycle 7/7（MCP 列出 100 tools）、Tier 1 6/6、
  Tier 2 10/10、Tier 3 20/20、Tier 4 10/10（列印只走 FILE: port，印表機佇列無工作）。
- 截圖：`capture_view`（front / isometric / custom）、`capture_view_oriented`、
  `probe_display_api` 經 MCP 實測成功。實測時發現 `_ensure_shaded()` 把
  `IModelView.DisplayMode` 設成 2，但 SW 2024 `swconst.tlb` 的
  `swViewDisplayMode_e` 中 2 是「移除隱藏線」，自訂角度與 oriented 截圖因此是線框圖。
  已改成 `SW_VIEW_DISPLAY_SHADED_WITH_EDGES = 5`，重測後為著色＋邊線。
- 注意：Tier 3 驗證留下的 `tier3_part.SLDPRT` 是建模前存的空零件，拿它截圖只會得到
  純背景。截圖驗證請用有實體的模型（本次用 SW 內建軸承零件的暫存複本）。
- ~~尚未處理：COM 連線失敗時 server 不會立即回報原因，只會逾時。~~ 已於 5.6 修正。

### 5.5 2026-12-01 全 100 工具逐一實機驗證與修正（`tools/all_tools_verify.py`）

`python -X utf8 tools/all_tools_verify.py` 經 FastMCP tool manager 逐一呼叫全部註冊工具，
只用 `%TEMP%\sw_all_tools_*` 暫存檔，判定以特徵數／數量差／輸出檔為準；報告寫在暫存資料夾的
`all_tools_report.json`。狀態：PASS / LIMITED（文件已記載的限制）/ FAIL / BLOCKED（前置工具失敗）。

- 首輪：PASS 84、LIMITED 3、FAIL 12、BLOCKED 1。
- **修正後：PASS 97、LIMITED 3、FAIL 0、BLOCKED 0**；Tier 1～4 既有驗證仍為 6/6、10/10、20/20、10/10。
- LIMITED（不變）：`linear_pattern`、`circular_pattern`、`create_exploded_view`。

已修正的工具與實機確認過的根因（回歸測試在 `tests/test_real_machine_fixes.py`）：

| 工具 | 根因 | 修正 |
|---|---|---|
| `insert_bom_table` | 在 `IDrawingDoc` 呼叫 `InsertBomTable4/3`（只在 `IView`）；BomType 常數 1 是 PartsOnly；Configuration 傳 `""` 產生只有表頭的空 BOM | `bind(view, IView).InsertBomTable4`，TopLevelOnly=2，組態用 `IView.ReferencedConfiguration`，並登記到 `table_ops` |
| `sort_bom_table` | 依賴上一項；`IBomTableSortData` 要用 `SetColumnIndex(0, col)` / `SetAscending(0, asc)` / `SortMethod` 屬性 | 改用 early-bound setter；回傳排序前後該欄文字 |
| `export_table`（BOM） | early-bound `IBomTableAnnotation` 沒有 `SaveAsText` / `RowCount` | 文字／PDF／範本改走 `ITableAnnotation` |
| `list_balloons` / `add_stacked_balloon` / `edit_balloon_properties` | early-bound `INote.GetText` 是方法，`safe_get` 取到 bound method，`json.dumps` 失敗 | `balloons._read()` 呼叫方法取值 |
| `read_assembly_mates` | late-binding 的 `GetMateEntityCount` 是屬性，加 `()` 拋例外後配合被略過 | 綁定 `IMate2` / `IMateEntity2`，屬性與方法兩種都接受 |
| `save_drawing` | late-bound `Save3` 類型不符、`SaveAs3` 參數數目錯 | 改用 `IModelDoc2::SaveAs(path)`；非工程圖或未存檔且無路徑時明確報錯 |
| `insert_ref_plane` | 約束常數是連號，實際 `swRefPlaneReferenceConstraints_e` 是位元旗標 | Parallel=1、Perpendicular=2、Coincident=4、Distance=8、Angle=16… |
| `insert_ref_point` / `list_reference_geometry` | 類型常數對不上 `swRefPointType_e`；用 `Reference` 計數，實際型別是 `RefPoint`；回傳值是特徵陣列 | 改正列舉（Intersection=6、FaceCenter=4…），以 `RefPoint` 數量差判定。`vertex` 類型已移除（SW 沒有對應值） |
| `insert_model_dimensions` | `ActivateView` + `AllViews=False` 不插任何尺寸 | 未指定視圖用 `AllViews=True`；指定視圖先 `SelectByID2(..., "DRAWINGVIEW")`；以 `GetDimensionCount` 前後差回報 |
| `create_break_view` | `IDrawingDoc::InsertBreakHorizontal/Vertical` 不產生中斷線 | `IView::InsertBreak(orientation, p1, p2, style)`，位置換算成**相對視圖中心**；輸入仍是圖紙絕對座標 |
| `insert_hole_table` | 沒先選原點與孔邊線 | 選第一個可見頂點當原點與所有圓形邊線，再 `IView::InsertHoleTable2`；登記到 `table_ops` |
| `trim_sketch` | 用 `ISketchSegment` 選取後 `SketchTrim(0, …)` 不修剪 | option 0 先把草圖點換成模型座標再 `SelectByID2("", "SKETCHSEGMENT", …)`；以長度變化判定（成功時 API 仍可能回 False） |

仍需注意（SolidWorks 行為，不是工具缺陷）：

- `insert_hole_table` 必須在同一視圖的 `add_hole_callouts` **之前**；已有孔標註時 SW 不建孔表，工具會回警告。
- `IMathPoint::MultiplyTransform` 經 COM 回傳未初始化的值；草圖↔模型座標要用
  `ModelToSketchTransform.ArrayData` 手算（見 `sketch_ops._sketch_point_to_model`）。
- `sketch_chamfer` 預設 `chamfer_type=0` 是 `swSketchChamfer_DistanceAngle`，等距倒角要傳 2。
- `get_feature_tree(doc_name)` 以區分大小寫比對；用 `list_open_documents` 回報的標題（如 `plate.SLDPRT`）。
- `add_datum_and_gtol` 在已加入尺寸／符號的視圖上，基準標籤曾未插入；乾淨視圖可成功。
- `add_hole_callouts` 對兩孔零件只建 1 個孔標註，其餘候選回警告。

### 5.6 2026-12-02 連線生命週期：關閉時清掉 SolidWorks／COM，失效時重建

問題：server 結束時沒呼叫 `sw.shutdown()`，COM 參考沒釋放、`SLDWORKS.exe` 留著；
下一次啟動又接上這個已卡住的實例。初始化失敗時 `_running` 仍為 True，工具只會 30 秒逾時。

修改（`src/sw_connection.py`、新增 `src/sw_process.py`、`src/server.py`、`src/config.py`）：

- **擁有權**：連線前後各列一次 `SLDWORKS.exe` 並讀 `GetProcessID`，判定是否為 server 自己啟動（owned）。
- **關閉規則** `SW_MCP_SW_EXIT_POLICY`：`owned`（預設，只關自己啟動的）／`always`／`never`。
  關閉 = `CloseAllDocuments(True)` + `ExitApp()`（不存檔），`SW_MCP_SW_EXIT_TIMEOUT` 秒後強制結束。
- **一定走清理**：`server.main()` 用 `try/finally` + `atexit` + SIGBREAK + `SetConsoleCtrlHandler`。
  被強制結束時無法清理，改由下一次啟動處理。
- **殘留清理**：每個 server 寫 `logs/sw_session_<pid>.json`（含程序建立時間）。啟動時
  `cleanup_stale_sessions()` 結束「server 已不存在」者留下的 owned SolidWorks；server 仍在執行只回報。
  `sw_process.terminate()` 會核對映像檔名稱與建立時間，避免 PID 重複使用誤殺。
- **立即回報**：初始化失敗直接拋出原因；server 仍啟動，下一次 tool 呼叫會再試連線。
- **自動重建**：斷線類 HRESULT、SolidWorks 程序已結束、或逾時後健康檢查失敗時，下一次呼叫前
  `reset()`。失敗的那次操作不會重做。逾時的呼叫仍在跑時回報「仍在處理」，
  佔用超過 `SW_MCP_STUCK_TIMEOUT`（預設 300 秒）才視為卡死並重建。
- 每次重建遞增 generation；卡在 COM 呼叫裡被放棄的舊 worker 之後返回也不會再處理佇列。

驗證：
- 單元測試 `tests/test_sw_lifecycle.py` 21 項（全套 440/440）。
- 真機 `python -X utf8 tools/lifecycle_verify.py` **11/11**：HTTP Ctrl+Break 關閉、stdio client 關閉、
  強制結束後殘留、重啟清理、執行中 SolidWorks 被結束、執行中 SolidWorks 卡住（暫停程序）。
  該腳本會結束 SolidWorks；有開啟文件時會中止。
- 修改後重跑：smoke 7/7、`all_tools_verify.py` PASS 97 / LIMITED 3 / FAIL 0。

注意：
- 既有驗證腳本（smoke、tier1～4、all_tools）呼叫 `conn.shutdown()`，現在會關閉它們自己啟動的
  SolidWorks；接上你手動開的 SolidWorks 時則保留。
- 部分 stdio client 關閉 stdin 約 2 秒後就強制結束 server。實測 SolidWorks 仍會結束
  （`ExitApp` 已送出），但 session 記錄可能殘留，下一次啟動會刪除。
- `owned` 規則下，你手動開的 SolidWorks 卡住時不會被結束，需手動關閉或改用 `always`。

### 5.7 2026-12-04 開源前清理

- `SW_MCP_HOST` 未設定時的預設值由 `0.0.0.0` 改為 `127.0.0.1`（`src/config.py`、
  `tests/test_config.py`）。區網部署必須在 `.env` 明確設定 LAN IP；README、
  operations-guide、troubleshooting、`.env.example` 已同步說明。
- 移除文件中的個人本機路徑與特定 client 名稱，改用 `C:\path\to\solidworks-mcp-pro` 之類的佔位。
- README（中英）新增 SOLIDWORKS 商標聲明。
- `.gitignore` 排除 `*.sldprt` / `*.sldasm` / `*.slddrw`，模型與工程圖不進版控。

### 5.8 2026-12-14 圖紙大小代碼與視圖比例修正

真機（SW 2024 SP5 中文版）以 `NewDocument` / `ISheet::SetSize` 建立後用 `GetSize` 讀回，
確認 `swDwgPaperSizes_e`：6 = A4 橫 297×210、7 = A4 直、8 = A3 420×297、9 = A2 594×420、
10 = A1 841×594、11 = A0 1189×841。

| 問題 | 來源 | 修正 |
|---|---|---|
| `create_drawing(paper_size="A3")` 建出 A2 | 上游 `drawing.py`，對照表整體偏移 1（A3=9） | `SW_DRAWING_PAPER_SIZE` 改為實測值；新增 `A4V`（直放）；預設 fallback 8 |
| `set_sheet_properties(paper_size="A3")` 變成 A4 且回報 A3 | pro 版 `sheet_ops.py`（註解「未實測」） | `PAPER_SIZES` / `_VERIFIED_SIZES` 改為實測值。**行為變更：`A4` 由直放改為橫放**，直放用 `A4V` |
| `ISheet::SetSize` 偶發失敗 | SW 行為：同一圖頁連續呼叫時隔一次回 False 且不生效 | 以 `GetSize` 讀回為準，最多試 `_SET_SIZE_ATTEMPTS = 3` 次 |
| `insert_standard_views` / `insert_section_view` / `insert_custom_view` 的 `scale` 不生效 | 上游：`IView.ScaleRatio = (1, n)` 賦值無效（late／early-bound 皆然、無例外） | `_apply_view_scale()`：`UseSheetScale = False` 後設 `ScaleDecimal`；`insert_standard_views` 讀回不符時回 `warnings`，每個視圖回 `scale` |
| `set_sheet_properties` 比例成功卻回報失敗 | `_sheet_state` 用 `ISheet::GetViews` 第一個視圖當圖頁比例，但它只回模型視圖 | 新增 `_sheet_scale()`，讀 `ISheet::GetProperties2` 第 3、4 碼 |

驗證：`python -m pytest tests/ -q` 460 passed（新增 `tests/test_paper_and_scale.py`）。
真機經 MCP：A3 建圖 420×297；`scale=2/4/1` 讀回 1:2、1:4、1:1；A2→A3→A4→A3→A1→A3 連續切換全部成功、無 warning；
自訂比例視圖在 `SetScale(1,5)` 後保留原比例，沿用圖頁比例的視圖跟著變。

另發現：`IDrawingDoc::EditRebuild3` 在 late-binding 是屬性，`drawing.EditRebuild3()` 會拋
`'bool' object is not callable`（`drawing.py` 多處被 `try/except` 吞掉，未修）。

---

## 6. 下一步建議

1. ~~真機重跑 Tier 0～4 與截圖~~ 已於 2026-12-01 完成，見 5.4。
   ~~全 100 工具逐一驗證與 12 個 FAIL 修正~~ 已完成，見 5.5。之後修改任何 tool 都重跑
   `tools/all_tools_verify.py`；仍可改善的是 5.5「仍需注意」裡的預設值與大小寫比對。
2. GitHub repo `evanTseng/solidworks-mcp-pro` 已建立並設為 remote（目前 private）。
   README / CONTRIBUTING / pyproject 已指向這個網址。
   LICENSE 保留上游 `haunchen` 的著作權行（MIT 要求），`docs/plans/` 保留上游原文。
   CI 已同時監聽 `main` 與 `master`。公開前的清理見 5.7。
3. ~~建立 Git baseline~~ 已完成：`baseline before AI handoff`（132 個檔案，
   `.env` / `__pycache__` / `.pytest_cache` / `logs/` / `_t/` 均未納入版控）。
4. 補齊 README 的 100-tool 詳細參考表與使用範例。
5. 強化部署安全：MCP 認證／反向代理、限制來源 IP、輸出路徑 allowlist。
6. 將分檔低記憶體測試策略加入 CI，並保留 Tier 0～4 真機驗證清單。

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
| `tools/lifecycle_verify.py` | 連線生命週期真機驗證（11 項，會結束 SolidWorks） |
| `src/sw_process.py` | 列舉／確認／結束 SolidWorks 程序（ctypes） |
| `tools/all_tools_verify.py` | 全部註冊工具逐一真機驗證（PASS/LIMITED/FAIL/BLOCKED 報告） |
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
