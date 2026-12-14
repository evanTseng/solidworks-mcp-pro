# 錯誤對照與已知限制

## 連線與 server

| 症狀 / 訊息 | 原因 | 處理 |
|---|---|---|
| 每個工具都 30 秒逾時 | server 沒連上 SolidWorks | 請使用者看 server log；常見是權限不一致（下一列） |
| `-2147024156` / 要求的操作需要提升權限 | SolidWorks 以系統管理員執行、server 沒有（或相反） | 請使用者讓兩者同權限，取消 `SLDWORKS.exe`「以系統管理員身分執行」 |
| 連不到 MCP endpoint | server 綁 `127.0.0.1`，client 在別台 | 請使用者在 `.env` 設 `SW_MCP_HOST` 為 LAN IP；不要建議 `0.0.0.0` 或對外開放 |
| 「SolidWorks 仍在處理上一個操作」 | 上一個逾時的呼叫還在跑 | 等待後用唯讀工具確認；超過 `SW_MCP_STUCK_TIMEOUT`（預設 300 秒）server 會重建連線 |
| 呼叫失敗後 SolidWorks 被重開 | server 偵測到斷線並自動重連 | 失敗的那一步**不會**自動重做；先 `list_open_documents` 看狀態，文件可能要重開 |

## 文件

| 症狀 | 處理 |
|---|---|
| 「目前沒有開啟的 Drawing 文件」/「目前的文件不是 Drawing（type=1/2）」 | 作用中文件被切走。`open_document(<工程圖路徑>)` 切回；新工程圖沒存過就無法切回，要重建 |
| 寫入跑到錯的文件 | 多文件同時開啟。改用有 `file_path` 的工具並明確傳路徑；核心出圖工具前先 `open_document` 工程圖 |
| `close_document` 逾時，接著 SolidWorks 結束 | 實測發生在關閉有未存變更的工程圖時。之後第一次呼叫會重新啟動 SolidWorks（約 10 秒），所有未存的文件都遺失。關閉前先存檔或請使用者手動關閉 |
| `get_feature_tree` 找不到文件 | `doc_name` 區分大小寫，用 `list_open_documents` 的標題 |
| 開檔錯誤碼 65536 / 參考斷開 | 零件或組立件被複製到別的資料夾，參考檔找不到。用 `check_external_references` 列出缺檔 |
| `create_drawing` 失敗「未設定圖框模板」 | 傳 `template_path`（`.drwdot` 的主機路徑），或請使用者設定 `SW_MCP_TEMPLATE` |
| `create_part` 失敗、目標已存在 | 問使用者要覆寫還是換名，不要自行 `overwrite=true` |

## 工程圖

| 症狀 | 處理 |
|---|---|
| `insert_standard_views` 回 `count=0` | 英文版 SolidWorks 不認得中文視角名稱。改用 `insert_standard_views_aligned` 或 `insert_custom_view(orientation=...)` |
| `insert_model_dimensions` 插入 0 個 | 零件沒有參數化尺寸（匯入幾何、STEP）。改用 `auto_add_reference_dimensions` 或 `probe_drawing_edges` + `add_dimension` |
| `add_dimension`「找不到距離 (...) 在 2mm 內的邊線」 | 傳的 x/y 不是 probe 回傳的 `midpoint`，或視圖已變更。重新 `probe_drawing_edges` |
| `add_dimension`「diameter 尺寸需要 circle 邊線」 | 選到圓弧或直線。直徑用 `type="circle"`、半徑用 `type="arc"` |
| 「找不到視圖」 | 視圖名稱錯。用 `list_sheets_and_views` 取實際名稱 |
| 中心記號沒出現 | 視圖沒有圓形孔邊；中心連接線需要同視圖 2 個以上孔 |
| 修訂符號沒出現 | 先 `set_sheet_properties(revision_table=true, revision_value="A")` |
| 孔表沒建立 | 同視圖已有孔標註。孔表要在 `add_hole_callouts` 之前 |
| 基準標籤沒插入 | 該視圖已有很多尺寸/符號。在乾淨視圖先做 `add_datum_and_gtol` |
| `add_hole_callouts` 只建 1 個 | 已知行為，其餘候選會出現在 warnings，回報給使用者 |
| `list_balloons` 是空的 | 部分視圖不回報註記，看 warnings；空清單不代表沒有氣球 |
| `crop_view` / `create_break_out_section` 失敗 | 視圖名稱錯、輪廓點少於 3 個，或座標用了 mm（這兩個是**公尺**）。省略 `profile_points` 讓工具自動內縮 |
| `create_break_view` 沒效果 | 位置要是圖紙絕對**公尺**且在視圖外框內 |
| `create_auxiliary_view` 失敗 | `edge_count` 要大於 1 |
| 截圖只有背景 | 模型沒有實體（空零件）。先確認 `list_model_features` 有實體特徵 |
| `export_table` / `sort_bom_table` 找不到表格 | 只能處理本 server 這次執行期間插入的表格（記錄在記憶體中，server 重啟後消失）。重新插入表格再匯出 |

## 建模

| 症狀 | 處理 |
|---|---|
| 特徵建立失敗但草圖看起來正常 | 確認：作用中文件正確、草圖已 `finish_sketch`、深度/半徑為正數 |
| `cut_extrude` 沒切到東西 | 草圖平面在實體外，方向朝外。試 `reverse=true`，或在實體表面的偏移基準面上畫草圖 |
| `add_fillet` / `add_chamfer` 選錯邊或失敗 | 邊索引過期。**當下**重新 `list_model_edges`；`edge_filter` 的 `count` 是層數 |
| `revolve` 失敗 | 草圖沒有中心線，或輪廓碰到/跨越中心線、沒封閉 |
| `linear_pattern` / `circular_pattern` 回 `created=false` | SW 2024 COM 限制，**不要重試**。用 `mirror_features` 或在一張草圖內畫出所有實例 |
| `trim_sketch` 回 False 但看起來有修剪 | 成功時 API 也可能回 False，以回傳的長度變化判斷 |
| `sketch_chamfer` 結果不是等距 | 預設是距離-角度；等距傳 `chamfer_type=2` |

## 組立件

| 症狀 | 處理 |
|---|---|
| `add_mate` 回錯誤碼 | 參考面不相容（例如同心配合選到平面）。換面索引；`references` 必須剛好 2 個 |
| 元件一直移動、配合不穩 | 第一個元件先 `fix_components` 固定 |
| `create_exploded_view` 沒有步驟 | COM 限制，無法新增爆炸步驟。用 `explode_demo_by_transform` 做示意 |
| 爆炸示意後位置回不去 | 用 `explode_demo_by_transform` 回傳的 `components` 呼叫 `restore_explode_demo`；沒保存就只能關閉不存檔 |

## 輸出

| 症狀 | 處理 |
|---|---|
| 匯出被拒絕、目標已存在 | 預設不覆寫。問使用者後再 `overwrite=true`，或換檔名 |
| 匯出回報成功但沒有檔案 | 工具會視為失敗。檢查輸出資料夾權限、格式與文件類型是否相容（DXF/DWG 用工程圖或零件） |
| `pack_and_go` 失敗 | fallback 模式要 `flatten=true`、prefix/suffix 空白、相依檔不能同名 |
| 列印沒產生檔案 | 印表機要支援 FILE: port，輸出資料夾要可寫 |

## 絕對不要做

- 平行呼叫多個 SolidWorks 工具。
- 逾時後立刻重送同一個寫入。
- 未經同意存檔、覆寫輸出、實體列印、關閉有未存變更的文件。
- 重複嘗試已知做不到的功能（陣列、爆炸步驟）。
- 建議把 server 綁 `0.0.0.0` 或對網際網路開放（server 沒有認證）。
