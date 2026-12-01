# solidworks-mcp-pro 補齊路線圖（依優先順序）

> 依據：`SW_COM_vs_MCP_gap.md` 的差集結果，加上對 `src/sw_connection.py`、`src/tools/file_ops.py` 的架構檢視。
> 本文件是**唯一權威**的排程；`SW_COM_vs_MCP_gap.md` 第 3 節僅為本文件的摘要。
> 所有列出的 COM 成員已在 `D:\SW24\SOLIDWORKS\sldworks.tlb`（SW 2024 SP05）確認存在。

## 排序原則（三個篩子，依序套用）

1. **能不能解鎖後面的工作**：越底層、越多工具依賴的越先做（例如「重新取得文件物件」是所有新工具的前置）。
2. **有沒有可「唯讀」實作的空間**：讀取類工具能獨立測試、不會改壞使用者的檔案，先做；寫入類（建模）風險高、需要真實檔案驗證，後做。
3. **成本 vs 收益**：單一 COM 呼叫就能給出高價值答案的（質量性質、自訂屬性）排在建 10 個 COM 呼叫才能出一個特徵的（伸長、掃掠）前面。

## 現行架構的兩個硬性限制（排順序的關鍵前提）

- **COM 全走單一 STA worker，逾時硬編碼 30 秒**（`sw_connection.py:20` `COM_TIMEOUT = 30`）。批次處理、建模特徵計算、大型組合件操作很容易超過，**這是 Tier 0 要先處理的技術債**。
- **沒有「用路徑換文件物件」的共用 helper**：`ActiveDoc` 一旦不是目標文件就取不到，目前只有 `file_ops.py` 的 `_open_document` 各自處理。新工具若各自重寫會重複踩坑。

---

## Tier 0 — 前置工程與原生文件生命週期

| 項目 | 內容 | 依賴 COM | 工作量 |
|---|---|---|---|
| T0-1 | `SWConnection.execute` 支援 per-call timeout（預設仍 30s） | — | 0.5 天 |
| T0-2 | 共用 `_resolve_doc(app, file_path)` helper：`SldWorks::GetOpenDocumentByName` → 找不到時 `OpenDoc6` → 回傳 IModelDoc2 | `ISldWorks::GetOpenDocumentByName` | 0.5 天 |
| T0-3 | 統一的「型別／單位／錯誤碼」輸出慣例（`swDocType`、`swOpenDocOptions`、錯誤碼對照表） | — | 0.5 天 |
| T0-4 | 真實 SW 的 smoke test 腳本（本機 SW 2024 SP05 手動跑一輪） | — | 0.5 天 |
| T0-5 | MCP-only 建立 Part／Assembly、重建與儲存原生文件 | `NewDocument`、`ForceRebuild3`、`SaveAs` | 1 天 |

> **狀態（2026-02-13）：Tier 0 全部完成，已在 SW 2024 SP05 真機驗證。**
>
> | 項目 | 實作位置 | 驗證方式 |
> |---|---|---|
> | T0-1 | `sw_connection.py`：`execute(func, *args, timeout=None, **kwargs)` | `tests/test_sw_connection_timeout.py`（5 項） |
> | T0-2 | `src/sw_docs.py`：`resolve_document()` / `find_open_document()` / `open_document_by_path()` | `tests/test_sw_docs.py`（18 項） |
> | T0-3 | `src/sw_constants.py`：`SW_DOC_*`、`SW_OPEN_*`、`OPEN_ERRORS`、`SAVE_ERRORS`、`describe()` | 同上 |
> | T0-4 | `tools/smoke_test.py` | 真機 7/7 通過（含實際開檔 1.7s、自動關檔） |
> | T0-5 | `src/tools/file_ops.py`：`create_part` / `create_assembly` / `rebuild_document` / `save_document` | `tests/test_document_lifecycle.py` 7/7；`tools/tier0_lifecycle_verify.py` MCP-only 7/7 |
>
> 實作時另外發現並修掉一個既有架構缺陷：**COM 物件只能在其 Worker Thread 使用**。
> 主執行緒直接呼叫 `sw.get_app()` 會得到 `RPC_E_WRONG_THREAD`，而 late-binding
> 會把它變成看似「沒有這個方法」的 `AttributeError`（極難診斷）。現在
> `get_app()` 會檢查執行緒 id 並給出明確訊息導向 `sw.execute()`。

**理由**：T0-2 沒做，下面每一個工具都要自己重複寫「若不在前景就開檔」的邏輯，而且容易在 `ActivateDoc2` 失敗時拿到錯的文件。T0-1 沒做，Tier 3 的建模幾乎一定會逾時。

---

## Tier 1 — 低成本、高價值（唯讀 + 資料層）

**目標：讓 MCP 從「只會寫圖」變成「能回答零件的問題」。** 全部是新增唯讀工具，不動既有工具。

| # | 新工具（建議名稱） | 主要 COM | 產出 | 工作量 |
|---|---|---|---|---|
| 1.1 | `get_custom_properties` | `Extension::CustomPropertyManager` → `Get6`/`GetNames`/`GetAll3`，`SldWorks::GetConfigurationNames` | 每個組態的自訂屬性表（名稱/值/型別/是否連結） | 1 天 |
| 1.2 | `get_mass_properties` | `Extension::CreateMassProperty2` → `IMassProperty2`：`Mass`、`Volume`、`SurfaceArea`、`CenterOfMass`、`GetMomentOfInertia`、`UseSystemUnits` | 質量/體積/表面積/重心/慣性矩 | 1 天 |
| 1.3 | `get_bounding_box` | `Component2::GetBox`（組立件）、`Body2::GetBodyBox`、`Extension::GetVisibleBox`（已用過同族 API） | 各本體/元件的 XYZ 尺寸與中心 | 1 天 |
| 1.4 | `list_sheets_and_views` | `DrawingDoc`→轉型 `ISheet` 時須注意 ActiveDoc 限制；`ISheet::GetViews`、`IView::Name`/`Type`/`ScaleRatio`/`ReferencedModelName`/`GetDisplayDimensions` | 圖頁清單 + 每頁視圖與其尺寸數 | 1.5 天 |
| 1.5 | `get_document_info` | `SldWorks::GetOpenDocumentByName`、`IModelDoc2::GetPathName`/`GetConfigurationNames`/`GetType`、`Extension::NeedsRebuild2`、`GetWhatsWrong` | 是否需重建、錯誤特徵、組態清單 | 1 天 |
| 1.6 | `measure` | `Extension::CreateMeasure` → `IMeasure::Calculate` | 兩實體間距離/角度/最短距離 | 1.5 天 |

> **狀態（2026-02-13）：Tier 1 六個工具全部完成，已在 SW 2024 SP05 真機驗證。**
> 工具數由 21 增至 27。
>
> | 項目 | 實作位置 | 真機結果 |
> |---|---|---|
> | 1.1 | `src/tools/query.py::_get_custom_properties` | 寫入文字屬性後讀回 `value`/`resolved`/`type`/`is_linked` 正確 |
> | 1.2 | `src/tools/query.py::_get_mass_properties` | 質量 0.112236403 kg、體積 0.000112236 m³、密度 1000（自洽） |
> | 1.3 | `src/tools/query.py::_get_bounding_box` | 尺寸 0.028575 × 0.10795 × 0.10795 m，中心 (0,0,0) |
> | 1.4 | `src/tools/query.py::_list_sheets_and_views` | 1 圖頁 7 視圖，比例與參照模型皆正確 |
> | 1.5 | `src/tools/query.py::_get_document_info` | 組態、作用中組態、需重建、錯誤特徵數 |
> | 1.6 | `src/tools/query.py::_measure` | 兩面距離 0.001206 m，與 SW 介面一致 |
>
> 單元測試 `tests/test_query.py` 共 29 項；2026-11-29 全套 387 項通過。
> `python -X utf8 tools/tier1_verify.py` 六個 query 真機 6/6 通過。
>
> 實作時發現 late-binding 的關鍵陷阱，後續新增工具務必注意：
>
> | 陷阱 | 具體案例 |
> |---|---|
> | 文件寫「方法」實際是**屬性** | `CreateMassProperty2`、`CreateMeasure`、`Calculate`、`GetConfigurationNames`、`GetSheetNames`、`GetViews`、`GetProperties`、`GetSheetFormatName`、`GetDimensionCount`、`IsModelLoaded`、`GetReferencedModelName`、`GetWhatsWrongCount` |
> | 帶 byref 參數的呼叫不能用 late-binding 傳 `None` | `SelectByID2` 的 `Callout`、`ActivateDoc3` 的 `errors` 必須包成 `VARIANT` |
> | `VT_PTR` 參數完全無法封送 | `Component2::GetBox`／`IGetBox`／`GetVisibleBox` 全部失敗，改用零參數的 `Body2::GetBodyBox` |
> | 回傳 `None` 不代表失敗 | `CustomPropertyManager::Get2` 回傳 `None`，結果其實回填在 byref 變數裡 |
> | 量測只對**作用中文件**有效 | 非作用中時 `IMeasure::Calculate` 一律回 `False`，需先 `ActivateDoc3` |
> | SW 用 `-1` 當「不適用」哨兵值 | `IMeasure` 未用到的欄位都是 `-1`，已由 `query_common.measure_value()` 轉成 `None` |
>
> 已知限制：`IComponent2::GetBox` 無法使用，因此全輕量化的組合件量不到包圍盒，
> `get_bounding_box` 會回傳 `note` 說明原因而非報錯。

**驗收**：對一個真實零件/組立/工程圖各跑一次，輸出需與 SW 介面上「質量屬性」「量測」的數字一致（誤差 < 0.1%）。

**為什麼是第一批**：每個工具只包 1~3 個 COM 呼叫、不修改任何檔案、可用 mock 測到 90% 覆蓋率，而且這 6 個工具組合起來就能讓 AI 回答「這個零件多重、多大、BOM 屬性對不對、圖畫完了沒」。

---

## Tier 2 — 工程圖補完（沿用既有 `annotation.py` 架構）

**目標：讓一張工程圖「能交付」。** 直接擴充現有模組，不需新的架構概念。

| 順序 | 新工具 | 主要 COM | 工作量 |
|---|---|---|---|
| 2.1 | `set_sheet_properties`（圖頁比例/大小/標題欄/修訂表） | `ISheet::SetScale`、`SetSize`、`InsertTitleBlock`、`InsertRevisionTable2`、`SetProperties2` | 1.5 天 |
| 2.2 | `add_center_lines_and_marks` | `DrawingDoc::InsertCenterLine2`、`InsertCenterMark3`、`AutoInsertCenterMarks2` | 1.5 天 |
| 2.3 | `add_hole_callouts` | `DrawingDoc::AddHoleCallout2`、`IView::InsertHoleTable3` | 1.5 天 |
| 2.4 | `add_datum_and_gtol` | `NewGtol`/`CreateGtol`、`InsertDatumTag`、`InsertDatumTargetSymbol3` | 2 天 |
| 2.5 | `add_surface_finish` / `add_weld_symbol` | `InsertSurfaceFinishSymbol`、`InsertWeldSymbol` | 1 天 |
| 2.6 | `insert_auxiliary_view`、`insert_break_view`、`crop_view`、`insert_break_out_section` | `CreateAuxiliaryViewAt2`、`BreakView`+`BreakLineZigZagCut`、`View::Crop2`、`CreateBreakOutSection` | 3 天 |
| 2.7 | `add_revision_symbol` / `add_note` / `add_multi_jog_leader` | `InsertRevisionSymbol`、`InsertNewNote2`、`InsertMultiJogLeader3` | 2 天 |
| 2.8 | `export_table`（BOM/孔表→Excel/PDF/TXT） | `BomTableAnnotation::SaveAsExcel`、`ITableAnnotation::SaveAsExcel`/`SaveAsPDF`/`SaveAsText2` | 1.5 天 |
| 2.9 | `sort_bom_table` | `BomTableAnnotation::Sort`、`GetBomTableSortData`、`ApplySavedSortScheme` | 1 天 |
| 2.10 | `add_stacked_balloon` / `edit_balloon_properties` | `InsertStackedBalloon2`、`CreateStackedBalloonOptions`、`EditBalloonProperties2` | 1.5 天 |

**先後邏輯**：2.1 先做（它決定後面的標註擺在哪個圖頁），2.2~2.5 是同類「標註類」，2.6 是「視圖類」（要用 1.4 的視圖清單定位），2.8~2.10 是「表格類」——表格類收尾是因為它會牽動 `insert_bom_table` 的回傳格式。

### Tier 2 實作狀態（已完成）

全部 2.1~2.10 已實作並註冊，共 22 個新 tool，分佈在 6 個模組：

| 模組 | Tools |
|---|---|
| `src/tools/sheet_ops.py` | `set_sheet_properties` |
| `src/tools/symbols.py` | `add_center_lines_and_marks`、`add_datum_and_gtol`、`add_surface_finish`、`add_weld_symbol` |
| `src/tools/notes.py` | `add_hole_callouts`、`insert_hole_table`、`add_revision_symbol`、`add_note`、`add_multi_jog_leader` |
| `src/tools/table_ops.py` | `list_tables`、`insert_general_table`、`export_table`、`sort_bom_table` |
| `src/tools/views_extra.py` | `list_views_detail`、`create_auxiliary_view`、`create_break_view`、`crop_view`、`create_break_out_section` |
| `src/tools/balloons.py` | `list_balloons`、`add_stacked_balloon`、`edit_balloon_properties` |

**late-binding 陷阱（實測 SW 2024 SP05，新工具必看）**

| 現象 | 正確做法 |
|---|---|
| `IDrawingDoc::GetCurrentSheet` 回 `None` | 一律走 `doc.GetSheetNames` + `doc.Sheet(name)` |
| `ISheet::GetName` 在 SW 2024 是**屬性**（字串） | 用 `safe_get_or_call()`，屬性／方法兩種都試 |
| `ISheet::Name` 讀不到 | 不要用；改用 `GetName` |
| `ISheet::GetProperties` 前兩碼不是寬高 | 尺寸用 `ISheet::GetSize`，末兩碼才是寬高 |
| `sheet.GetViews` 是快照 | 建立／刪除視圖後重新 `Sheet(name)` |
| 插入式 API 成功卻回 `None` | 用對應 `Get*Count` 的前後差值判定，不看回傳值 |
| `IView::GetEdges` 是屬性 | 先 `safe_get`，不要直接 `safe_call` |
| `safe_get` 把方法當值讀到 → 是 bound method | `to_list()` 已擋掉不可迭代的 callable |
| `CreateStackedBalloonOptions` / `INewGtol` / `IAnnotation::GetSpecificAnnotation` 在 late binding 下找不到 | 走退化路徑並在 `warnings` 誠實回報 |
| `IView::GetNotes` 對模型視圖回 0 | 氣球／註記無法在新 session 列舉，`list_balloons` 會附警告 |

**完成狀態（2026-11-29，SW 2024 SP05 真機 10/10）**：原先因 late-binding
不可用的功能已改走 `sw_binding.py` early-binding，並修正實際 typelib 簽章：

- `crop_view`：建立封閉工程圖草圖後呼叫 `IView::Crop2`。
- `create_break_out_section`：建立並選取封閉輪廓後建立局部剖視。
- `add_revision_symbol`：修訂表先用正確簽章建立，並可加入第一個修訂版次。
- `add_multi_jog_leader`：用 `IMathPoint` + 原始 IDispatch VARIANT 陣列。
- 中心記號／連接線：`AutoInsertCenterMarks2` + linear connection。
- GTOL、表面粗糙度、熔接符號與定位註記皆使用 SW 2024 正確簽章。
- 堆疊氣球 enum 與 options 已按 `SolidWorks.Interop.swconst` 修正。

驗證腳本：`python -X utf8 tools/tier2_verify.py`。

---

## Tier 3 — 寫入類：建模與組裝（風險遞增）

**目標：從「讀圖」變成「畫圖」。這是最大的缺口，但也是風險與工時最高的部分，所以放第三。**

| # | 新工具 | 主要 COM | 工作量 |
|---|---|---|---|
| 3.1 | `create_part_and_sketch` | `SldWorks::NewPart`、`IModelDoc2::SketchManager`、`SketchManager::InsertSketch`、`CreateCenterRectangle`/`CreateLine`/`CreateCircleByRadius`/`Create3PointArc`/`CreateCenterLine` | 5 天 |
| 3.2 | `sketch_modify` | `SketchTrim`、`SketchOffset2`、`SketchUseEdge3`、`CreateFillet`、`CreateChamfer`、`FullyDefineSketch` | 4 天 |
| 3.3 | `extrude` / `revolve` / `cut` | `FeatureManager::FeatureExtrusion3`、`FeatureRevolve2`、`FeatureCut4` + `EditRebuild3` | 6 天 |
| 3.4 | `fillet` / `chamfer` / `shell` | `FeatureFillet3`、`InsertFeatureChamfer`、`FeatureBossThicken` | 4 天 |
| 3.5 | `pattern_and_mirror` | `FeatureLinearPattern5`、`FeatureCircularPattern5`、`InsertMirrorFeature2` | 3 天 |
| 3.6 | `reference_geometry` | `InsertRefPlane`、`CreateCoordinateSystem`、`InsertReferencePoint` | 3 天 |
| 3.7 | `assembly_add_components` / `assembly_add_mate` | `AddComponent5`、`AddMate5`、`AddDistanceMate`、`FixComponent` | 6 天 |
| 3.8 | `assembly_interference_check` | `ToolsCheckInterference2`、`ClearanceVerificationManager` | 3 天 |
| 3.9 | `assembly_exploded_view` | `CreateExplodedView`、`ShowExploded2`、`EditExplodeParameters` | 3 天 |

**必須的防護（寫入類上線前）**：
- 一律「另存新檔」再改，或先備份；不在使用者的原始檔上直接操作。
- 每個工具回傳 `$warnings`／`GetWhatsWrong` 摘要，失敗時還原（`SetApiUndoObject` 或關檔不存）。
- 需要 T0-1 的長逾時（建模可到 120s）。

### Tier 3 實作狀態（已完成）

3.1~3.9 全部實作並註冊；2026-11-29 補上原設計遺漏的 3.2 草圖修改六個 tools，
以及可精確還原 transform 的 `restore_explode_demo`。Tier 3 現有 40 個 tools。
加入 Tier 4 與 MCP-only 文件生命週期後，現行 Tool 總數為 **100**。共用模組為 `src/sw_binding.py`（早期繫結層）與
`src/tools/model_common.py`（建模共用）。

| 模組 | Tools |
|---|---|
| `src/tools/sketch_ops.py` | `model_sketch`、`create_sketch`、`finish_sketch`、`list_sketches`、`trim_sketch`、`offset_sketch`、`sketch_fillet`、`sketch_chamfer`、`convert_sketch_entities`、`fully_define_sketch` |
| `src/tools/feature_ops.py` | `extrude`、`revolve`、`cut_extrude`、`list_model_features` |
| `src/tools/modify_ops.py` | `add_fillet`、`add_chamfer`、`add_shell`、`list_model_edges`、`list_model_faces` |
| `src/tools/pattern_ops.py` | `linear_pattern`、`circular_pattern`、`mirror_features` |
| `src/tools/refgeom_ops.py` | `insert_ref_plane_offset`、`insert_ref_plane_angle`、`insert_ref_plane`、`insert_axis`、`insert_ref_point`、`insert_coordinate_system`、`list_reference_geometry` |
| `src/tools/assembly_ops.py` | `add_component`、`insert_components`、`fix_components`、`add_mate`、`create_exploded_view`、`show_exploded_view`、`list_explode_steps`、`explode_demo_by_transform`、`restore_explode_demo` |
| `src/tools/interference_ops.py` | `check_interference`、`check_interference_between` |

**真機驗證**：`python -X utf8 tools/tier3_verify.py` 共 20 項，
在 SW 2024 SP05 全數通過，包含 Tier 3.2 草圖修改、同時開啟多文件時的
`ActivateDoc3` 切換，以及爆炸 transform 的保存與精確還原。設計與實作記錄見
`docs/plans/2026-11-27-tier3-modeling-design.md` 與 `...-impl.md`。

**建模類陷阱（實測 SW 2024 SP05，新工具必看）**

| 現象 | 正確做法 |
|---|---|
| `gencache.EnsureDispatch` 必定失敗 | 直接載入 gen_py 模組 + `QueryInterface`（見 `sw_binding.py`） |
| `IFeatureManager::FeatureCut4` 回 `None` 且不建特徵 | 第一個參數 `Sd` **必須 `False`** |
| `IModelDoc2::InsertFeatureShell` 回 `None` | 成功時就是 `None`，用特徵數前後差判定 |
| `ISketchManager::InsertSketch(True)` 回 `None` | 用 `ActiveSketch` 屬性判定 |
| `IFeatureManager::FeatureFillet3`（14 參數）無效 | 改用 `IModelDoc2::FeatureFillet3`（9 參數，回錯誤碼 `1`=成功） |
| `InsertFeatureChamfer` 在 `IModelDoc2` 找不到 | 它只掛在 `IFeatureManager` |
| `IEdge` 沒有 `GetBox` | 走頂點 → `GetCurveParams()` 兩段退路 |
| `IAssemblyDoc::AddComponent5` 靜默回 `None` | 零件必須已開啟，先 `open_document_by_path` |
| `ToolsCheckInterference2` 拋「記憶體已鎖定」 | `LpComponents` 要用 `VARIANT(VT_ARRAY\|VT_DISPATCH, ...)` |

**環境限制（工具會安全快速失敗 + 明確警告）**：`linear_pattern` 與
`circular_pattern` 的 legacy API 經 COM 自動化不建特徵；另於 2026-11-29
真機試過 `CreateDefinition(swFmLPattern) + CreateFeature`，會讓 SolidWorks
停止回應並使後續 COM 全部逾時，因此該 fallback 已移除且禁止重試。
需要重複幾何請用 `mirror_features` 或逐一建立特徵。

爆炸視圖仍只能建立空的「爆炸視圖1」；逐階 API 全部失敗。替代方案
`explode_demo_by_transform` 會回傳原始 4×4 矩陣，並由
`restore_explode_demo` 精確還原。

> ⚠ **絕對不要呼叫 `IConfiguration::DeleteExplodeStep`**，實測會讓 SolidWorks 卡死超過 5 分鐘。

---

## Tier 4 — 輸出與資料整合（最後）

| # | 工具 | COM | 工作量 |
|---|---|---|---|
| 4.1 | `export_to_format`（STEP/IGES/DXF/DWG/STL/Parasolid） | `Extension::SaveAs3` + `GetExportFileData`（已具備 SaveAs3，成本低） | 1.5 天 |
| 4.2 | `print_drawing` | `ModelDocExtension::PrintOut4`、`IPrintSpecification` | 2 天 |
| 4.3 | `batch_export` | 逐檔 `resolve_document` + 共用 export + 長逾時 | 3 天 |
| 4.4 | `pack_and_go` | `Extension::GetPackAndGo`、`SavePackAndGo` | 2 天 |
| 4.5 | `check_external_references` | `GetDocumentDependencies2`（唯讀） | 2 天 |

### Tier 4 實作狀態（已完成，2026-11-29）

新增 `src/tools/tier4_ops.py` 並註冊 5 個 tools；加上 Tier 0 文件生命週期後，
現行 Tool 總數 **100**：

| Tool | 實作與防護 |
|---|---|
| `export_to_format` | STEP/IGES/DXF/DWG/STL/Parasolid；SaveAs3 → SaveAs2 fallback；驗證實際檔案 |
| `print_drawing` | `PrintOut4` + `IPrintSpecification`；預設只輸出檔案，實體列印需明確授權 |
| `batch_export` | STA worker 內逐檔開啟／匯出／關閉；不使用 3DEXPERIENCE `RunBatchSaveProcess` |
| `pack_and_go` | 原生 API 優先；本機 COM 拒絕時退回文件相依檔安全複製 |
| `check_external_references` | `GetDocumentDependencies2` 列出一般文件相依與 broken 狀態；不斷開參考 |

**真機驗證**：`python -X utf8 tools/tier4_verify.py` 共 10 項全數通過：
STEP、IGES、STL、Parasolid、DXF、DWG、2-file batch STEP、Pack and Go、
2 個組立件相依參考，以及 FILE: port `.prn`。合計 working set 峰值 667.5 MB。

**設計修正**：原規劃的 `ISldWorks::RunBatchSaveProcess` 是 3DEXPERIENCE Batch
Save，不是一般格式批次匯出，故改為工具內逐檔流程。原生 `GetPackAndGo` 在此
SW 2024 COM server 拒絕 0 參數呼叫，fallback 僅支援 flatten 且禁止 prefix/suffix，
避免改名破壞參考。

---

## 一句話總結

**先補「取得文件物件 + 長逾時」（Tier 0）→ 再補 6 個唯讀查詢工具（Tier 1）→ 補交付級工程圖標註（Tier 2）→ 才碰建模與組裝（Tier 3）→ 最後做批次匯出（Tier 4）。**

Tier 0 + 1 約 6~7 個工作天、共 6 個新工具，就能把 MCP 從「出圖工具」升級為「可查詢、可驗證的 SolidWorks 助手」——這是投報率最高的一段，建議先做完再決定要不要往 Tier 3 走。
