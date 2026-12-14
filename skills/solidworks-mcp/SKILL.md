---
name: solidworks-mcp
description: Drive SolidWorks 2024 through the solidworks-mcp-pro MCP server (100 tools) to create engineering drawings, dimensions, balloons, BOM, PDF, parts, sketches, features, assemblies, mates and STEP/IGES/DXF exports. Use whenever the user asks to 出工程圖、三視圖、標尺寸、氣球、BOM、剖面圖、局部放大、轉 PDF、建模、畫草圖、伸長、除料、圓角、組立、配合、干涉檢查、匯出 STEP，or mentions SolidWorks, .sldprt, .sldasm, .slddrw.
license: MIT
compatibility: Requires an MCP client connected to the solidworks-mcp-pro server (Streamable HTTP or stdio) on a Windows host running SolidWorks 2024. Works with any Agent Skills client, such as Claude Code, Codex, Gemini CLI, GitHub Copilot, Cursor and Kiro.
metadata:
  server: https://github.com/evanTseng/solidworks-mcp-pro
  tested-with: SolidWorks 2024 SP05
  version: "1.0"
---

# SolidWorks MCP 操作守則

這個 skill 讓你透過 `solidworks-mcp-pro` 的 MCP tools 穩定操作 SolidWorks。
SolidWorks COM 很容易「回報成功但其實沒做」或「做到別的文件上」，
所以每一步都要**先查、再寫、再讀回驗證**。

需要細節時再讀這些檔案（不要一開始全部載入）：

- `references/tool-catalog.md`：依類別整理的工具、單位、必要參數與地雷
- `references/workflows.md`：出圖、組立圖、建模、組立、匯出的完整步驟範本
- `references/troubleshooting.md`：錯誤訊息對照、已知限制與替代做法

## 0. 找到 SolidWorks 工具（不同 AI 工具的命名不同）

這份文件用的是工具的原始名稱（例如 `list_open_documents`）。各 client 會加上 MCP server 名稱當前綴，
例如 `mcp__solidworks__list_open_documents`、`solidworks.list_open_documents`、`solidworks/list_open_documents`。
在你的工具清單裡找**結尾相同**的那一個來呼叫。

- **找不到任何 SolidWorks 工具**：代表這個 client 還沒連上 MCP server。停下來告訴使用者，
  請他照 server README 的「Compatible MCP clients」設定 `http://<sw-host>:8080/mcp`，並確認 server 已啟動。
- **不要自己寫 pywin32 / COM / VBA 腳本去操作 SolidWorks** 來代替 MCP 工具。
  server 用單一 STA 執行緒管理 COM，另開程序操作同一個 SolidWorks 會互相干擾，也繞過所有讀回驗證。
- 截圖與輸出檔的路徑是 **SolidWorks 主機上的路徑**。client 在另一台電腦時可能讀不到；
  server 有設 `SW_MCP_SMB_CLIENT_PATH` 時回傳的會是共享資料夾路徑。讀不到圖就說明，不要假設畫面正常。

## 1. 開工前檢查（每個 session 第一件事）

1. 呼叫 `list_open_documents`。
   - 成功：記下每份文件的 `file_name` 與 `file_path`。
   - server 剛啟動或剛重連時，第一次呼叫可能要 10–40 秒（正在啟動 SolidWorks），屬正常。
   - 30 秒逾時或「要求的操作需要提升權限」：停下來告訴使用者，見
     `references/troubleshooting.md`，不要連續重試寫入工具。
2. 確認路徑：所有 `file_path` / `source_doc` / `output_path` 都是 **SolidWorks 主機上的
   Windows 絕對路徑**（例如 `C:\jobs\bracket.sldprt`），不是你這台 client 的路徑。
   不確定時問使用者，不要猜。
3. 若使用者有未存檔的文件開著，任何會關閉或覆寫文件的動作都要先問。
   實測：對有未存變更的工程圖呼叫 `close_document` 會逾時，接著 SolidWorks 程序結束，
   **所有未存的文件都會遺失**。關閉前先存檔，或請使用者在 UI 自行關閉。

## 2. 七條鐵則

### 2.1 一次一個寫入，依序呼叫

Server 只有一條 STA COM worker。**不要平行呼叫多個 SolidWorks 工具**，
等上一個回傳後再呼叫下一個。唯讀查詢也一樣依序。

任何一步失敗就**停下來**判斷，不要照原計畫繼續送後面的步驟。實測一次逾時之後，
後面 20 個呼叫全部回「SolidWorks 仍在處理上一個操作」，而且依賴前一步結果的參數都變成 `None`。

### 2.2 搞清楚「作用中文件」（最常見的失敗原因）

核心工程圖工具**沒有 file_path 參數，只操作 SolidWorks 目前的作用中文件（ActiveDoc）**：

`insert_standard_views`、`insert_standard_views_aligned`、`insert_section_view`、
`insert_detail_view`、`insert_custom_view`、`probe_drawing_edges`、`add_dimension`、
`auto_add_reference_dimensions`、`insert_model_dimensions`、`insert_balloon`、
`capture_drawing`、`save_as_pdf`、`save_drawing`

規則：

- 建立工程圖後，**不要在中途開其他零件**；開了就會切走作用中文件。
- 需要切回時用 `open_document(<工程圖路徑>)`（已開啟會沿用並啟用）。
  新建尚未存檔的工程圖沒有路徑，無法切回，所以要開別的文件前先 `save_drawing(file_path=...)`。
- 有 `file_path` 參數的工具（Tier 1–4 大部分）傳入路徑時會自動啟用該文件，**優先明確傳路徑**。

### 2.3 單位有三套，傳錯不會報錯只會放錯位置

| 範圍 | 單位 |
|---|---|
| 建模（草圖座標、深度、圓角、偏移、組立位置、`add_mate` 距離） | **mm** |
| 核心出圖：`insert_section_view`、`insert_detail_view`、`insert_custom_view` 的 position/center/radius、`insert_bom_table` x/y、`probe_drawing_edges` 回傳與 `add_dimension` 輸入 | **mm** |
| Tier 2 補完：`add_note`、`add_revision_symbol`、`insert_hole_table`、`insert_general_table`、`create_auxiliary_view`、`create_break_view`、`crop_view`、`create_break_out_section`、`add_multi_jog_leader` | **m（公尺）** |
| 查詢回傳：`get_bounding_box`、`get_mass_properties` | **m / kg / m³（SI）** |
| 角度 | 度 |

圖紙原點在左下角。A3 = 420×297 mm = 0.42×0.297 m。

比例參數也不一致：`insert_section_view` / `insert_custom_view` 的 `scale=5` 代表 **1:5**；
`insert_detail_view` 的 `scale=2` 代表 **2:1**。`insert_standard_views` 的 `scale=2` 也是 **1:2**。

### 2.4 不要相信「成功」，要讀回驗證

很多 SolidWorks API 成功時回 `None`、失敗時也可能回 `True`。判斷依據：

- 回傳 JSON 裡的 `created`、`count`、`*_before` / `*_after`、`warnings`。
  **`warnings` 不為空 = 可能只部分成功**，要讀內容並告訴使用者。
- 工程圖每完成一個階段就 `capture_drawing` 看一次，並用 `list_sheets_and_views`
  確認視圖與尺寸數量。
- 建模每個特徵後用 `list_model_features` 確認特徵存在，關鍵尺寸用 `get_bounding_box`
  （回傳公尺）核對，必要時 `capture_view` 看外形。

### 2.5 不要猜名稱，先查

- 視圖名稱是 SolidWorks 自動命名且會本地化（實測為 `工程視圖1`、`工程視圖2`…），
  插入視圖後一律用 `list_sheets_and_views` 取得實際名稱。哪個名稱是前視/上視要看
  `probe_drawing_edges` 或截圖判斷，不要假設順序。
- 基準面用別名 `front` / `top` / `right`（工具會對應「前基準面 / Front Plane」）。
  `create_sketch` 預設值是 `前基準面`，**請明確傳 `plane`**。
- 特徵、草圖、基準軸名稱用 `list_model_features`、`list_sketches`、
  `list_reference_geometry` 查。
- 組立件元件名稱（如 `plate_a-1`）用 `get_feature_tree` 或 `add_component` 的回傳值。

### 2.6 幾何索引每次拓撲變更後都會失效

- 建模：每建立一個特徵後，舊的 edge/face 索引全部作廢。
  要圓角、倒角、薄殼前，**當下**重新 `list_model_edges` / `list_model_faces`。
  - `list_model_edges` **不會列出整圓邊**（孔的圓邊）。孔要用 `list_model_faces`
    找 `planar=false` 的圓柱面；確認孔有切出來，用 `get_mass_properties` 的體積變化。
- 組立件：零件的 `list_model_faces` 索引可直接用在 `add_mate`，
  例如 `"plate-1.face:6"`（實測同軸心配合成功）。
- 工程圖：`add_dimension` 前先 `probe_drawing_edges(view_name)`，
  把回傳邊線的 `index` 與 `midpoint.x/y` **原樣**傳入 `edge1` / `edge2`。
  - `diameter` 需要 `type="circle"` 的邊；`radius` 需要 `type="arc"`；`angle` 需要兩條 `line`。
  - probe 的座標是模型 X/Y 的投影，不是圖紙座標。在上視圖中，前後排的孔座標會一樣，
    **靠 `index` 區分**。
  - 新增或刪除視圖後重新 probe。

### 2.7 存檔、覆寫、列印要使用者同意

- 寫入工具只改記憶體中的文件，**不會自動存檔**。
- 存檔前先問；優先另存到新路徑（`save_document(output_path=...)`、`save_drawing(file_path=...)`）。
- 匯出預設 `overwrite=false`，除非使用者明確要求不要改成 true。
- `print_drawing` 預設只輸出到檔案；`physical_print=true` 前要確認印表機、頁數、份數。
- 寫入失敗時，預設**不存檔**關閉受影響的文件（先問使用者是否要保留部分結果）。

## 3. 已知做不到的事（不要重試，直接用替代方案）

| 需求 | 狀況 | 替代方案 |
|---|---|---|
| `linear_pattern` / `circular_pattern` | SW 2024 COM 不建立特徵，回 `created=false` | `mirror_features`，或重複畫草圖＋建立特徵 |
| 真正的爆炸步驟 | `create_exploded_view` 只能建空的爆炸視圖 | `explode_demo_by_transform`，**保存回傳的 `components`**，結束前 `restore_explode_demo` |
| 英文版（非中文介面）SolidWorks 的 `insert_standard_views`、`insert_custom_view(view_name=...)` | 內部用中文視角名稱（`*前視`），可能回 `count=0` 或建立失敗 | 改用 `insert_standard_views_aligned`，或 `insert_custom_view(orientation={"x":..,"y":..,"z":..})` |
| `pack_and_go` 改名 | 走 fallback，不支援 prefix/suffix | `flatten=true`、prefix/suffix 留空 |
| 匯出既有工程圖裡的表格 | 只有本 server 插入的表格可 `export_table` | 用 `insert_general_table` / `insert_bom_table` 建立後再匯出 |

## 4. 實測行為（2026-12-14，SolidWorks 2024 SP5 中文版）

這些是工具回報成功、但結果和參數不符的情況。每次都要讀回檢查：

| 工具 | 實際結果 | 怎麼處理 |
|---|---|---|
| `create_drawing` / `set_sheet_properties` 的 `paper_size` | 2026-12-14 已修正（A3 = 420×297）。舊版 server 的 A3 會建成 A2 或設成 A4 | 建立或設定後仍用 `list_sheets_and_views` 看 `size.width/height`（公尺）。不符代表 server 沒更新，告訴使用者 |
| `paper_size="A4"` | 修正後為**橫放** 297×210；直放用 `"A4V"` | 依使用者需求選 |
| `insert_standard_views` / `insert_section_view` / `insert_custom_view` 的 `scale` | 2026-12-14 已修正，回傳每個視圖的 `scale`；設定失敗會列在 `warnings`。舊版 server 這個參數不生效 | 讀回傳的 `scale` 確認 |
| `set_sheet_properties(scale_num, scale_den)` | 只影響**沿用圖頁比例**的視圖；用 `scale` 參數設過比例的視圖保留自己的比例 | 想全部統一比例：插入視圖時不給 `scale`，之後只設圖頁比例 |
| `insert_standard_views_aligned` | 自動選比例（100 mm 的板子選 2:1） | 用 `list_sheets_and_views` 讀比例，需要時用 `set_sheet_properties` 改 |
| `insert_model_dimensions` | 用 `model_sketch` 建的零件只有伸長深度，每個視圖 1 個尺寸 | 接著跑 `auto_add_reference_dimensions`。若要完整模型尺寸，建模時在 `finish_sketch` 前呼叫 `fully_define_sketch`（未實測） |
| `auto_add_reference_dimensions` | 有圓角的零件，外形尺寸可能量到圓角切線（60 mm 的寬標成 57） | 用 `get_bounding_box` 核對每個外形尺寸，數值不符就告訴使用者 |
| `auto_add_reference_dimensions` + `add_dimension` | auto 已經標過孔徑，再用 `add_dimension` 會重複；預設文字位置可能落在視圖很遠處 | 先看 `dims_added` 再決定要不要補；補完後截圖確認 |
| 尺寸單位 | 匯入的模型尺寸顯示英吋（10 mm 顯示 `0.39`、R3 顯示 `R0.12`），參考尺寸顯示 mm；`add_dimension` 回傳的 `value_mm` 也是英吋值（Ø8 回 0.315） | 截圖檢查單位是否一致，不一致就告訴使用者（可能是範本的單位設定） |
| `insert_balloon` | 有建立氣球，但 `component` / `item_number` 為空，warning 為「退化路徑」；引線可能拉到截圖範圍外 | 回報 warning；用 BOM 的項次核對 |
| `add_mate` | 成功時也回 `error_status: 1`、`error_text: "未知錯誤"` | 以 `mate_count_before/after` 和 `created` 判斷 |
| `capture_drawing` | 回傳的是**目前視窗畫面**，不一定是整張圖紙；小圖也回路徑而不是內嵌圖片 | 用回傳 `path` 讀圖；看不到的部分不要假設正常 |
| `capture_view(doc_name=...)` | 傳檔名 `plate.SLDPRT` 會失敗（文件未開啟） | **傳完整路徑**，或省略使用作用中文件 |
| `model_sketch(plane="top")` + `extrude` | 伸長方向是 +Y（板厚在 Y 軸） | 選邊、選面時看 `get_bounding_box` 判斷軸向 |

## 5. 順序依賴（照順序做才會成功）

- 草圖：`create_sketch` → `model_sketch(..., finish=false)` → 修改工具 → `finish_sketch` →
  `extrude` / `revolve` / `cut_extrude`。草圖沒結束不能建特徵。
- `revolve`：草圖要有中心線（`centerlines`），輪廓封閉且不碰、不跨越中心線。
- `insert_hole_table` 必須在同一視圖的 `add_hole_callouts` **之前**。
- `add_revision_symbol` 之前先 `set_sheet_properties(revision_table=true, revision_value="A")`。
- `add_datum_and_gtol` 在乾淨視圖上最穩，排在加尺寸與其他符號之前。
- `sort_bom_table` / `export_table` 前先 `list_tables` 取得 `table_index`。
- `edit_balloon_properties` 前先 `list_balloons` 取得 `balloon_index`。
- `add_component` 會自動開啟、加入、關閉零件；不必先 `open_document`。

## 6. 容易用錯的參數

- `edge_filter` / `face_filter` 的 `count` 是「**中心值的層數**」，不是邊數。
  只給 axis/pick 不給 count 會選到全部。用 `list_model_edges` 的 `center` / `size` 判斷層，
  或直接傳 `edge_indexes`（實測：板子 4 條垂直角邊就是 `size` 只有 Y 方向的 4 條）。
- `add_fillet` 一次只能一個半徑；不同半徑分次呼叫，而且每次之前重新查邊。
- `sketch_chamfer` 預設 `chamfer_type=0` 是「距離-角度」；等距倒角傳 `chamfer_type=2`。
- `model_sketch` 座標是草圖平面上的 2D mm 座標；`circles` 是 `[cx, cy, r]`（半徑不是直徑）。
- `add_mate` 的 `references` 一定**剛好 2 個**：`"front"`、`"plate_a-1"`、`"plate_a-1.face:0"`。
- `get_feature_tree(doc_name)` 可用檔名（`plate.SLDPRT`）；`capture_view(doc_name)` 要用完整路徑。
- 依賴前一步回傳值的參數（元件名稱、視圖名稱）若是 `None`，不要送出，先回頭查原因。
- `create_drawing` 需要 `.drwdot` 範本：server 有設 `SW_MCP_TEMPLATE` 才能省略 `template_path`。
  新工程圖在 `save_drawing` 前沒有路徑，查詢工具回傳的 `file_path` 會是空字串。

## 7. 逾時與錯誤處理

1. 寫入工具逾時：**不要立刻重做**，操作可能其實還在跑或已完成。
2. 先呼叫唯讀工具（`list_open_documents`、`get_document_info`、`list_model_features`）
   確認目前狀態。
3. 回「SolidWorks 仍在處理上一個操作」：等待，不要送新的寫入。
4. 確認沒做成才重試一次；同一步失敗兩次就停下來，把錯誤原文與已完成的步驟回報給使用者。
5. 錯誤訊息對照見 `references/troubleshooting.md`。

## 8. 回報給使用者的格式

完成後簡短列出：

- 做了什麼（文件、視圖、特徵、輸出檔的**實際路徑**）
- 驗證結果（數量、尺寸、截圖）
- `warnings` 內容與未完成的項目
- 哪些變更**還沒存檔**
