# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What This Is

SolidWorks MCP Server — 透過 pywin32 COM 橋接 SolidWorks 2024 SP05，讓 Claude Code 從區網呼叫 MCP tools 操作 SolidWorks 出工程圖。

## Commands

```bash
# 測試（全部）
python -m pytest tests/ -q

# 測試（單一檔案）
python -m pytest tests/test_sw_connection.py -v

# 測試（單一 test）
python -m pytest tests/test_sw_connection.py::test_execute_returns_result -v

# 啟動 server（需在有 SolidWorks 的主機上）
python src/server.py
```

## Architecture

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

核心設計約束：SolidWorks COM 必須在同一個 STA 執行緒操作。所有 tool handler 是 async，透過 `SWConnection.execute()` 將 callable 派發到專用的 COM Worker Thread，用 `concurrent.futures.Future` 橋接 async/sync。

### Tool 註冊模式

每個 `src/tools/*.py` 匯出 `register_tools(mcp, sw)`，在 `server.py` 啟動時統一註冊。Tool handler 內部透過 `sw.execute(_com_function, args)` 派發 COM 操作，catch `SWError` 轉成 `ToolError`。

### 截圖回傳機制

`capture_drawing` 預設 auto 模式：截圖 <= 1MB 回傳 base64 ImageContent，超過存 SMB 共享資料夾回傳路徑。可用 `output_mode` 強制指定。

## Configuration

設定從 `.env` 載入（python-dotenv），範本見 `.env.example`。`conftest.py` 將 `src/` 加入 sys.path。

## Development Phases

- Phase 1（完成）: 檔案操作 + 基本出圖 + 標註 + 輸出
- Phase 2（完成）: 組立件分析 — 配合關係讀取 + 特徵樹
- Phase 3（完成）: 進階視圖 — 剖面圖、局部放大、自訂視圖、氣球標註、BOM 表
- Phase 4（完成）: 唯讀查詢 — 自訂屬性、質量屬性、包圍盒、圖頁視圖、文件健康、量測
- Phase 5（完成）: 工程圖補完 — 圖頁屬性、中心線/基準/表面符號、孔標註/孔表、
  修訂符號/註記、輔助/中斷/裁切視圖、表格匯出與排序、堆疊氣球

- Phase 6（完成）: Tier 3 建模寫入 — 草圖建立與修改 → 伸長／旋轉／除料 →
  圓角／倒角／薄殼 → 陣列／鏡射 → 參考幾何 → 插入元件與配合 →
  干涉檢查 → 爆炸視覺化與矩陣還原

- Phase 7（完成）: Tier 4 輸出與資料整合 — STEP/IGES/DXF/DWG/STL/Parasolid →
  安全列印到檔案／明確授權實體列印 → 批次匯出 → Pack and Go → 唯讀外部參考

目前共 **100 tools**。Tier 0 補上 `create_part`、`create_assembly`、
`save_document`、`rebuild_document`，因此原生文件生命週期也完全走 MCP 單一 STA worker。
Phase 6 補上原設計遺漏的六個草圖修改工具
（trim / offset / fillet / chamfer / convert entities / fully define）與
`restore_explode_demo`；Phase 7 新增五個 Tier 4 tools。詳見 `docs/phase*.md`、`docs/plans/`（Tier 3 見
`docs/plans/2026-11-27-tier3-modeling-design.md` 與 `-impl.md`）
與 `docs/roadmap-priority.md`。

## Key Constraints

- COM 操作預設逾時 30 秒（`sw_connection.COM_TIMEOUT`）；長操作可逐次覆寫：
  `await sw.execute(func, *args, timeout=120)`（建模、批次匯出可用到 120s）
- **COM 物件只能在其 Worker Thread 使用**：`sw.get_app()` / `sw.get_active_doc()`
  只可在 `sw.execute()` 派送的函式內呼叫，否則會拋 `SWConnectionError`
- SWConnection 是 Singleton，測試時需 reset `_instance` 並 mock `pythoncom` + `win32com.client`
- SW 主機僅區網，所有依賴需離線安裝（`pip download -d ./wheels`）
- 出圖規格：第一角法、mm、公司圖框模板

## 共用模組（新增 tool 前先看這裡）

- `src/sw_connection.py` — STA worker、`execute()`、連線生命週期。server 關閉時依
  `SW_MCP_SW_EXIT_POLICY`（預設 `owned`）關閉 SolidWorks；斷線、程序結束或逾時後健康檢查
  失敗時，下一次呼叫自動 `reset()`，**不重做**失敗的操作。啟動前 `cleanup_stale_sessions()`
  清掉當掉的 server 留下的 SolidWorks。新增 tool 不需要處理這些。
- `src/sw_process.py` — 程序列舉與結束；`terminate()` 會核對映像檔與建立時間，不要繞過它。

- `src/sw_constants.py` — `SW_DOC_PART/ASSEMBLY/DRAWING`、`SW_OPEN_*`、
  `OPEN_ERRORS` / `WARNINGS` / `SAVE_ERRORS` 錯誤碼對照、`describe(code, table)`、
  `document_type_of(path)`。不要在 tool 裡重新定義這些常數。
- `src/sw_docs.py` — `resolve_document(file_path=None, allow_open=True,
  fallback_to_active=False, activate=True)` 回傳 `{"doc", "path", "source", "errors", "warnings"}`。
  指定路徑時預設用 `ActivateDoc3` 啟用目標，因為許多寫入 API 只操作 ActiveDoc。
- `src/tools/query_common.py` — 查詢類共用的取值工具：`safe_get()` / `safe_call()`
  （吞掉 COM 例外並回傳預設值）、`rnd()`、`to_list()`、`box_to_dict()`、
  `measure_value()`（把 SW 的 `-1` 哨兵值轉成 `None`）。**late-binding 下多數
  SolidWorks 成員是「屬性」不是「方法」**，讀值請優先用 `safe_get`。
- `src/tools/query.py` — Tier 1 六個唯讀查詢工具的實作（自訂屬性、質量屬性、
  包圍盒、圖頁視圖、文件健康、量測）。新增查詢工具可沿用同一套
  `_dispatch()` + `safe_get()` 模式。
- `src/tools/sheet_ops.py` — `_read_paper_size()`（唯一可靠的圖紙尺寸來源）、
  `_resolve_sheet()`、`_set_sheet_properties()`。
- `src/tools/symbols.py` / `notes.py` / `table_ops.py` / `views_extra.py` /
  `balloons.py` — Tier 2 工程圖補完工具。五個模組各自有一份
  `_drawing_doc()` / `_views()` / `_view_by_name()` / `_clear_selection()`，
  目前刻意重複以避免循環匯入，日後可集中到 `drawing_common.py`。
- `src/sw_binding.py` — **Tier 2/3 的早期繫結層**。`gencache.EnsureDispatch`
  在本機必定失敗（`This COM object can not automate the makepy process`），
  late-binding 下 20+ 參數的多載建模 API 不可用。這裡直接載入 typelib 已產生的
  gen_py 模組，用 `bind(obj, M.IFeature)` 換成早期繫結介面。另有
  `bind_varray()`、`feature_list()`、`find_feature_by_name()`、`select()`
  （自動重繫結成 `IEntity` 再 `Select2`）、`bounding_box()`。
  **所有呼叫都必須在 `sw.execute()` 派送的函式內**，`gen_module()` 也一樣。
- `src/tools/model_common.py` — 建模類共用：`MM`、`PLANE_ALIASES`、
  `SYSTEM_FEATURE_TYPES`、`require_part` / `require_assembly`、
  `sketch_manager` / `feature_manager` / `model_doc` / `part_doc` /
  `extension` / `selection_manager`、`feature_count`、
  `bodies` / `faces` / `edges`、`select_faces_by_box` / `select_edges_by_box`、
  `find_plane` / `select_plane`、`build_error_message`。
  Tier 3 的 7 個模組（`sketch_ops` / `feature_ops` / `modify_ops` /
  `pattern_ops` / `refgeom_ops` / `assembly_ops` / `interference_ops`）
  都建在它上面，新增建模 tool 請先看這裡。
- `src/tools/tier4_ops.py` — Tier 4 共用輸出層：副檔名驅動 SaveAs3/SaveAs2、
  安全列印、逐檔 batch、Pack and Go fallback、`GetDocumentDependencies2`。
  實體列印必須明確 `physical_print=True`；外部參考檢查保持唯讀。

### late-binding 陷阱（實測 SW 2024 SP05，新增工具前必讀）

| 現象 | 正確做法 |
|---|---|
| `IDrawingDoc::GetCurrentSheet` 回 `None` | 改用 `doc.GetSheetNames` + `doc.Sheet(name)` |
| `ISheet::GetName` 是**屬性**不是方法 | 用 `safe_get_or_call()`，兩種都試 |
| `ISheet::Name` 讀不到 | 不要用；改用 `GetName` |
| `ISheet::GetProperties` 前兩碼不是寬高 | 尺寸用 `ISheet::GetSize`；末兩碼才是寬高 |
| `sheet.GetViews` 是快照 | 建立／刪除視圖後重新 `Sheet(name)` |
| 插入式 API 成功卻回 `None` | 用對應 `Get*Count` 前後差判定，不看回傳值 |
| `IView::GetEdges` 是屬性 | 先 `safe_get`，`safe_call` 會失敗 |
| `safe_get` 讀到 bound method | `to_list()` 已擋掉不可迭代的 callable |
| Tier 2 寫入方法在 late-binding 下變屬性或找不到 | 用 `bind(doc, M.IDrawingDoc)` / `bind(view, M.IView)` |
| `ISldWorks::GetMathUtility` | SW 2024 late-binding 是屬性，不能加 `()` |
| `InsertMultiJogLeader3` 的 Points | 建立 `IMathPoint` 後用 `bind_varray()` 傳原始 IDispatch 陣列 |
| `InsertBomTable4/3` 在 IDrawingDoc 找不到 | 只掛在 `IView`；`Configuration` 要傳 `IView.ReferencedConfiguration`，傳 `""` 會得到只有表頭的空 BOM；TopLevelOnly=2 |
| BOM 排序 | `IBomTableSortData.SetColumnIndex(0, col)` / `SetAscending(0, asc)` / `SortMethod`；列數與 `SaveAsText` 在 `ITableAnnotation` |
| `InsertModelAnnotations3` 不報錯但尺寸數 0→0 | `ActivateView` 無效；全部視圖用 `AllViews=True`，單一視圖先 `SelectByID2(name, "DRAWINGVIEW")` |
| `InsertBreakHorizontal/Vertical` 不產生中斷線 | `IView::InsertBreak(orientation, p1, p2, style)`，位置是相對視圖中心的圖紙座標 |
| `InsertHoleTable3` 不產生孔表 | 先 `IEntity.Select4` 選原點頂點與圓形孔邊（`ISelectData.View` 設視圖），再 `InsertHoleTable2`；同視圖已有孔標註時不建表 |
| early-bound `INote.GetText` / `GetBalloonInfo` | 是方法；`safe_get` 會取到 bound method，JSON 化失敗，要呼叫取值 |

### 建模類陷阱（Tier 3 實測，見 `sw_binding.py` / `model_common.py`）

| 現象 | 正確做法 |
|---|---|
| `gencache.EnsureDispatch("SldWorks.Application")` 必定失敗 | 直接載入 gen_py 模組 + `QueryInterface(IID_IDispatch)` |
| `IFeatureManager::FeatureCut4` 回 `None` 且不建特徵 | 第一個參數 `Sd` **必須 `False`**（`FeatureExtrusion3` 才是 `True`） |
| `ISketchManager::InsertSketch(True)` 回 `None` | 成功時就是 `None`；用 `ActiveSketch` 屬性判定 |
| `IModelDoc2::InsertFeatureShell` 回 `None` | 成功時就是 `None`；用 `feature_count()` 前後差判定 |
| `IModelDoc2::InsertAxis2` 回 `True`/`False` | 不是特徵物件；之後從特徵樹撈 `RefAxis` 節點 |
| `IFeatureManager::FeatureFillet3`（14 參數）回 `None` | 改用 `IModelDoc2::FeatureFillet3`（9 參數，回錯誤碼 `1`=成功）；`Radii` 給空 |
| `IModelDoc2` 沒有 `InsertFeatureChamfer` | 它只掛在 `IFeatureManager`（8 參數） |
| `IEdge` 沒有 `GetBox` | 用 `GetStartVertex`/`GetEndVertex` → `IVertex.GetPoint`；封閉邊兩端都是 `None` 時退回 `GetCurveParams()` |
| `IEdge`/`IFace2` 沒有 `Select2` | 先 `bind(obj, M.IEntity)` 再 `Select2`；用 `sw_binding.select()` |
| `doc.FirstFeature()` 回 late-bound `CDispatch` | 先 `bind(doc, M.IModelDoc2)`，取回的每個節點再 `bind(f, M.IFeature)` |
| `IAssemblyDoc::AddComponent5` 靜默回 `None` | 零件必須**已開啟**；先 `open_document_by_path` 再插 |
| `AddMate5` 參數個數不符 | 14 個真實參數，回 `(IMate2, ErrorStatus)`，不要多傳 `ErrorStatus` |
| `ToolsCheckInterference2` 拋「記憶體已鎖定」 | `LpComponents` 要用 `bind_varray()`，不能傳 Python tuple |
| `FeatureLinearPattern5` / `FeatureCircularPattern5` 一律回 `None` | 安全快速失敗；`CreateDefinition` fallback 會讓 SW 停止回應，禁止重試；改用鏡射或逐一建特徵 |
| 建立爆炸步驟的 API 全回 `None` | 建空爆炸視圖；位移用 `explode_demo_by_transform`，並用 `restore_explode_demo` 精確還原 |
| `IConfiguration::DeleteExplodeStep` | **絕對不要呼叫**，實測卡死超過 5 分鐘 |
| `GetProcessID` / `GetTitle` / `FirstFeature` / `RevisionNumber` 是**屬性** | 加 `()` 會拋 `'X' object is not callable` |
| `IMate2::GetMateEntityCount` late-bound 是屬性 | 綁定 `IMate2` 後呼叫，或兩種都接受 |
| `InsertRefPlane` 約束值 | `swRefPlaneReferenceConstraints_e` 是位元旗標：Parallel=1、Perpendicular=2、Coincident=4、Distance=8、Angle=16 |
| `InsertReferencePoint` | 類型用 `swRefPointType_e`（FaceCenter=4、Intersection=6）；回傳特徵陣列；特徵型別名是 `RefPoint` |
| `SketchTrim(0, x, y, 0)` 不修剪 | 先把草圖點轉模型座標再 `SelectByID2("", "SKETCHSEGMENT", …)`；以長度變化判定，成功時仍可能回 False |
| `IMathPoint::MultiplyTransform` 回傳未初始化值 | 用 `ModelToSketchTransform.ArrayData` 手算座標轉換 |

**Tier 3 的核心規則：建模 API 回 `None` 不等於失敗，一律用特徵數前後差判定**
（`feature_count()`，或回傳值裡的 `feature_count_before` / `after`）。
建立特徵後 `GetBodies2` / `GetEdges` / `GetFaces` 取到的指標會失效，要重新取。

驗證時只開檔、操作、確認，**不要存檔**：Tier 2 的操作會改寫 `.slddrw`。
測試副本必須放在原檔同一資料夾，複製到別處會斷參考（錯誤碼 65536）。

## 真機驗證

```bash
python tools/smoke_test.py                 # 自動挑範例零件
python tools/smoke_test.py <part.sldprt>   # 指定檔案
python -X utf8 tools/tier0_lifecycle_verify.py  # MCP-only 文件生命週期 7 項

python -X utf8 tools/tier1_verify.py       # Tier 1 六個唯讀 query
python -X utf8 tools/tier2_verify.py       # Tier 2 暫存工程圖 10 項
python -X utf8 tools/tier3_verify.py       # Tier 3 建模全鏈 20 項
python -X utf8 tools/tier4_verify.py       # Tier 4 輸出與資料整合 10 項
python -X utf8 tools/all_tools_verify.py   # 全部註冊工具逐一驗證（PASS/LIMITED/FAIL/BLOCKED）
python -X utf8 tools/lifecycle_verify.py   # 連線生命週期 11 項（會結束 SolidWorks；有開啟文件時中止）
python -X utf8 tools/tier3_verify.py --keep  # 保留暫存檔
```

不需先開 SolidWorks，腳本會自行連線、開檔、驗證後關閉（不存檔）。

`tier2_verify.py` 會建立暫存雙孔零件與工程圖，驗證修訂表、中心記號與連接線、
GTOL、表面粗糙度、熔接符號、定位註記、修訂符號、多段引線、裁切與局部剖視，
共 10 項。

`tier3_verify.py` 會在 `tempfile.mkdtemp(prefix="sw_tier3_")` 開自己的零件／
組立件，走完草圖修改 → 伸長 → 除料 → 圓角 → 倒角 → 薄殼 → 參考幾何 →
安全陣列失敗／鏡射 → 組立件 → 干涉 → 爆炸視覺化與精確還原，共 20 項。
兩者都不動使用者檔案。
