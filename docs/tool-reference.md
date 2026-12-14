# SolidWorks MCP Tool Reference

_Generated from source on 2026-12-14; 100 tools._

> Do not edit signatures manually. Run `python tools/generate_tool_reference.py` after changing tools.

## Common conventions

- File paths are server-side Windows paths unless a tool says otherwise.
- Modeling distances are millimetres externally and converted to metres for COM.
- Drawing sheet coordinates are metres where explicitly documented.
- Tool handlers return a JSON string. Fields named `warnings` may contain partial-success details.
- All SolidWorks COM work runs on the single STA worker through `sw.execute(...)`.
- An explicit `file_path` activates that document before write operations.

## Index

| Tool | Group | Module |
|---|---|---|
| [`add_center_lines_and_marks`](#add-center-lines-and-marks) | Tier 2 — Drawing completion | `src/tools/symbols.py` |
| [`add_chamfer`](#add-chamfer) | Tier 3 — Modeling and assembly | `src/tools/modify_ops.py` |
| [`add_component`](#add-component) | Tier 3 — Modeling and assembly | `src/tools/assembly_ops.py` |
| [`add_datum_and_gtol`](#add-datum-and-gtol) | Tier 2 — Drawing completion | `src/tools/symbols.py` |
| [`add_dimension`](#add-dimension) | Core / Phase 1–3 | `src/tools/annotation.py` |
| [`add_fillet`](#add-fillet) | Tier 3 — Modeling and assembly | `src/tools/modify_ops.py` |
| [`add_hole_callouts`](#add-hole-callouts) | Tier 2 — Drawing completion | `src/tools/notes.py` |
| [`add_mate`](#add-mate) | Tier 3 — Modeling and assembly | `src/tools/assembly_ops.py` |
| [`add_multi_jog_leader`](#add-multi-jog-leader) | Tier 2 — Drawing completion | `src/tools/notes.py` |
| [`add_note`](#add-note) | Tier 2 — Drawing completion | `src/tools/notes.py` |
| [`add_revision_symbol`](#add-revision-symbol) | Tier 2 — Drawing completion | `src/tools/notes.py` |
| [`add_shell`](#add-shell) | Tier 3 — Modeling and assembly | `src/tools/modify_ops.py` |
| [`add_stacked_balloon`](#add-stacked-balloon) | Tier 2 — Drawing completion | `src/tools/balloons.py` |
| [`add_surface_finish`](#add-surface-finish) | Tier 2 — Drawing completion | `src/tools/symbols.py` |
| [`add_weld_symbol`](#add-weld-symbol) | Tier 2 — Drawing completion | `src/tools/symbols.py` |
| [`auto_add_reference_dimensions`](#auto-add-reference-dimensions) | Core / Phase 1–3 | `src/tools/annotation.py` |
| [`batch_export`](#batch-export) | Tier 4 — Output and integration | `src/tools/tier4_ops.py` |
| [`capture_drawing`](#capture-drawing) | Core / Phase 1–3 | `src/tools/export.py` |
| [`capture_view`](#capture-view) | Core / Phase 1–3 | `src/tools/export.py` |
| [`capture_view_oriented`](#capture-view-oriented) | Core / Phase 1–3 | `src/tools/export.py` |
| [`check_external_references`](#check-external-references) | Tier 4 — Output and integration | `src/tools/tier4_ops.py` |
| [`check_interference`](#check-interference) | Tier 3 — Modeling and assembly | `src/tools/interference_ops.py` |
| [`check_interference_between`](#check-interference-between) | Tier 3 — Modeling and assembly | `src/tools/interference_ops.py` |
| [`circular_pattern`](#circular-pattern) | Tier 3 — Modeling and assembly | `src/tools/pattern_ops.py` |
| [`close_document`](#close-document) | Core / Phase 1–3 | `src/tools/file_ops.py` |
| [`convert_sketch_entities`](#convert-sketch-entities) | Tier 3 — Modeling and assembly | `src/tools/sketch_ops.py` |
| [`create_assembly`](#create-assembly) | Core / Phase 1–3 | `src/tools/file_ops.py` |
| [`create_auxiliary_view`](#create-auxiliary-view) | Tier 2 — Drawing completion | `src/tools/views_extra.py` |
| [`create_break_out_section`](#create-break-out-section) | Tier 2 — Drawing completion | `src/tools/views_extra.py` |
| [`create_break_view`](#create-break-view) | Tier 2 — Drawing completion | `src/tools/views_extra.py` |
| [`create_drawing`](#create-drawing) | Core / Phase 1–3 | `src/tools/drawing.py` |
| [`create_exploded_view`](#create-exploded-view) | Tier 3 — Modeling and assembly | `src/tools/assembly_ops.py` |
| [`create_part`](#create-part) | Core / Phase 1–3 | `src/tools/file_ops.py` |
| [`create_sketch`](#create-sketch) | Tier 3 — Modeling and assembly | `src/tools/sketch_ops.py` |
| [`crop_view`](#crop-view) | Tier 2 — Drawing completion | `src/tools/views_extra.py` |
| [`cut_extrude`](#cut-extrude) | Tier 3 — Modeling and assembly | `src/tools/feature_ops.py` |
| [`edit_balloon_properties`](#edit-balloon-properties) | Tier 2 — Drawing completion | `src/tools/balloons.py` |
| [`explode_demo_by_transform`](#explode-demo-by-transform) | Tier 3 — Modeling and assembly | `src/tools/assembly_ops.py` |
| [`export_table`](#export-table) | Tier 2 — Drawing completion | `src/tools/table_ops.py` |
| [`export_to_format`](#export-to-format) | Tier 4 — Output and integration | `src/tools/tier4_ops.py` |
| [`extrude`](#extrude) | Tier 3 — Modeling and assembly | `src/tools/feature_ops.py` |
| [`finish_sketch`](#finish-sketch) | Tier 3 — Modeling and assembly | `src/tools/sketch_ops.py` |
| [`fix_components`](#fix-components) | Tier 3 — Modeling and assembly | `src/tools/assembly_ops.py` |
| [`fully_define_sketch`](#fully-define-sketch) | Tier 3 — Modeling and assembly | `src/tools/sketch_ops.py` |
| [`get_bounding_box`](#get-bounding-box) | Tier 1 — Read-only queries | `src/tools/query.py` |
| [`get_custom_properties`](#get-custom-properties) | Tier 1 — Read-only queries | `src/tools/query.py` |
| [`get_document_info`](#get-document-info) | Tier 1 — Read-only queries | `src/tools/query.py` |
| [`get_feature_tree`](#get-feature-tree) | Core / Phase 1–3 | `src/tools/assembly.py` |
| [`get_mass_properties`](#get-mass-properties) | Tier 1 — Read-only queries | `src/tools/query.py` |
| [`insert_axis`](#insert-axis) | Tier 3 — Modeling and assembly | `src/tools/refgeom_ops.py` |
| [`insert_balloon`](#insert-balloon) | Core / Phase 1–3 | `src/tools/annotation.py` |
| [`insert_bom_table`](#insert-bom-table) | Core / Phase 1–3 | `src/tools/annotation.py` |
| [`insert_components`](#insert-components) | Tier 3 — Modeling and assembly | `src/tools/assembly_ops.py` |
| [`insert_coordinate_system`](#insert-coordinate-system) | Tier 3 — Modeling and assembly | `src/tools/refgeom_ops.py` |
| [`insert_custom_view`](#insert-custom-view) | Core / Phase 1–3 | `src/tools/drawing.py` |
| [`insert_detail_view`](#insert-detail-view) | Core / Phase 1–3 | `src/tools/drawing.py` |
| [`insert_general_table`](#insert-general-table) | Tier 2 — Drawing completion | `src/tools/table_ops.py` |
| [`insert_hole_table`](#insert-hole-table) | Tier 2 — Drawing completion | `src/tools/notes.py` |
| [`insert_model_dimensions`](#insert-model-dimensions) | Core / Phase 1–3 | `src/tools/annotation.py` |
| [`insert_ref_plane`](#insert-ref-plane) | Tier 3 — Modeling and assembly | `src/tools/refgeom_ops.py` |
| [`insert_ref_plane_angle`](#insert-ref-plane-angle) | Tier 3 — Modeling and assembly | `src/tools/refgeom_ops.py` |
| [`insert_ref_plane_offset`](#insert-ref-plane-offset) | Tier 3 — Modeling and assembly | `src/tools/refgeom_ops.py` |
| [`insert_ref_point`](#insert-ref-point) | Tier 3 — Modeling and assembly | `src/tools/refgeom_ops.py` |
| [`insert_section_view`](#insert-section-view) | Core / Phase 1–3 | `src/tools/drawing.py` |
| [`insert_standard_views`](#insert-standard-views) | Core / Phase 1–3 | `src/tools/drawing.py` |
| [`insert_standard_views_aligned`](#insert-standard-views-aligned) | Core / Phase 1–3 | `src/tools/drawing.py` |
| [`linear_pattern`](#linear-pattern) | Tier 3 — Modeling and assembly | `src/tools/pattern_ops.py` |
| [`list_balloons`](#list-balloons) | Tier 2 — Drawing completion | `src/tools/balloons.py` |
| [`list_explode_steps`](#list-explode-steps) | Tier 3 — Modeling and assembly | `src/tools/assembly_ops.py` |
| [`list_model_edges`](#list-model-edges) | Tier 3 — Modeling and assembly | `src/tools/modify_ops.py` |
| [`list_model_faces`](#list-model-faces) | Tier 3 — Modeling and assembly | `src/tools/modify_ops.py` |
| [`list_model_features`](#list-model-features) | Tier 3 — Modeling and assembly | `src/tools/feature_ops.py` |
| [`list_open_documents`](#list-open-documents) | Core / Phase 1–3 | `src/tools/file_ops.py` |
| [`list_reference_geometry`](#list-reference-geometry) | Tier 3 — Modeling and assembly | `src/tools/refgeom_ops.py` |
| [`list_sheets_and_views`](#list-sheets-and-views) | Tier 1 — Read-only queries | `src/tools/query.py` |
| [`list_sketches`](#list-sketches) | Tier 3 — Modeling and assembly | `src/tools/sketch_ops.py` |
| [`list_tables`](#list-tables) | Tier 2 — Drawing completion | `src/tools/table_ops.py` |
| [`list_views_detail`](#list-views-detail) | Tier 2 — Drawing completion | `src/tools/views_extra.py` |
| [`measure`](#measure) | Tier 1 — Read-only queries | `src/tools/query.py` |
| [`mirror_features`](#mirror-features) | Tier 3 — Modeling and assembly | `src/tools/pattern_ops.py` |
| [`model_sketch`](#model-sketch) | Tier 3 — Modeling and assembly | `src/tools/sketch_ops.py` |
| [`offset_sketch`](#offset-sketch) | Tier 3 — Modeling and assembly | `src/tools/sketch_ops.py` |
| [`open_document`](#open-document) | Core / Phase 1–3 | `src/tools/file_ops.py` |
| [`pack_and_go`](#pack-and-go) | Tier 4 — Output and integration | `src/tools/tier4_ops.py` |
| [`print_drawing`](#print-drawing) | Tier 4 — Output and integration | `src/tools/tier4_ops.py` |
| [`probe_display_api`](#probe-display-api) | Core / Phase 1–3 | `src/tools/export.py` |
| [`probe_drawing_edges`](#probe-drawing-edges) | Core / Phase 1–3 | `src/tools/annotation.py` |
| [`read_assembly_mates`](#read-assembly-mates) | Core / Phase 1–3 | `src/tools/assembly.py` |
| [`rebuild_document`](#rebuild-document) | Core / Phase 1–3 | `src/tools/file_ops.py` |
| [`restore_explode_demo`](#restore-explode-demo) | Tier 3 — Modeling and assembly | `src/tools/assembly_ops.py` |
| [`revolve`](#revolve) | Tier 3 — Modeling and assembly | `src/tools/feature_ops.py` |
| [`save_as_pdf`](#save-as-pdf) | Core / Phase 1–3 | `src/tools/export.py` |
| [`save_document`](#save-document) | Core / Phase 1–3 | `src/tools/file_ops.py` |
| [`save_drawing`](#save-drawing) | Core / Phase 1–3 | `src/tools/export.py` |
| [`set_sheet_properties`](#set-sheet-properties) | Tier 2 — Drawing completion | `src/tools/sheet_ops.py` |
| [`show_exploded_view`](#show-exploded-view) | Tier 3 — Modeling and assembly | `src/tools/assembly_ops.py` |
| [`sketch_chamfer`](#sketch-chamfer) | Tier 3 — Modeling and assembly | `src/tools/sketch_ops.py` |
| [`sketch_fillet`](#sketch-fillet) | Tier 3 — Modeling and assembly | `src/tools/sketch_ops.py` |
| [`sort_bom_table`](#sort-bom-table) | Tier 2 — Drawing completion | `src/tools/table_ops.py` |
| [`trim_sketch`](#trim-sketch) | Tier 3 — Modeling and assembly | `src/tools/sketch_ops.py` |

## Core / Phase 1–3

### `add_dimension`

Source: `src/tools/annotation.py:100`

```python
add_dimension(view_name: str, edge1: dict, edge2: dict | None = None, dimension_type: str = 'linear', text_position: dict | None = None) -> str
```

在視圖上新增尺寸標註。
先用 probe_drawing_edges 查詢邊線，再傳入邊線的 index + 座標。
view_name: 目標視圖名稱。
edge1: {"index": int, "x": float, "y": float} — 第一條邊線。
edge2: {"index": int, "x": float, "y": float} — 第二條邊線（linear/angle 必填，diameter/radius 不需要）。
dimension_type: "linear"（兩條邊線距離）、"diameter"（圓形直徑）、"radius"（圓弧半徑）或 "angle"（兩條直線夾角）。
text_position: {"x": float, "y": float}（mm）— 尺寸文字位置，選填。

### `auto_add_reference_dimensions`

Source: `src/tools/annotation.py:145`

```python
auto_add_reference_dimensions(view_name: str | None = None, phase: str = 'all', offset_mm: float = 15.0) -> str
```

自動添加參考尺寸到 Drawing 視圖。
適用於無參數化尺寸的零件（模具、匯入幾何）。
view_name: 指定視圖名稱，預設全部視圖。
phase: "bbox"（外形尺寸）/ "circles"（圓形）/ "all"（全部）。
offset_mm: 尺寸文字偏移量（mm）。

### `insert_balloon`

Source: `src/tools/annotation.py:166`

```python
insert_balloon(view_name: str, component: str | None = None, style: str = 'circular', auto_layout: bool = True) -> str
```

在組立件工程圖視圖上插入氣球標註。
view_name: 目標視圖名稱。
component: 指定零件名稱（包含比對、不分大小寫），不指定則標全部零件；
           不符的氣球建立後會被刪除。
style: 氣球樣式（circular/triangle/hexagon），預設 circular。
auto_layout: 自動排列氣球位置，預設 true。
回傳 balloons 含每顆氣球的零件名稱與 item number；
COM 退化路徑或讀取失敗時以 warnings 欄位告知。

### `insert_bom_table`

Source: `src/tools/annotation.py:192`

```python
insert_bom_table(view_name: str, x: float, y: float, drawing_name: str | None = None) -> str
```

在組立件工程圖視圖上插入 BOM 表（Top-Level Only）。
view_name: 目標視圖名稱（須參考組立件）。
x: 放置 X 座標（單位 mm）。
y: 放置 Y 座標（單位 mm）。
drawing_name: 目標 drawing，省略則用 active doc。

### `insert_model_dimensions`

Source: `src/tools/annotation.py:64`

```python
insert_model_dimensions(view_name: str | None = None, dimension_type: str = 'all') -> str
```

匯入模型尺寸到 Drawing 視圖。
view_name: 指定視圖名稱，預設全部視圖。
dimension_type: 篩選類型 all/marked/reference，預設 all。

### `probe_drawing_edges`

Source: `src/tools/annotation.py:84`

```python
probe_drawing_edges(view_name: str | None = None) -> str
```

查詢 Drawing 視圖的可見邊線資訊。
回傳每條邊線的 index、type、座標（mm）、幾何參數。
用於 add_dimension 前確認邊線位置。
view_name: 指定視圖名稱，預設全部視圖。

### `get_feature_tree`

Source: `src/tools/assembly.py:123`

```python
get_feature_tree(doc_name: str | None = None, include_all: bool = False) -> str
```

讀取文件的特徵樹（Feature Tree）。
doc_name: 文件名稱，預設活動文件。
include_all: True 回傳全部特徵，False 只回傳建模特徵。
回傳特徵列表、bounding box。

### `read_assembly_mates`

Source: `src/tools/assembly.py:112`

```python
read_assembly_mates(part_name: str) -> str
```

讀取組立件中指定零件的所有配合關係（Mates）。
part_name: 目標零件的 component name（例如 "bracket-1"）。
回傳配合類型、參考幾何、bounding box。

### `create_drawing`

Source: `src/tools/drawing.py:105`

```python
create_drawing(template_path: str | None = None, paper_size: str = config.DEFAULT_PAPER_SIZE) -> str
```

建立新的 Drawing 文件，套用公司圖框模板。
template_path: 圖框模板路徑（.drwdot），預設使用 config 設定。
paper_size: 圖紙大小（A4/A4V/A3/A2/A1/A0，A4 為橫放、A4V 為直放），預設 A3。

### `insert_custom_view`

Source: `src/tools/drawing.py:216`

```python
insert_custom_view(source_doc: str, view_name: str | None = None, orientation: dict | None = None, position: dict | None = None, scale: float | None = None, display_mode: str = 'hidden_lines_removed', paper_size: str = 'A3') -> str
```

插入自訂角度視圖。支援具名視角和任意 XYZ 旋轉角度。
source_doc: 來源 part/assembly 文件路徑。
view_name: 具名視角（front/back/top/bottom/left/right/isometric/trimetric/dimetric），與 orientation 二擇一。
orientation: 自訂旋轉角度 {"x": 度, "y": 度, "z": 度}，XYZ extrinsic rotation，與 view_name 二擇一。
position: 視圖位置 {"x": mm, "y": mm}，預設紙張中央。
scale: 比例分母（如 2 表示 1:2），預設自動。
display_mode: 顯示模式（wireframe/hidden_lines_removed/shaded），預設 hidden_lines_removed。
paper_size: 圖紙大小（A4/A3/A2/A1/A0），用於預設位置計算。

### `insert_detail_view`

Source: `src/tools/drawing.py:189`

```python
insert_detail_view(parent_view: str, center: dict, radius: float, label: str = 'A', scale: float = 2.0, position: dict | None = None) -> str
```

在工程圖中建立局部放大圖。
parent_view: 父視圖名稱（在哪個視圖上圈放大區域）。
center: 放大區域中心點 {"x": mm, "y": mm}，sheet 絕對座標。
radius: 放大區域半徑（mm）。
label: 局部圖標記（A, B, C...），預設 "A"。
scale: 放大比例分子（如 2 表示 2:1），預設 2。
position: 局部放大圖在 sheet 上的位置 {"x": mm, "y": mm}，預設父視圖右上方。

### `insert_section_view`

Source: `src/tools/drawing.py:164`

```python
insert_section_view(parent_view: str, section_line: dict, label: str = 'A', position: dict | None = None, scale: float | None = None) -> str
```

在工程圖中建立剖面圖。
parent_view: 父視圖名稱（在哪個視圖上切剖面）。
section_line: 剖面線定義 {"start": {"x": mm, "y": mm}, "end": {"x": mm, "y": mm}}，sheet 絕對座標。
label: 剖面標記（A, B, C...），預設 "A"。
position: 剖面圖在 sheet 上的位置 {"x": mm, "y": mm}，預設父視圖右側 +50mm。
scale: 比例分母（如 5 表示 1:5），預設繼承父視圖。

### `insert_standard_views`

Source: `src/tools/drawing.py:123`

```python
insert_standard_views(source_doc: str, views: list[str] | None = None, scale: float | None = None, paper_size: str = 'A3') -> str
```

在 Drawing 中插入獨立的標準視圖（無投影關聯）。
source_doc: 來源 part/assembly 文件路徑。
views: 視圖清單，可選 front/back/top/bottom/left/right/isometric，預設 front+top+right+isometric。
scale: 比例分母（如 2 表示 1:2），預設自動適配；設定失敗會列在 warnings。
paper_size: 圖紙大小（A4/A3/A2/A1/A0），用於計算視圖佈局位置。

### `insert_standard_views_aligned`

Source: `src/tools/drawing.py:149`

```python
insert_standard_views_aligned(source_doc: str) -> str
```

用第一角法自動建立標準三視圖（前視、上視、右視），視圖間有投影關聯、自動縮放。
source_doc: 來源 part/assembly 文件路徑。

### `capture_drawing`

Source: `src/tools/export.py:80`

```python
capture_drawing(resolution: str = 'low') -> str
```

截取目前 Drawing 畫面，存為 JPEG 回傳檔案路徑。
resolution: low（800px）/ high（2000px）。
回傳路徑可用 Read tool 查看截圖。

### `capture_view`

Source: `src/tools/export.py:116`

```python
capture_view(views: list[str] | None = None, doc_name: str | None = None, resolution: str = 'low', orientation: dict | None = None) -> str
```

從 3D 模型截取多角度標準視圖截圖。
views: 視圖名稱列表，預設 front/right/top/isometric。
   可用值: front, back, top, bottom, left, right, isometric, dimetric, trimetric。
   也可傳 "custom"，搭配 orientation 指定任意角度。
orientation: 自訂角度 {"x": 度, "y": 度, "z": 度}，XYZ 歐拉角（度）。
doc_name: 文件名稱，預設活動文件。
resolution: low（800px）/ high（2000px）。
回傳每個視圖的截圖路徑。

### `capture_view_oriented`

Source: `src/tools/export.py:143`

```python
capture_view_oriented(doc_name: str | None = None, pitch_deg: float = 22.0, yaw_deg: float = -35.0, roll_deg: float = 0.0, view: str = 'front', resolution: str = 'high') -> str
```

用任意相機角度截圖，且保持著色（避開 Orientation3 的破圖問題）。

做法：把相機矩陣的轉置寫進「組合件元件的位置」，然後呼叫標準視角。
標準視角走的是正常的著色管線，不會像 Orientation3 那樣鎖在三角網格。
結束後會把元件位置還原，不修改檔案內容（不存檔）。

pitch_deg / yaw_deg / roll_deg: 相機仰角、偏航、滾轉（度）。
view: 最後套用的標準視角，通常用 front（相機已在該方向）。

### `probe_display_api`

Source: `src/tools/export.py:274`

```python
probe_display_api() -> str
```

診斷用：列出目前文件可用的顯示模式相關 COM 成員。

唯讀：只讀取設定與介面成員清單，不改動文件。
回傳 `sw_display_style`、各介面符合 display/shade/style 關鍵字的成員名稱，
以及 `IModelDocExtension::SetDisplayMode` 的簽章。

### `save_as_pdf`

Source: `src/tools/export.py:96`

```python
save_as_pdf(output_path: str | None = None) -> str
```

將目前的 Drawing 輸出為 PDF。
output_path: 輸出路徑，預設存到 SMB 共享資料夾。

### `save_drawing`

Source: `src/tools/export.py:106`

```python
save_drawing(file_path: str | None = None) -> str
```

儲存目前的 Drawing 文件（.slddrw）。
file_path: 另存路徑，預設覆蓋原檔。

### `close_document`

Source: `src/tools/file_ops.py:37`

```python
close_document(file_path: str) -> str
```

關閉指定的 SolidWorks 文件。

### `create_assembly`

Source: `src/tools/file_ops.py:81`

```python
create_assembly(output_path: str, template_path: str | None = None, overwrite: bool = False) -> str
```

建立並儲存空白 SolidWorks Assembly，所有 COM 操作都在 MCP STA worker。

Args:
    output_path: 新 `.sldasm` 完整路徑。
    template_path: 可選 `.asmdot`；省略時從 SolidWorks 2024 templates 搜尋。
    overwrite: 目標已存在時是否明確覆寫。

### `create_part`

Source: `src/tools/file_ops.py:55`

```python
create_part(output_path: str, template_path: str | None = None, overwrite: bool = False) -> str
```

建立並儲存空白 SolidWorks Part，所有 COM 操作都在 MCP STA worker。

Args:
    output_path: 新 `.sldprt` 完整路徑。
    template_path: 可選 `.prtdot`；省略時從 SolidWorks 2024 templates 搜尋。
    overwrite: 目標已存在時是否明確覆寫。

### `list_open_documents`

Source: `src/tools/file_ops.py:46`

```python
list_open_documents() -> str
```

列出所有目前在 SolidWorks 中開啟的文件。

### `open_document`

Source: `src/tools/file_ops.py:25`

```python
open_document(file_path: str) -> str
```

開啟 SolidWorks 文件（.sldprt / .sldasm / .slddrw）。
若文件已開啟則直接沿用，不會重複開檔。回傳文件名稱、類型、開啟狀態。

### `rebuild_document`

Source: `src/tools/file_ops.py:107`

```python
rebuild_document(file_path: str | None = None, top_only: bool = False) -> str
```

重建指定文件但不儲存。

Args:
    file_path: 文件路徑；省略則用作用中文件。
    top_only: True 只重建頂層，False 強制重建全部。

### `save_document`

Source: `src/tools/file_ops.py:126`

```python
save_document(file_path: str | None = None, output_path: str | None = None, overwrite: bool = False, rebuild: bool = True) -> str
```

儲存 Part／Assembly／Drawing，或另存成新的原生 SolidWorks 文件。

Args:
    file_path: 來源文件；省略則用作用中文件。
    output_path: 另存路徑；省略則儲存目前路徑。
    overwrite: 另存目標已存在時是否明確覆寫。
    rebuild: 儲存前是否完整重建。


## Tier 1 — Read-only queries

### `get_bounding_box`

Source: `src/tools/query.py:615`

```python
get_bounding_box(file_path: str | None = None, include_bodies: bool = True) -> str
```

讀取實體外框尺寸與中心（模型座標，單位公尺）。

Args:
    file_path: 檔案路徑；省略時查詢目前作用中的文件
    include_bodies: 是否列出每個本體的個別外框

### `get_custom_properties`

Source: `src/tools/query.py:587`

```python
get_custom_properties(file_path: str | None = None, config: str | None = None) -> str
```

讀取自訂屬性（每組態）。

Args:
    file_path: 檔案路徑；省略時查詢目前作用中的文件
    config: 只查指定組態；省略時查所有組態

### `get_document_info`

Source: `src/tools/query.py:641`

```python
get_document_info(file_path: str | None = None) -> str
```

讀取文件基本資訊：路徑、型別、組態、是否需重建、錯誤特徵。

Args:
    file_path: 檔案路徑；省略時查詢目前作用中的文件

### `get_mass_properties`

Source: `src/tools/query.py:600`

```python
get_mass_properties(file_path: str | None = None, config: str | None = None) -> str
```

讀取質量屬性：質量、體積、表面積、密度、重心、慣性矩。

數值皆為 SI 單位（kg、m^3、m^2、m）。

Args:
    file_path: 檔案路徑；省略時查詢目前作用中的文件
    config: 指定組態；省略時用目前組態

### `list_sheets_and_views`

Source: `src/tools/query.py:628`

```python
list_sheets_and_views(file_path: str | None = None, include_views: bool = True) -> str
```

列出工程圖的圖頁與視圖（名稱、型別、比例、尺寸數）。

Args:
    file_path: 工程圖路徑；省略時查詢目前作用中的文件
    include_views: 是否列出每個圖頁的視圖

### `measure`

Source: `src/tools/query.py:650`

```python
measure(entities: list[str] | None = None, file_path: str | None = None, clear_selection: bool = True) -> str
```

量測兩實體間距離或角度。

entities 可傳實體名稱（如 "Line1@Sketch1"、"Face2"），
或 "face:N"/"edge:N" 指定選取清單中的第 N 個項目。留空則量測
目前已經選取的實體。

Args:
    entities: 要量測的實體清單
    file_path: 檔案路徑；省略時用量測目前作用中的文件
    clear_selection: 量測前是否先清除現有選取


## Tier 2 — Drawing completion

### `add_stacked_balloon`

Source: `src/tools/balloons.py:451`

```python
add_stacked_balloon(file_path: str | None = None, view_name: str = '', edge_indices: list[int] | None = None, style: str = 'circular', size: str = '2char', upper_text: str = '', lower_text: str = '', balloons_per_line: int = 3, show_quantity: bool = False) -> str
```

在選取的邊線群上插入堆疊式氣球。

Args:
    file_path: 工程圖路徑；省略則用作用中文件。
    view_name: 目標視圖名稱。
    edge_indices: 要標註的邊線索引清單。
    style: circular / triangle / hexagon / box / square / diamond 或整數代碼。
    size: tight / 1char / 2char … / 5char / user 或整數代碼。
    upper_text: 上排自訂文字，留空則用項次編號。
    lower_text: 下排自訂文字。
    balloons_per_line: 每行氣球數。
    show_quantity: 是否顯示數量。

Returns:
    JSON 字串，含選取的邊線數、註記數變化與警告。

### `edit_balloon_properties`

Source: `src/tools/balloons.py:496`

```python
edit_balloon_properties(file_path: str | None = None, view_name: str = '', balloon_index: int = 0, text: str = '', style: str = '', size: str = '') -> str
```

編輯既有氣球的文字與（受限的）樣式屬性。

Args:
    file_path: 工程圖路徑；省略則用作用中文件。
    view_name: 氣球所在視圖。
    balloon_index: 氣球索引（先用 list_balloons 查）。
    text: 新文字，留空則不變更。
    style: 目標樣式，留空則不變更。
    size: 目標尺寸，留空則不變更。

Returns:
    JSON 字串，含氣球現況、已變更欄位與警告。

### `list_balloons`

Source: `src/tools/balloons.py:435`

```python
list_balloons(file_path: str | None = None, view_name: str | None = None) -> str
```

列出工程圖中的氣球註記（文字與氣球資訊）。

Args:
    file_path: 工程圖路徑；省略則用作用中文件。
    view_name: 只查指定視圖；省略則查所有視圖。

Returns:
    JSON 字串，含氣球數量、所在視圖、文字與氣球資訊。

### `add_hole_callouts`

Source: `src/tools/notes.py:485`

```python
add_hole_callouts(file_path: str | None = None, view_name: str | None = None, edge_indices: list[int] | None = None, max_callouts: int = 20) -> str
```

在視圖的圓形邊線（孔）上插入孔標註。

Args:
    file_path: 工程圖路徑；省略則用作用中文件。
    view_name: 目標視圖名稱（必填）。
    edge_indices: 指定要標註的邊線索引；省略則自動選圓形邊線。
    max_callouts: 最多建立幾個孔標註。

Returns:
    JSON 字串，含圓弧數、實際建立的孔標註數與警告。

### `add_multi_jog_leader`

Source: `src/tools/notes.py:603`

```python
add_multi_jog_leader(file_path: str | None = None, view_name: str | None = None, points: list[list[float]] | None = None) -> str
```

插入多段折線引線（無文字）。

Args:
    file_path: 工程圖路徑；省略則用作用中文件。
    view_name: 目標視圖名稱（必填）。
    points: 引線折點清單，每點為 [x, y, z]（公尺）。

Returns:
    JSON 字串，含是否建立與警告。

### `add_note`

Source: `src/tools/notes.py:571`

```python
add_note(file_path: str | None = None, text: str = '', x: float = 0.1, y: float = 0.1, z: float = 0.0, angle: float = 0.0, attach_to_edge: bool = False, view_name: str | None = None) -> str
```

插入文字註記，可選擇附加引線到視圖邊線。

Args:
    file_path: 工程圖路徑；省略則用作用中文件。
    text: 註記文字。
    x, y, z: 插入位置（公尺）。
    angle: 文字角度（度）。
    attach_to_edge: True 時先選取邊線再加引線。
    view_name: attach_to_edge 為 True 時必填。

Returns:
    JSON 字串，含是否附加、是否建立與警告。

### `add_revision_symbol`

Source: `src/tools/notes.py:542`

```python
add_revision_symbol(file_path: str | None = None, view_name: str | None = None, count: int = 1, x: float = 0.1, y: float = 0.1, spacing: float = 0.02) -> str
```

插入修訂符號（三角形 + 修訂版次）。

Args:
    file_path: 工程圖路徑；省略則用作用中文件。
    view_name: 目標視圖名稱（必填）。
    count: 要插入的符號數量。
    x, y: 第一個符號的位置（公尺）。
    spacing: 後續符號的間距（公尺）。

Returns:
    JSON 字串，含實際建立數量與警告。

### `insert_hole_table`

Source: `src/tools/notes.py:511`

```python
insert_hole_table(file_path: str | None = None, view_name: str | None = None, origin: str = 'view', x: float = 0.0, y: float = 0.0, template: str = '', tag: str = 'A') -> str
```

在視圖插入孔表。

Args:
    file_path: 工程圖路徑；省略則用作用中文件。
    view_name: 目標視圖名稱（必填）。
    origin: 保留參數（view 或 sheet）；孔表原點固定取視圖第一個可見頂點。
    x, y: 表格位置（公尺）。
    template: 孔表範本路徑（可空）。
    tag: 第一個孔的標籤（StartValue）。

Returns:
    JSON 字串，含選取的孔數、是否建立與警告。

### `set_sheet_properties`

Source: `src/tools/sheet_ops.py:403`

```python
set_sheet_properties(file_path: str | None = None, sheet_name: str | None = None, scale_num: float | None = None, scale_den: float | None = None, paper_size: str | None = None, title_block: str | None = None, revision_table: bool = False, revision_position: str | None = None, revision_value: str | None = None, activate: bool = True) -> str
```

設定工程圖圖頁屬性：比例、圖紙大小、標題欄、修訂表。

Args:
    file_path: 工程圖路徑；省略則用作用中文件。
    sheet_name: 圖頁名稱；省略則用作用中圖頁。
    scale_num: 比例分子（例如 1）。
    scale_den: 比例分母（例如 2 表示 1:2）。
    paper_size: 圖紙大小代號，如 "A4"（橫放）、"A4V"（直放）、"A3"、"A2"、"A1"、"A0"。
    title_block: 標題欄註記選擇器；"*"/"all" 代表全部圖紙註記，
        或傳逗號分隔的註記文字片段。圖頁已有標題欄時不重複建立。
    revision_table: 是否插入修訂表。
    revision_position: 修訂表錨點：top_left/top_right/bottom_left/bottom_right。
    revision_value: 建表後要加入的第一個修訂版次，例如 "A"；省略則只建表。
    activate: 是否把該圖頁切為作用中。

Returns:
    JSON 字串，含實際變更清單、警告與設定後的圖頁狀態。

### `add_center_lines_and_marks`

Source: `src/tools/symbols.py:485`

```python
add_center_lines_and_marks(file_path: str | None = None, view_name: str | None = None, max_marks: int = 50) -> str
```

在工程圖視圖自動插入中心記號與成對圓弧中心線。

Args:
    file_path: 工程圖路徑；省略則用作用中文件。
    view_name: 只處理指定視圖；省略則處理所有視圖。
    max_marks: 每個視圖最多標記幾個圓弧。

Returns:
    JSON 字串，含各視圖的圓弧數、中心記號與中心線插入數量及警告。

### `add_datum_and_gtol`

Source: `src/tools/symbols.py:506`

```python
add_datum_and_gtol(file_path: str | None = None, view_name: str | None = None, datum_letters: list[str] | None = None, gtol_text: str | None = None) -> str
```

在指定視圖插入基準標籤（A/B/C…）與幾何公差。

Args:
    file_path: 工程圖路徑；省略則用作用中文件。
    view_name: 目標視圖名稱（必填）。
    datum_letters: 基準字母清單，例如 ["A", "B"]。
    gtol_text: 幾何公差文字；多行代表多個公差框。

Returns:
    JSON 字串，含實際插入的基準字母、公差建立結果與警告。

### `add_surface_finish`

Source: `src/tools/symbols.py:536`

```python
add_surface_finish(file_path: str | None = None, view_name: str | None = None, roughness: str = 'Ra 3.2', orientation: str = 'horizontal') -> str
```

在指定視圖的第一條邊線插入表面粗糙度符號。

Args:
    file_path: 工程圖路徑；省略則用作用中文件。
    view_name: 目標視圖名稱（必填）。
    roughness: 粗糙度文字，例如 "Ra 3.2"。
    orientation: 方位，horizontal / vertical / rotated。

Returns:
    JSON 字串，含插入結果與警告。

### `add_weld_symbol`

Source: `src/tools/symbols.py:569`

```python
add_weld_symbol(file_path: str | None = None, view_name: str | None = None, weld_type: str = 'fillet', size: str = '3', length: str = '') -> str
```

在指定視圖的第一條邊線插入熔接符號。

Args:
    file_path: 工程圖路徑；省略則用作用中文件。
    view_name: 目標視圖名稱（必填）。
    weld_type: 熔接類型文字，例如 "fillet"、"butt"。
    size: 焊腳尺寸文字。
    length: 焊道長度文字（可空）。

Returns:
    JSON 字串，含插入結果與警告。

### `export_table`

Source: `src/tools/table_ops.py:440`

```python
export_table(file_path: str | None = None, output_path: str = '', export_format: str = 'excel', table_index: int = 0, overwrite: bool = True, separator: str = '\t') -> str
```

將工程圖表格匯出為 Excel / PDF / 文字 / 範本。

Args:
    file_path: 工程圖路徑；省略則用作用中文件。
    output_path: 輸出檔路徑（無副檔名會自動補）。
    export_format: excel / pdf / text / csv / template。
    table_index: 表格索引（先用 list_tables 查）。
    overwrite: 目標檔存在時是否覆寫。
    separator: text / csv 格式的分隔字元。

Returns:
    JSON 字串，含輸出路徑、檔案大小與警告。

### `insert_general_table`

Source: `src/tools/table_ops.py:400`

```python
insert_general_table(file_path: str | None = None, x: float = 0.2, y: float = 0.2, rows: int = 3, columns: int = 3, template: str = '', title: str = '') -> str
```

在工程圖上插入一般表格，並登記供 export_table 匯出。

座標單位為公尺（圖頁原點為左下角）。SW 2024 無法從已存在的工程圖
反查表格物件，因此只有由本工具插入的表格才能被 export_table 匯出。

Args:
    file_path: 工程圖路徑；省略則用作用中文件。
    x: 表格左上角 X 座標（公尺）。
    y: 表格左上角 Y 座標（公尺）。
    rows: 列數。
    columns: 欄數。
    template: 表格範本路徑，留空使用預設。
    title: 表格標題，留空則不設定。

Returns:
    JSON 字串，含表格標題、列數與欄數。

### `list_tables`

Source: `src/tools/table_ops.py:387`

```python
list_tables(file_path: str | None = None) -> str
```

列出工程圖中所有表格（BOM、孔表、一般表格）與其列欄數。

Args:
    file_path: 工程圖路徑；省略則用作用中文件。

Returns:
    JSON 字串，含表格清單、是否為 BOM 表、列數與欄數。

### `sort_bom_table`

Source: `src/tools/table_ops.py:476`

```python
sort_bom_table(file_path: str | None = None, table_index: int = 0, column_index: int = 0, ascending: bool = True, sort_method: str = 'numeric') -> str
```

依指定欄位排序 BOM 表。

Args:
    file_path: 工程圖路徑；省略則用作用中文件。
    table_index: BOM 表索引（先用 list_tables 查）。
    column_index: 排序列索引（0 開始）。
    ascending: True 遞增、False 遞減。
    sort_method: numeric 或 literal。

Returns:
    JSON 字串，含排序前後列數、是否套用成功與警告。

### `create_auxiliary_view`

Source: `src/tools/views_extra.py:579`

```python
create_auxiliary_view(file_path: str | None = None, reference_view: str | None = None, edge_index: int = 0, x: float = 0.3, y: float = 0.3, z: float = 0.0, label: str = '', flip: bool = False, edge_count: int = 3) -> str
```

建立輔助視圖（沿參考邊線方向投影）。

需指定參考視圖與其邊線索引；邊線索引可用 add_center_lines_and_marks
回報的 circle_edges 或 annotation 工具的邊線清單取得。

Args:
    file_path: 工程圖路徑；省略則用作用中文件。
    reference_view: 參考視圖名稱。
    edge_index: 參考邊線索引。
    x: 新視圖位置 X（公尺）。
    y: 新視圖位置 Y（公尺）。
    z: Z 座標，通常為 0。
    label: 視圖標籤，留空自動命名。
    flip: 是否反向投影。
    edge_count: 要選取的參考邊線數；實測需多於 1 條才會成功。

Returns:
    JSON 字串，含視圖數變化、是否建立成功與警告。

### `create_break_out_section`

Source: `src/tools/views_extra.py:691`

```python
create_break_out_section(file_path: str | None = None, view_name: str = '', depth: float = 0.02, profile_points: list[list[float]] | None = None) -> str
```

在視圖上建立局部剖視圖。

工具會在指定視圖建立並選取封閉草圖輪廓，再建立局部剖視。

Args:
    file_path: 工程圖路徑；省略則用作用中文件。
    view_name: 目標視圖名稱。
    depth: 剖切深度（公尺）。
    profile_points: 封閉輪廓點清單；省略時依視圖外框自動內縮建立。

Returns:
    JSON 字串，含剖視數量變化、是否建立成功與警告。

### `create_break_view`

Source: `src/tools/views_extra.py:625`

```python
create_break_view(file_path: str | None = None, view_name: str | None = None, direction: str = 'horizontal', horizontal_positions: list[float] | None = None, vertical_positions: list[float] | None = None) -> str
```

以中斷線裁切視圖（中斷視圖）。

Args:
    file_path: 工程圖路徑；省略則用作用中文件。
    view_name: 要建立中斷的視圖；省略則使用第一個模型視圖。
    direction: horizontal 或 vertical。
    horizontal_positions: 兩條水平中斷線的 Y 位置（公尺，圖紙絕對座標，
        需在視圖外框內；兩線之間的區段會被移除）。
    vertical_positions: 兩條垂直中斷線的 X 位置（公尺，圖紙絕對座標，
        需在視圖外框內）。

Returns:
    JSON 字串，含插入的中斷線數、是否裁切成功與警告。

### `crop_view`

Source: `src/tools/views_extra.py:658`

```python
crop_view(file_path: str | None = None, view_name: str = '', crop_type: int = 0, use_outline: bool = True, profile_points: list[list[float]] | None = None) -> str
```

裁剪既有視圖。

Args:
    file_path: 工程圖路徑；省略則用作用中文件。
    view_name: 要裁剪的視圖名稱。
    crop_type: 鋸齒輪廓強度（0 到 5）。
    use_outline: 是否顯示裁切輪廓。
    profile_points: 封閉輪廓點（公尺）；省略時依視圖外框自動內縮建立。

Returns:
    JSON 字串，含是否裁剪成功與警告。

### `list_views_detail`

Source: `src/tools/views_extra.py:563`

```python
list_views_detail(file_path: str | None = None, sheet_name: str | None = None) -> str
```

列出圖頁上所有視圖的詳細資訊（類型、比例、來源模型、剖視數量）。

Args:
    file_path: 工程圖路徑；省略則用作用中文件。
    sheet_name: 圖頁名稱；省略則用作用中圖頁。

Returns:
    JSON 字串，含每個視圖的名稱、類型、比例與註記數。


## Tier 3 — Modeling and assembly

### `add_component`

Source: `src/tools/assembly_ops.py:730`

```python
add_component(part_path: str, assembly_path: str | None = None, x: float = 0.0, y: float = 0.0, z: float = 0.0, fix: bool = False, config_name: str | None = None) -> str
```

把零件加入組立件（單位：公釐）。

工具會自動先開啟零件（SolidWorks 的 AddComponent5 要求零件已開啟），
加入完成後若零件是工具開啟的，會自動關閉。

Args:
    part_path: 零件檔路徑（.sldprt）。
    assembly_path: 組立件路徑；省略則用作用中組立件。
    x: X 位置（公釐）。
    y: Y 位置（公釐）。
    z: Z 位置（公釐）。
    fix: 加入後是否固定。
    config_name: 指定零件組態名稱。

Returns:
    JSON 字串，含元件名稱與元件數。

### `add_mate`

Source: `src/tools/assembly_ops.py:801`

```python
add_mate(mate_type: str, references: list[str], assembly_path: str | None = None, align: str = 'closest', flip: bool = False, distance: float | None = None, angle: float | None = None, lock_rotation: bool = False) -> str
```

在兩個實體之間建立配合（Mate）。

references 支援三種寫法：
- 基準面："front" / "top" / "right" 或平面名稱
- 元件整體："plate_a-1"（用於 lock 等）
- 元件的面／邊："plate_a-1.face:0"、"plate_a-1.edge:3"
  （索引可用 list_model_faces / list_model_edges 的結果，
  但那兩個工具有效於零件；組立件元件的面／邊索引請依序探測）

Args:
    mate_type: "coincident"/"concentric"/"parallel"/"perpendicular"/
        "tangent"/"distance"/"angle"/"symmetric"/"lock"。
    references: 恰好 2 個參考字串。
    assembly_path: 組立件路徑；省略則用作用中組立件。
    align: "closest"/"aligned"/"anti_aligned"。
    flip: 反轉配合方向。
    distance: 距離配合的距離（公釐）。
    angle: 角度配合的角度（度）。
    lock_rotation: 是否鎖定旋轉。

Returns:
    JSON 字串，含配合數變化與錯誤碼。

### `create_exploded_view`

Source: `src/tools/assembly_ops.py:848`

```python
create_exploded_view(assembly_path: str | None = None) -> str
```

建立爆炸視圖（不含爆炸步驟）。

注意：SolidWorks COM 無法新增爆炸步驟（AddExplodeStep2 一律失敗），
請在 UI 手動設定步驟，或用 explode_demo_by_transform 做視覺化平移。

Args:
    assembly_path: 組立件路徑；省略則用作用中組立件。

Returns:
    JSON 字串，含爆炸視圖名稱清單。

### `explode_demo_by_transform`

Source: `src/tools/assembly_ops.py:889`

```python
explode_demo_by_transform(component_names: list[str] | None = None, assembly_path: str | None = None, displacement: float = 30.0, axis: str = 'z') -> str
```

以平移元件的方式做出「看起來像爆炸」的效果（不是真正的爆炸步驟）。

這個操作會**實際移動元件**，不存檔即不影響磁碟上的檔案。

Args:
    component_names: 要移動的元件；省略則移動所有未固定元件。
    assembly_path: 組立件路徑；省略則用作用中組立件。
    displacement: 平移距離（公釐）。
    axis: 平移軸 x/y/z。

Returns:
    JSON 字串，含每個元件移動前後的 4x4 矩陣；請保留 components
    供 restore_explode_demo 精確還原。

### `fix_components`

Source: `src/tools/assembly_ops.py:780`

```python
fix_components(component_names: list[str], assembly_path: str | None = None, fix: bool = True) -> str
```

固定或釋放（浮動）組立件元件。

Args:
    component_names: 元件名稱清單（如 ["plate_a-1"]）。
    assembly_path: 組立件路徑；省略則用作用中組立件。
    fix: True 固定，False 釋放。

Returns:
    JSON 字串，含每個元件的最新固定狀態。

### `insert_components`

Source: `src/tools/assembly_ops.py:762`

```python
insert_components(parts: list[dict], assembly_path: str | None = None) -> str
```

一次加入多個零件到組立件。

Args:
    parts: 清單，每項為 {"path": ..., "x": 0, "y": 0, "z": 0,
        "fix": false, "config": null}。
    assembly_path: 組立件路徑；省略則用作用中組立件。

Returns:
    JSON 字串，含成功／失敗數量與每個元件結果。

### `list_explode_steps`

Source: `src/tools/assembly_ops.py:883`

```python
list_explode_steps(assembly_path: str | None = None) -> str
```

讀出爆炸視圖的爆炸步驟（唯讀，並說明 COM 無法新增步驟）。

### `restore_explode_demo`

Source: `src/tools/assembly_ops.py:915`

```python
restore_explode_demo(transforms: list[dict], assembly_path: str | None = None) -> str
```

依 explode_demo_by_transform 回傳的原始矩陣還原元件位置。

Args:
    transforms: explode_demo_by_transform 回傳的 components 清單。
    assembly_path: 組立件路徑；省略則用作用中組立件。

### `show_exploded_view`

Source: `src/tools/assembly_ops.py:864`

```python
show_exploded_view(assembly_path: str | None = None, name: str | None = None, show: bool = True) -> str
```

顯示或收合爆炸視圖。

Args:
    assembly_path: 組立件路徑；省略則用作用中組立件。
    name: 爆炸視圖名稱；省略則用第一個。
    show: True 顯示，False 收合（回復組合狀態）。

Returns:
    JSON 字串，含顯示結果。

### `cut_extrude`

Source: `src/tools/feature_ops.py:544`

```python
cut_extrude(file_path: str | None = None, sketch_name: str | None = None, depth: float | None = None, through_all: bool = True, direction: str | None = 'blind', reverse: bool = False, flip_side: bool = False, optimize: bool = True) -> str
```

用草圖輪廓除料（Cut-Extrude）。

Args:
    file_path: 零件路徑；省略則用作用中文件。
    sketch_name: 輪廓草圖名稱；省略則用最後一個草圖。
    depth: 除料深度（公釐）；through_all=True 時忽略。
    through_all: 是否貫穿全部。
    direction: 非貫穿時的終止條件（blind / up_to_next / mid_plane）。
    reverse: 反向除料。
    flip_side: 反轉除料側（輪廓內外）。
    optimize: 最佳化幾何。

Returns:
    JSON 字串，含特徵名稱、實體數變化。

### `extrude`

Source: `src/tools/feature_ops.py:461`

```python
extrude(file_path: str | None = None, sketch_name: str | None = None, depth: float = 10.0, direction: str | None = 'blind', reverse: bool = False, draft_angle: float = 0.0, both_directions: bool = False, depth2: float = 0.0, merge: bool = True) -> str
```

把選取的草圖伸拉成實體（單位：公釐）。

Args:
    file_path: 零件路徑；省略則用作用中文件。
    sketch_name: 輪廓草圖名稱；省略則用最後一個草圖。
    depth: 伸拉深度（公釐）。
    direction: 終止條件，"blind"（盲深）/"through_all"（貫穿全部）/
        "up_to_next"（成形至下一面）/"mid_plane"（兩側對稱）。
    reverse: 反向伸拉。
    draft_angle: 拔模角度（度），0 表示不拔模。
    both_directions: 是否雙向伸拉。
    depth2: 第二方向深度（公釐，both_directions=True 時使用）。
    merge: 是否與相鄰實體合併。

Returns:
    JSON 字串，含特徵名稱、實體數變化；失敗會丟出 error。

### `list_model_features`

Source: `src/tools/feature_ops.py:584`

```python
list_model_features(file_path: str | None = None) -> str
```

列出零件的特徵樹（含型別、抑制狀態、實體數）。

### `revolve`

Source: `src/tools/feature_ops.py:505`

```python
revolve(file_path: str | None = None, sketch_name: str | None = None, angle: float = 360.0, axis: str | None = None, reverse: bool = False, both_directions: bool = False, merge: bool = True) -> str
```

把封閉草圖繞軸旋轉成實體（單位：度）。

輪廓必須是封閉的，而且**不可碰觸或跨越旋轉軸**。

Args:
    file_path: 零件路徑；省略則用作用中文件。
    sketch_name: 輪廓草圖名稱；省略則用最後一個草圖。
    angle: 旋轉角度（度，最大 360）。
    axis: 旋轉軸特徵名稱；省略時使用草圖中心線。
    reverse: 反向旋轉。
    both_directions: 是否雙向旋轉。
    merge: 是否與相鄰實體合併。

Returns:
    JSON 字串，含特徵名稱、實體數變化。

### `check_interference`

Source: `src/tools/interference_ops.py:195`

```python
check_interference(assembly_path: str | None = None, component_names: list[str] | None = None, include_coincident: bool = True) -> str
```

檢查組立件元件之間的干涉（重量／穿模）。

Args:
    assembly_path: 組立件路徑；省略則用作用中組立件。
    component_names: 要檢查的元件名稱清單；省略則檢查全部元件。
    include_coincident: True 時把「剛好面貼面」也算干涉。

Returns:
    JSON 字串，含干涉數量與每個干涉的元件／面資訊。

### `check_interference_between`

Source: `src/tools/interference_ops.py:216`

```python
check_interference_between(component_a: str, component_b: str, assembly_path: str | None = None) -> str
```

只檢查兩個指定元件之間的干涉。

Args:
    component_a: 第一個元件名稱（如 "plate_a-1"）。
    component_b: 第二個元件名稱（如 "plate_b-1"）。
    assembly_path: 組立件路徑；省略則用作用中組立件。

Returns:
    JSON 字串，含是否有干涉。

### `add_chamfer`

Source: `src/tools/modify_ops.py:538`

```python
add_chamfer(file_path: str | None = None, distance: float = 1.0, angle: float = 45.0, edge_indexes: list[int] | None = None, edge_filter: dict | None = None, chamfer_type: str = 'equal_distance', other_distance: float | None = None) -> str
```

對實體邊建立倒角（單位：公釐／度）。

Args:
    file_path: 零件路徑；省略則用作用中文件。
    distance: 倒角距離（公釐）。
    angle: 倒角角度（度），distance_angle 類型使用。
    edge_indexes: 邊索引清單（先用 list_model_edges 取得）。
    edge_filter: 邊的幾何篩選條件（axis/pick/count/min_size）。
    chamfer_type: "equal_distance"/"distance_angle"/"distance_distance"。
    other_distance: 第二個距離（公釐）；省略時等於 distance。

Returns:
    JSON 字串，含特徵名稱與選取摘要。

### `add_fillet`

Source: `src/tools/modify_ops.py:491`

```python
add_fillet(file_path: str | None = None, radius: float = 2.0, edge_indexes: list[int] | None = None, edge_filter: dict | None = None, face_indexes: list[int] | None = None, face_filter: dict | None = None, fillet_type: str = 'simple', propagate: bool = True) -> str
```

對實體邊或面建立圓角（單位：公釐）。

選取方式二選一：
- `edge_indexes`：邊索引清單（先用 list_model_edges 取得）
- `edge_filter`：幾何條件，如 {"axis": "z", "pick": "max", "count": 4}
  表示「z 最高的 4 條邊」
要對面做圓角則用 `face_indexes` / `face_filter`。

注意：所有邊共用同一個半徑；需要不同半徑請分次呼叫。

Args:
    file_path: 零件路徑；省略則用作用中文件。
    radius: 圓角半徑（公釐）。
    edge_indexes: 邊索引清單。
    edge_filter: 邊的幾何篩選條件（axis/pick/count/min_size）。
    face_indexes: 面索引清單（面圓角）。
    face_filter: 面的幾何篩選條件。
    fillet_type: "simple"（等半徑）/"face"（面圓角）/"full_round"。
    propagate: 是否沿相切面延伸。

Returns:
    JSON 字串，含特徵名稱與圓角定義讀回值。

### `add_shell`

Source: `src/tools/modify_ops.py:574`

```python
add_shell(file_path: str | None = None, thickness: float = 2.0, outward: bool = False, face_indexes: list[int] | None = None, face_filter: dict | None = None) -> str
```

把實體挖成薄殼（單位：公釐）。

指定要移出的面（開口）或不指定（完全中空密閉殼）。

Args:
    file_path: 零件路徑；省略則用作用中文件。
    thickness: 殼厚（公釐）。
    outward: True 向外加厚，False 向內挖薄（預設）。
    face_indexes: 要移出的面索引清單。
    face_filter: 要移出的面的幾何篩選條件，如
        {"axis": "z", "pick": "max", "count": 1} 表示頂面。

Returns:
    JSON 字串，含特徵名稱與實體數。

### `list_model_edges`

Source: `src/tools/modify_ops.py:602`

```python
list_model_edges(file_path: str | None = None) -> str
```

列出實體的所有邊（索引、中心、尺寸），供圓角／倒角選取。

### `list_model_faces`

Source: `src/tools/modify_ops.py:608`

```python
list_model_faces(file_path: str | None = None) -> str
```

列出實體的所有面（索引、中心、尺寸、是否平面），供薄殼／面圓角選取。

### `circular_pattern`

Source: `src/tools/pattern_ops.py:466`

```python
circular_pattern(file_path: str | None = None, feature_names: list[str] | None = None, count: int = 4, angle: float = 360.0, axis: str = '基準軸1', equal_spacing: bool = True, reverse: bool = False, geometry_pattern: bool = False) -> str
```

把特徵繞軸環狀複製（單位：度）。

軸必須是既有的基準軸／參考軸；請先用 insert_axis 建立。

Args:
    file_path: 零件路徑；省略則用作用中文件。
    feature_names: 要複製的特徵名稱清單；省略則複製最後一個特徵。
    count: 數量（含本體，至少 2）。
    angle: 總角度（度）。
    axis: 陣列軸名稱（如 "基準軸1"）。
    equal_spacing: 是否等角分布。
    reverse: 反轉方向。
    geometry_pattern: 使用幾何陣列。

Returns:
    JSON 字串，含特徵名稱與特徵數變化。

### `linear_pattern`

Source: `src/tools/pattern_ops.py:420`

```python
linear_pattern(file_path: str | None = None, feature_names: list[str] | None = None, count: int = 2, spacing: float = 20.0, direction: str = 'right', reverse: bool = False, count2: int = 0, spacing2: float = 0.0, direction2: str | None = None, geometry_pattern: bool = False) -> str
```

把特徵沿直線方向複製（單位：公釐）。

Args:
    file_path: 零件路徑；省略則用作用中文件。
    feature_names: 要複製的特徵名稱清單；省略則複製最後一個特徵。
    count: 第一方向數量（含本體，至少 2）。
    spacing: 第一方向間距（公釐）。
    direction: 方向參考，可用 "front"/"top"/"right"、
        基準面名稱或基準軸名稱。
    reverse: 反向複製。
    count2: 第二方向數量；0 表示單向。
    spacing2: 第二方向間距（公釐）。
    direction2: 第二方向參考（count2 >= 2 時必填）。
    geometry_pattern: 使用「幾何陣列」而非「特徵陣列」。

Returns:
    JSON 字串，含特徵名稱與特徵數變化。

### `mirror_features`

Source: `src/tools/pattern_ops.py:507`

```python
mirror_features(file_path: str | None = None, feature_names: list[str] | None = None, plane: str = 'right', mirror_body: bool = False, merge: bool = True, knit: bool = True) -> str
```

把特徵（或整個實體）鏡射到基準面另一側。

內部已經處理好選取 mark（特徵 mark 1、鏡射面 mark 2），
這是 SolidWorks 建立鏡射特徵的必要條件。

Args:
    file_path: 零件路徑；省略則用作用中文件。
    feature_names: 要鏡射的特徵名稱清單；省略則鏡射最後一個特徵。
    plane: 鏡射基準面，可用 "front"/"top"/"right" 或平面名稱。
    mirror_body: True 時改為鏡射整個實體。
    merge: 是否合併實體。
    knit: 是否與原有實體熔接成單一實體。

Returns:
    JSON 字串，含特徵名稱與特徵數變化。

### `insert_axis`

Source: `src/tools/refgeom_ops.py:537`

```python
insert_axis(file_path: str | None = None, references: list[str] | None = None, auto_size: bool = True) -> str
```

建立基準軸。

Args:
    file_path: 零件路徑；省略則用作用中文件。
    references: 參考名稱清單；給 2 個平面可建立兩面交線軸，
        給 1 個圓柱面則取軸心。省略時使用目前選取的幾何。
    auto_size: 自動調整軸長度。

Returns:
    JSON 字串，含新基準軸名稱。

### `insert_coordinate_system`

Source: `src/tools/refgeom_ops.py:592`

```python
insert_coordinate_system(file_path: str | None = None, origin: str | None = None, flip_x: bool = False, flip_y: bool = False, flip_z: bool = False) -> str
```

建立座標系統。

Args:
    file_path: 零件路徑；省略則用作用中文件。
    origin: 原點參考名稱（頂點或原點特徵）；省略則用目前選取。
    flip_x: 反轉 X 軸方向。
    flip_y: 反轉 Y 軸方向。
    flip_z: 反轉 Z 軸方向。

Returns:
    JSON 字串，含新座標系統名稱。

### `insert_ref_plane`

Source: `src/tools/refgeom_ops.py:516`

```python
insert_ref_plane(file_path: str | None = None, references: list[str] | None = None, distances: list[float] | None = None, angle: float | None = None) -> str
```

用 1~3 個參考建立基準面（通用版）。

Args:
    file_path: 零件路徑；省略則用作用中文件。
    references: 參考名稱清單（基準面／邊／點的名稱）。
    distances: 對應第一個參考的距離（公釐）。
    angle: 對應第一個參考的角度（度），與 distances 二選一。

Returns:
    JSON 字串，含新基準面名稱。

### `insert_ref_plane_angle`

Source: `src/tools/refgeom_ops.py:491`

```python
insert_ref_plane_angle(file_path: str | None = None, base_plane: str = 'front', angle: float = 30.0, edge_or_axis: str | None = None, reverse: bool = False) -> str
```

建立與既有基準面成指定角度的基準面（單位：度）。

Args:
    file_path: 零件路徑；省略則用作用中文件。
    base_plane: 來源基準面（front/top/right 或名稱）。
    angle: 角度（度）。
    edge_or_axis: 旋轉軸（邊或基準軸名稱）；未指定時用基準面預設軸。
    reverse: 反向。

Returns:
    JSON 字串，含新基準面名稱。

### `insert_ref_plane_offset`

Source: `src/tools/refgeom_ops.py:470`

```python
insert_ref_plane_offset(file_path: str | None = None, base_plane: str = 'front', distance: float = 50.0, reverse: bool = False) -> str
```

建立與既有基準面平行、等距偏移的基準面（單位：公釐）。

Args:
    file_path: 零件路徑；省略則用作用中文件。
    base_plane: 來源基準面，可用 "front"/"top"/"right" 或平面名稱。
    distance: 偏移距離（公釐）。
    reverse: 反向偏移。

Returns:
    JSON 字串，含新基準面名稱。

### `insert_ref_point`

Source: `src/tools/refgeom_ops.py:557`

```python
insert_ref_point(file_path: str | None = None, point_type: str = 'face_center', along_curve_type: str | None = 'distance', distance: float | None = None, count: int = 1, references: list[str] | None = None) -> str
```

建立參考點。

Args:
    file_path: 零件路徑；省略則用作用中文件。
    point_type: "face_center"/"arc_center"/"intersection"/"along_curve"/
        "projection"（舊名 curve_projection）/"point"（草圖點）。
    along_curve_type: along_curve 類型的定位方式
        （"distance"/"percent"/"even"）。
    distance: 定位距離（公釐）。
    count: 建立數量。
    references: 參考幾何名稱清單（多數類型需要先指定）。

Returns:
    JSON 字串，含新參考點名稱。

### `list_reference_geometry`

Source: `src/tools/refgeom_ops.py:617`

```python
list_reference_geometry(file_path: str | None = None) -> str
```

列出零件中的參考幾何（基準面／基準軸／參考點／座標系統）。

### `convert_sketch_entities`

Source: `src/tools/sketch_ops.py:806`

```python
convert_sketch_entities(edge_indices: list[int], file_path: str | None = None, chain: bool = False, inner_loops: bool = False) -> str
```

把模型邊線投影成目前草圖的轉換實體。

### `create_sketch`

Source: `src/tools/sketch_ops.py:706`

```python
create_sketch(plane: str = '前基準面', file_path: str | None = None) -> str
```

在指定基準面開啟空白草圖（不畫圖元）。

適合分段流程：create_sketch → model_sketch（省略 plane）→ finish_sketch。

### `finish_sketch`

Source: `src/tools/sketch_ops.py:718`

```python
finish_sketch(file_path: str | None = None) -> str
```

結束目前編輯中的草圖，使其成為可被特徵使用的輪廓。

### `fully_define_sketch`

Source: `src/tools/sketch_ops.py:823`

```python
fully_define_sketch(file_path: str | None = None, use_relations: bool = True, relations_to_apply: int = 0, use_dimensions: bool = True) -> str
```

自動加入關係與尺寸，使目前草圖完全定義。

### `list_sketches`

Source: `src/tools/sketch_ops.py:724`

```python
list_sketches(file_path: str | None = None) -> str
```

列出零件中的所有草圖與目前是否在草圖模式中。

### `model_sketch`

Source: `src/tools/sketch_ops.py:665`

```python
model_sketch(file_path: str | None = None, plane: str | None = None, rectangles: list[list[float]] | None = None, lines: list[list[float]] | None = None, circles: list[list[float]] | None = None, centerlines: list[list[float]] | None = None, polygon: list[list[float]] | None = None, finish: bool = True) -> str
```

在零件上建立草圖並繪製圖元（座標單位：公釐）。

Args:
    file_path: 零件路徑；省略則用作用中文件。
    plane: 基準面名稱，可用 "前基準面"/"上基準面"/"右基準面"
        或別名 "front"/"top"/"right"，也可以是既有基準面名稱（如 "平面1"）。
        已在草圖中時可省略（會沿用目前草圖）。
    rectangles: 矩形清單，每個是 [x1, y1, x2, y2]（對角點）。
    lines: 線段清單，每個是 [x1, y1, x2, y2]。
    circles: 圓清單，每個是 [cx, cy, r] 或 [cx, cy, r, nx, ny]。
    centerlines: 中心線清單，每個是 [x1, y1, x2, y2]。
    polygon: 多邊形頂點清單 [[x1,y1],[x2,y2],...]，會自動閉合。
    finish: True 直接結束草圖；False 保持編輯狀態（分段繪製用）。

Returns:
    JSON 字串，含建立的圖元、草圖名稱與警告。

### `offset_sketch`

Source: `src/tools/sketch_ops.py:745`

```python
offset_sketch(segment_indices: list[int], distance: float, file_path: str | None = None, both_directions: bool = False, chain: bool = True, cap_ends: int = 0, construction: int = 0, add_dimensions: bool = False) -> str
```

偏移選取的草圖圖元；distance 單位為 mm，正負值控制方向。

### `sketch_chamfer`

Source: `src/tools/sketch_ops.py:787`

```python
sketch_chamfer(segment_indices: list[int], distance: float, file_path: str | None = None, other_distance: float | None = None, chamfer_type: int = 0) -> str
```

在兩個草圖圖元間建立倒角；距離單位為 mm。

### `sketch_fillet`

Source: `src/tools/sketch_ops.py:770`

```python
sketch_fillet(segment_indices: list[int], radius: float, file_path: str | None = None, constrained_corners: int = 0) -> str
```

在兩個草圖圖元間建立圓角；radius 單位為 mm。

### `trim_sketch`

Source: `src/tools/sketch_ops.py:730`

```python
trim_sketch(segment_index: int, point: list[float], file_path: str | None = None, option: int = 0) -> str
```

修剪正在編輯的草圖圖元；point 為修剪位置 [x,y]（mm，草圖座標）。

option 0（預設，最近）：修剪 point 附近的圖元，segment_index 不使用。
option 3（圖元到點）：把 segment_index 指定的圖元修剪到 point。


## Tier 4 — Output and integration

### `batch_export`

Source: `src/tools/tier4_ops.py:654`

```python
batch_export(file_paths: list[str], output_dir: str, format: str, overwrite: bool = False, continue_on_error: bool = True) -> str
```

逐檔開啟並批次輸出；只關閉本工具自行開啟的 SolidWorks 文件。

### `check_external_references`

Source: `src/tools/tier4_ops.py:702`

```python
check_external_references(file_path: str | None = None) -> str
```

唯讀列出外部參考及 broken/dangling 狀態，不斷開任何參考。

### `export_to_format`

Source: `src/tools/tier4_ops.py:615`

```python
export_to_format(format: str, file_path: str | None = None, output_path: str | None = None, output_dir: str | None = None, overwrite: bool = False) -> str
```

輸出 STEP/IGES/DXF/DWG/STL/Parasolid；格式由副檔名驅動。

### `pack_and_go`

Source: `src/tools/tier4_ops.py:673`

```python
pack_and_go(file_path: str, destination: str, include_drawings: bool = True, include_simulation: bool = False, include_toolbox: bool = False, include_suppressed: bool = True, flatten: bool = True, prefix: str = '', suffix: str = '', overwrite: bool = False) -> str
```

收集組立件／零件及參考文件到資料夾或 ZIP。

### `print_drawing`

Source: `src/tools/tier4_ops.py:629`

```python
print_drawing(file_path: str | None = None, printer: str = '', output_path: str | None = None, pages: list[list[int]] | None = None, copies: int = 1, scope: str = 'all', high_quality: bool = True, physical_print: bool = False) -> str
```

列印工程圖。預設只輸出到檔案；實體列印需 physical_print=True。
