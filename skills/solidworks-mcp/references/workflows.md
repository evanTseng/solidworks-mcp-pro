# 工作流程範本

每個流程都照「查 → 寫 → 讀回驗證」。路徑一律是 SolidWorks 主機上的絕對路徑。
範例路徑 `C:\jobs\...` 請換成使用者給的實際路徑。

---

## A. 零件 → 2D 工程圖（第一角法、A3、尺寸、PDF）

1. `list_open_documents` 確認連線。
2. `get_document_info(file_path="C:\jobs\bracket.sldprt")`
   - 有錯誤特徵或需要重建：先告訴使用者，問要不要繼續。
3. `get_bounding_box(file_path=...)` 取得外形（公尺 → 換成 mm），用來選紙張與比例。
4. `create_drawing(paper_size="A3")`（沒設定 `SW_MCP_TEMPLATE` 時要給 `template_path`）。
   - 從這一步起不要開其他文件，避免作用中文件被切走。
   - 接著 `list_sheets_and_views()`，確認 `size.width/height` 是使用者要的紙張
     （A3 = 0.42 × 0.297 m）。不符代表 server 是舊版，告訴使用者。
5. 插入視圖，二選一：
   - 一般情況：`insert_standard_views_aligned(source_doc="C:\jobs\bracket.sldprt")`（自動比例）
   - 需要等角視圖，或之後要做剖面/局部放大（需要知道視圖位置）：
     `insert_standard_views(source_doc=..., views=["front","top","right","isometric"], paper_size="A3")`
     並記下回傳的 `views[].position`（圖紙 mm）。要指定比例就加 `scale=2`（= 1:2），讀回傳的 `views[].scale`。
   - 要統一改比例：`set_sheet_properties(scale_num=1, scale_den=2)`，沒有自訂比例的視圖會跟著圖頁比例。
6. `list_sheets_and_views()` 取得實際視圖名稱（如 `工程視圖1`）與比例，確認視圖數量。
7. 尺寸：
   1. `insert_model_dimensions()`（全部視圖）。
   2. `list_sheets_and_views()` 看各視圖 `dimension_count`。
   3. 數量明顯不足（例如用 `model_sketch` 建的零件每個視圖只有 1 個）或全部是 0：
      `auto_add_reference_dimensions(phase="all")`，讀回 `dims_added`。
   4. 用 `get_bounding_box` 核對外形尺寸（有圓角時 auto 可能量到切線）。
   5. 還缺特定尺寸：`probe_drawing_edges(view_name)` → `add_dimension(...)`，見下方範例。
      孔徑通常在上視圖，不在前視圖；先 probe 每個視圖找 `type="circle"`。
8. `add_center_lines_and_marks()`。
9. 需要時再加剖面、局部放大（見 D 節的座標估算）。
10. `capture_drawing(resolution="high")` 看圖：視圖是否超出圖框、尺寸是否重疊、是否缺尺寸。
11. 問使用者後存檔與輸出：
    - `save_drawing(file_path="C:\jobs\bracket.slddrw")`
    - `save_as_pdf(output_path="C:\jobs\out\bracket.pdf")`

### add_dimension 範例（2026-12-14 實測資料）

上視圖 `probe_drawing_edges(view_name="工程視圖2")` 回傳（節錄）。注意 4 個孔只有兩種座標，
因為座標是模型 X/Y 投影，上視圖的前後排孔重疊在 y=0：

```json
{"views":[{"view":"工程視圖2","edges":[
  {"index":0,"type":"arc","midpoint":{"x":-47.0,"y":0.0},"radius_mm":3.0},
  {"index":6,"type":"circle","midpoint":{"x":-40.0,"y":0.0},"radius_mm":4.0},
  {"index":7,"type":"circle","midpoint":{"x":40.0,"y":0.0},"radius_mm":4.0},
  {"index":8,"type":"circle","midpoint":{"x":-40.0,"y":0.0},"radius_mm":4.0}
]}]}
```

- 孔直徑（只要 edge1，類型必須是 circle）：
  `add_dimension(view_name="工程視圖2", edge1={"index":6,"x":-40.0,"y":0.0}, dimension_type="diameter")`
- 圓角半徑（類型必須是 arc）：
  `add_dimension(view_name="工程視圖2", edge1={"index":0,"x":-47.0,"y":0.0}, dimension_type="radius")`
- 兩條平行線距離：`edge1`、`edge2` 都給 `type="line"` 的邊，`dimension_type="linear"`。

實測預設文字位置可能落在視圖很遠處，加完一定截圖。`auto_add_reference_dimensions` 已經標過的孔徑不要重複加。

### 比例選擇

A3 可用區約 380×250 mm（扣圖框與標題欄）。外形 L(X)、H(Y)、D(Z) 單位 mm，第一角三視圖需要：

- 寬：`(L + D) / 比例分母 + 60` ≤ 380
- 高：`(H + D) / 比例分母 + 60` ≤ 250

從標準比例 1:1、1:2、1:5、1:10、1:20 中挑**最小**而能放下的分母；零件很小時用 2:1。
插入時給 `scale`，或插入後用 `set_sheet_properties(scale_num=..., scale_den=...)` 設圖頁比例（只影響沒有自訂比例的視圖）。
設定後 `list_sheets_and_views` 確認每個視圖的 `scale.ratio`，再 `capture_drawing` 看版面。

---

## B. 組立件工程圖（視圖 + 氣球 + BOM）

1. `list_open_documents`；`get_feature_tree(doc_name=...)` 或 `get_document_info` 確認組立件正常。
2. `create_drawing(paper_size="A3")`。
3. `insert_standard_views(source_doc="C:\jobs\machine.sldasm", views=["front","top","right","isometric"])`
   （或 `insert_custom_view(source_doc=..., orientation={"x":-30,"y":45,"z":0}, position={"x":320,"y":90})` 做等角視圖）。
4. `list_sheets_and_views()` 找出等角視圖名稱。
5. `insert_balloon(view_name=<等角視圖>, auto_layout=true)`；讀回傳的 `balloons` 與 `warnings`。
   實測回「退化路徑」warning，`component` / `item_number` 為空，但氣球有建立。
6. `insert_bom_table(view_name=<同一視圖>, x=..., y=...)`（mm）。
   實測 `x=300, y=280` 成功建立 3 列（表頭 + 2 個零件）的 BOM，再 `capture_drawing` 調整位置。
7. `list_tables()` → 需要時 `sort_bom_table(table_index=..., column_index=0)`。
8. `capture_drawing` 檢查 → 問使用者後存檔／輸出 PDF。

---

## C. 從零建模一個零件（例：100×60×10 板，四角 Ø8 通孔，外緣 R3）

以下步驟 2026-12-14 實測全部成功。

1. `create_part(output_path="C:\jobs\plate.sldprt")`（已存在時先問，不要直接 `overwrite=true`）。
2. 底板：
   `model_sketch(file_path=P, plane="top", rectangles=[[-50,-30,50,30]], finish=true)`
   → `extrude(file_path=P, depth=10)`，讀回 `created=true`、`body_count_after=1`。
   - 上基準面伸長方向是 **+Y**：bounding box 為 X −0.05~0.05、Y 0~0.01、Z −0.03~0.03（公尺）。
3. 孔：
   `model_sketch(file_path=P, plane="top", circles=[[-40,-20,4],[40,-20,4],[-40,20,4],[40,20,4]])`
   → `cut_extrude(file_path=P, through_all=true)`。
   - 實體數不會變（還是 1），`list_model_edges` 也不列出孔的圓邊。
     用 `get_mass_properties` 確認體積：6.0e-5 → 5.7989e-5 m³（少 4 × π × 4² × 10 mm³）。
   - 若體積沒變，試 `reverse=true`，或在頂面的偏移基準面上畫草圖：
     `insert_ref_plane_offset(base_plane="top", distance=10)` → `list_reference_geometry` 取名稱。
4. 外緣圓角：`list_model_edges(file_path=P)`，挑 `size` 只有 Y 分量（長 0.01）的 4 條垂直角邊，
   實測是 index 0–3 → `add_fillet(file_path=P, radius=3, edge_indexes=[0,1,2,3])`。
   索引要以當下查到的為準，不要直接沿用這組數字。
5. 驗證：`get_bounding_box`；`get_mass_properties`；
   `capture_view(doc_name=P, views=["isometric"])`（`doc_name` 要傳完整路徑）。
6. 問使用者後 `save_document(file_path=P)`。

### 旋轉體（例：環，server 真機驗證過的寫法）

```
model_sketch(file_path=R, plane="front",
             centerlines=[[0,-20,0,20]],          # 垂直中心線，x = 0
             rectangles=[[10,-10,20,10]],         # 輪廓在中心線右側，不碰軸
             finish=true)
revolve(file_path=R, angle=360)                   # 內徑 20、外徑 40、高 20 的環
```

輪廓必須封閉，且不能跨越中心線。輪廓一邊貼在中心線上（實心軸）的寫法沒有在這個 server 驗證過；
若 `created=false`，回報錯誤給使用者，不要反覆嘗試。

### 需要陣列時

`linear_pattern` / `circular_pattern` 不能用。改為：

- 對稱：`mirror_features(feature_names=["Cut-Extrude1"], plane="right")`
- 規則排列：在一張草圖裡畫出所有圓（自己算座標），一次 `cut_extrude`
- 環狀：用三角函數算每個孔中心 `[r·cosθ, r·sinθ, 半徑]`，放進同一個 `circles`

---

## D. 剖面圖與局部放大的座標估算

`section_line`、`center` 是**圖紙絕對座標（mm）**，但沒有工具直接回傳視圖外框。估算方式：

1. 用 `insert_standard_views` 插入，取得視圖中心 `position`（mm）與比例分母 `s`。
2. 從 `get_bounding_box` 取模型中心 `(cx, cy)`（公尺 → mm）。
3. 前視圖上模型點 `(X, Y)` 的圖紙座標 ≈ `position + ((X - cx) / s, (Y - cy) / s)`。
4. 剖面線要比零件外形再長一點，確保完整穿過：

   ```
   insert_section_view(parent_view="工程視圖1",
     section_line={"start":{"x":px-半寬-10,"y":py},"end":{"x":px+半寬+10,"y":py}},
     label="A")
   ```

5. 插入後 `capture_drawing` 確認位置；不對就用新的估算值重做（先問使用者是否要刪除錯的視圖，
   目前沒有刪除視圖的工具，要使用者在 UI 刪除或關閉不存檔重來）。

用 `insert_standard_views_aligned` 時沒有位置回傳，可從 `capture_drawing` 圖片估算：
圖紙座標 mm ≈ 像素座標 × 紙寬 mm / 圖片寬度 px（y 軸方向相反）。

---

## E. 組立件（加入元件、配合、干涉）

1. `create_assembly(output_path="C:\jobs\asm.sldasm")` 或 `open_document`。
2. `add_component(part_path="C:\jobs\base.sldprt", assembly_path=A, fix=true)`；
   其餘元件 `add_component(..., x=..., y=..., z=...)` 或 `insert_components(parts=[...])`。
   記下回傳的元件名稱（如 `base-1`、`pin-1`）。
3. 配合，一次一個。零件上 `list_model_faces` 的索引可以直接用在元件參考：
   - 實測成功：`add_mate(assembly_path=A, mate_type="concentric", references=["plate-1.face:6","pin-1.face:0"])`
     （plate 的 face 6 是孔的圓柱面，pin 的 face 0 是外圓柱面，都從零件的 `list_model_faces` 查到）
   - 平面貼合：`mate_type="coincident"`，兩邊都選 `planar=true` 的面。
   - 以 `mate_count_before/after` 判斷成功。成功時也會回 `error_status: 1`、`error_text: "未知錯誤"`，可忽略。
4. `read_assembly_mates(part_name="pin-1")` 確認配合類型與參考。
   只有同軸心時元件仍可沿軸移動（實測 pin 浮在板子上方），要定位還需要一個平面配合。
5. `check_interference(assembly_path=A, include_coincident=false)`。
6. 需要爆炸示意圖：
   - `explode_demo_by_transform(assembly_path=A, displacement=30, axis="z")` → **保存回傳 `components`**
   - `capture_view(...)` 截圖
   - `restore_explode_demo(transforms=<保存的 components>, assembly_path=A)`，再存檔或關閉

---

## F. 匯出與交付

- 單檔：`export_to_format(format="step", file_path="C:\jobs\plate.sldprt", output_dir="C:\jobs\out")`
- 多檔：`batch_export(file_paths=[...], output_dir="C:\jobs\out", format="step")`，讀回每檔結果
- 工程圖 DXF/DWG：`export_to_format(format="dxf", file_path="C:\jobs\plate.slddrw", output_dir=...)`
- 打包：先 `check_external_references(file_path=...)` 確認沒有缺檔，再
  `pack_and_go(file_path=..., destination="C:\jobs\package", flatten=true)`
- 輸出檔已存在時工具會拒絕；要覆寫先問使用者，再加 `overwrite=true`

---

## G. 只查資料（不改任何東西）

使用者只想知道質量、尺寸、屬性時，只用唯讀工具：

`get_document_info` → `get_custom_properties` → `get_mass_properties` → `get_bounding_box` → `measure`

回報時把公尺換成 mm、kg 保留合理位數，並註明來源組態。不要存檔。
