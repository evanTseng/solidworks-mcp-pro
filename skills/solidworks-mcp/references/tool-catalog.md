# 工具目錄（依用途分類）

完整簽章見 server repo 的 `docs/tool-reference.md`。這裡只列「怎麼選工具、單位、會踩的地雷」。
標 **[Active]** 的工具只操作作用中文件，沒有 `file_path` 參數。

## 文件生命週期

| 工具 | 用途與注意事項 |
|---|---|
| `list_open_documents` | 連線測試＋列出已開文件。每個 session 先呼叫 |
| `open_document(file_path)` | 開檔；已開啟則沿用並**啟用**。也是切回某文件的方法 |
| `close_document(file_path)` | 關閉文件。不會存檔；有未存變更時先問使用者 |
| `create_part(output_path, overwrite=false)` | 建立並**立即存檔**空白零件，之後建模工具都可用這個路徑 |
| `create_assembly(output_path, overwrite=false)` | 同上，組立件 |
| `create_drawing(template_path?, paper_size="A3")` | 建立工程圖（**未存檔、沒有路徑**）。需 `.drwdot` 範本。紙張：A4（橫）/A4V（直）/A3/A2/A1/A0；建立後用 `list_sheets_and_views` 確認 `size`（舊版 server 的 A3 會建成 A2） |
| `save_document(file_path?, output_path?, overwrite=false, rebuild=true)` | 存 Part/Assembly/Drawing，或另存新檔 |
| `rebuild_document(file_path?, top_only=false)` | 重建但不存檔 |

## 唯讀查詢（隨時安全可用）

| 工具 | 回傳 |
|---|---|
| `get_document_info(file_path?)` | 類型、組態、是否需重建、錯誤特徵。開工前先看有沒有錯誤特徵 |
| `get_bounding_box(file_path?)` | 外框與中心，**公尺**（模型座標） |
| `get_mass_properties(file_path?, config?)` | 質量 kg、體積 m³、面積 m²、重心 m |
| `get_custom_properties(file_path?, config?)` | 自訂屬性（每組態） |
| `list_sheets_and_views(file_path?)` | 圖頁、**視圖實際名稱**、比例、每個視圖的尺寸數 |
| `list_views_detail(file_path?, sheet_name?)` | 視圖類型、比例、參考模型、註記數 |
| `get_feature_tree(doc_name?, include_all=false)` | 特徵樹；組立件可看元件名稱。`doc_name` 區分大小寫 |
| `read_assembly_mates(part_name)` | 元件的配合，`part_name` 如 `bracket-1` |
| `measure(entities, file_path?)` | 兩實體距離/角度，實體如 `"Line1@Sketch1"`、`"face:0"` |
| `check_external_references(file_path?)` | 外部參考與缺檔狀態，不會斷開參考 |

## 工程圖：視圖 [Active]

| 工具 | 單位 / 注意事項 |
|---|---|
| `insert_standard_views_aligned(source_doc)` | 第一角法前/上/右三視圖，有投影關聯、自動比例。不回傳位置。語系無關，**首選** |
| `insert_standard_views(source_doc, views?, scale?, paper_size)` | 獨立視圖（無投影關聯）。`scale=2` → 1:2，回傳每個視圖的**圖紙位置（mm）**與 `scale`，失敗列在 `warnings`。中文視角名稱，英文版 SW 可能失敗 |
| `insert_custom_view(source_doc, view_name? \| orientation?, position?, scale?, display_mode)` | `orientation={"x":度,"y":度,"z":度}` 語系無關。position mm，scale 為分母 |
| `insert_section_view(parent_view, section_line, label, position?, scale?)` | `section_line={"start":{"x","y"},"end":{"x","y"}}`，**圖紙絕對 mm**，必須穿過父視圖幾何 |
| `insert_detail_view(parent_view, center, radius, label, scale=2, position?)` | center/radius 圖紙 mm；`scale=2` → **2:1** |

## 工程圖：尺寸與標註 [Active]

| 工具 | 注意事項 |
|---|---|
| `insert_model_dimensions(view_name?, dimension_type="all")` | 匯入模型尺寸。回報數量；**0 個**通常代表零件沒有參數化尺寸（匯入幾何） |
| `auto_add_reference_dimensions(view_name?, phase="all", offset_mm=15)` | 無參數尺寸時用：`bbox` 外形、`circles` 圓、`all` |
| `probe_drawing_edges(view_name?)` | 邊線 `index`、`type`(line/circle/arc/other)、`midpoint`、`length`、`radius_mm`（mm，模型座標投影） |
| `add_dimension(view_name, edge1, edge2?, dimension_type, text_position?)` | `edge = {"index", "x", "y"}`，x/y 用 probe 的 `midpoint`。index 與座標差 >0.5 mm 會改用最近邊（2 mm 內），否則報錯 |
| `insert_balloon(view_name, component?, style, auto_layout)` | 組立件視圖。`component` 部分比對、不分大小寫 |
| `insert_bom_table(view_name, x, y, drawing_name?)` | 只有頂層 BOM。x/y **mm**。view 必須參考組立件 |

## 工程圖：補完（有 file_path，座標多為公尺）

| 工具 | 單位 / 注意事項 |
|---|---|
| `set_sheet_properties(scale_num, scale_den, paper_size, title_block, revision_table, revision_position, revision_value)` | 圖頁比例只影響沿用圖頁比例的視圖。`paper_size` 用 A4（橫）/A4V（直）/A3/A2/A1/A0，以回傳的 `state.paper_size` 尺寸為準。`title_block="*"` 全部註記；修訂表要給 `revision_value="A"` 才有第一版 |
| `add_center_lines_and_marks(view_name?, max_marks=50)` | 自動中心記號；2 個以上孔才有連接中心線 |
| `add_datum_and_gtol(view_name, datum_letters, gtol_text)` | 乾淨視圖較穩，先做 |
| `add_surface_finish(view_name, roughness="Ra 3.2")` | 放在視圖第一條邊 |
| `add_weld_symbol(view_name, weld_type, size, length)` | 放在視圖第一條邊 |
| `add_hole_callouts(view_name, edge_indices?, max_callouts)` | 必須在 `insert_hole_table` **之後** |
| `insert_hole_table(view_name, x, y, tag="A")` | **公尺**。同一視圖已有孔標註時不會建立 |
| `add_note(text, x, y, angle, attach_to_edge, view_name)` | **公尺**，圖紙左下為原點 |
| `add_revision_symbol(view_name, count, x, y, spacing)` | **公尺**。先建修訂表 |
| `add_multi_jog_leader(view_name, points=[[x,y,z],...])` | **公尺** |
| `add_stacked_balloon(view_name, edge_indices, ...)` | 堆疊氣球 |
| `list_balloons` / `edit_balloon_properties(balloon_index, text, style, size)` | 先 list 取 index。list 為空不代表沒有氣球（看 warnings） |
| `insert_general_table(x, y, rows, columns, title)` | **公尺**，x/y 為表格左上角 |
| `list_tables` / `sort_bom_table(table_index, column_index, ascending, sort_method)` / `export_table(output_path, export_format)` | 先 list 取 index；只能匯出本 server 建立的表格 |
| `create_auxiliary_view(reference_view, edge_index, x, y, edge_count=3)` | **公尺**；`edge_count` 要 >1 才會成功 |
| `create_break_view(view_name, direction, horizontal_positions \| vertical_positions)` | 兩條中斷線位置，**公尺**、圖紙絕對座標，要在視圖外框內 |
| `crop_view(view_name, crop_type, profile_points?)` | **公尺**；省略 profile 會自動內縮矩形 |
| `create_break_out_section(view_name, depth, profile_points?)` | 深度與輪廓**公尺** |

## 截圖與輸出

| 工具 | 注意事項 |
|---|---|
| `capture_drawing(resolution="low")` [Active] | 回傳圖片路徑（實測 30 KB 的圖也回路徑）。截的是目前視窗，不一定涵蓋整張圖紙 |
| `capture_view(views?, doc_name?, resolution, orientation?)` | 3D 模型多角度截圖。`doc_name` 傳**完整路徑**或省略；傳檔名會失敗。沒有實體的零件只會拍到背景 |
| `capture_view_oriented(doc_name, pitch_deg, yaw_deg, roll_deg)` | 任意相機角度、保持著色 |
| `save_as_pdf(output_path?)` [Active] | 省略路徑存到 server 共享資料夾 |
| `save_drawing(file_path?)` [Active] | 新工程圖第一次存必須給 `file_path`（`.slddrw`） |
| `export_to_format(format, file_path?, output_path? \| output_dir?, overwrite=false)` | step/stp、iges/igs、stl、x_t/x_b、dxf、dwg。成功但沒檔案會視為失敗 |
| `batch_export(file_paths, output_dir, format, continue_on_error=true)` | 依序處理，只關它自己開的文件 |
| `print_drawing(file_path, printer, output_path, pages, physical_print=false)` | 實體列印要使用者確認 |
| `pack_and_go(file_path, destination, flatten=true)` | prefix/suffix 必須空白；同名檔會中止 |

## 建模：草圖（mm）

| 工具 | 注意事項 |
|---|---|
| `create_sketch(plane, file_path?)` | **明確傳** `plane="front"/"top"/"right"` 或基準面名稱 |
| `model_sketch(plane?, rectangles, lines, circles, centerlines, polygon, finish=true)` | `rectangles=[[x1,y1,x2,y2]]` 對角點；`circles=[[cx,cy,r]]` 半徑；`polygon=[[x,y],...]` 自動閉合；分段繪製用 `finish=false` |
| `trim_sketch(segment_index, point, option=0)` | point 為草圖座標 mm |
| `offset_sketch(segment_indices, distance)` | 正負值控制方向 |
| `sketch_fillet(segment_indices, radius)` | 兩個圖元之間 |
| `sketch_chamfer(segment_indices, distance, chamfer_type)` | 等距倒角用 `chamfer_type=2` |
| `convert_sketch_entities(edge_indices)` | 模型邊投影到草圖 |
| `fully_define_sketch()` | 自動加關係與尺寸 |
| `finish_sketch()` | 建特徵前必須結束草圖 |
| `list_sketches()` | 草圖清單與是否在草圖模式 |

## 建模：特徵（mm / 度）

| 工具 | 注意事項 |
|---|---|
| `extrude(sketch_name?, depth, direction="blind", both_directions, depth2, draft_angle, merge)` | direction：blind / through_all / up_to_next / mid_plane。省略 sketch_name 用最後一個草圖 |
| `cut_extrude(sketch_name?, depth?, through_all=true, direction, flip_side)` | 預設**貫穿**；要盲孔設 `through_all=false` + `depth` |
| `revolve(sketch_name?, angle=360, axis?)` | 需中心線或基準軸；輪廓不能碰軸 |
| `add_fillet(radius, edge_indexes \| edge_filter, face_indexes \| face_filter)` | 同次只能一個半徑 |
| `add_chamfer(distance, edge_indexes \| edge_filter, chamfer_type, angle, other_distance)` | |
| `add_shell(thickness, face_indexes \| face_filter, outward=false)` | 指定移除的開口面；不給就是密閉中空 |
| `mirror_features(feature_names?, plane="right", mirror_body)` | 取代陣列的主要方式 |
| `linear_pattern` / `circular_pattern` | **SW 2024 COM 無法建立**，不要用 |
| `list_model_features` / `list_model_edges` / `list_model_faces` | 每個特徵後重新呼叫。`list_model_edges` 不列整圓邊（孔），孔用 `list_model_faces` 的圓柱面（`planar=false`） |

`edge_filter` / `face_filter` 格式：`{"axis": "x|y|z", "pick": "max|min", "count": 層數, "min_size": mm}`。
`count` 是「幾何中心座標的層數」。20 mm 方塊的邊中心 z 值只有 0、10、20 三層，
`{"axis":"z","pick":"max","count":1}` = 頂面 4 條邊；`count=2` = 頂面 4 條 + 4 條垂直邊。

## 建模：參考幾何

| 工具 | 注意事項 |
|---|---|
| `insert_ref_plane_offset(base_plane, distance)` | mm |
| `insert_ref_plane_angle(base_plane, angle, edge_or_axis?)` | 度 |
| `insert_ref_plane(references, distances \| angle)` | 通用版，1~3 個參考 |
| `insert_axis(references)` | 2 個平面取交線，或 1 個圓柱面取軸心 |
| `insert_ref_point(point_type, references, distance)` | face_center / arc_center / intersection / along_curve / projection |
| `insert_coordinate_system(origin)` | |
| `list_reference_geometry()` | 取得新基準面/軸的實際名稱 |

## 組立件（mm）

| 工具 | 注意事項 |
|---|---|
| `add_component(part_path, assembly_path?, x, y, z, fix)` | 會自動開/關零件。回傳元件名稱（如 `plate-1`） |
| `insert_components(parts=[{"path","x","y","z","fix"}])` | 批次加入 |
| `fix_components(component_names, fix=true)` | 第一個元件通常要固定 |
| `add_mate(mate_type, references, align, flip, distance, angle)` | references 剛好 2 個，零件 `list_model_faces` 的索引可直接用（`"plate-1.face:6"`）；mate_type：coincident / concentric / parallel / perpendicular / tangent / distance / angle / symmetric / lock。成功時 `error_text` 也顯示「未知錯誤」，看 `mate_count_after` |
| `check_interference(component_names?, include_coincident=true)` | 全組立干涉；`include_coincident=false` 排除面貼面 |
| `check_interference_between(component_a, component_b)` | 兩元件 |
| `create_exploded_view` / `show_exploded_view` / `list_explode_steps` | 只能建空爆炸視圖，不能加步驟 |
| `explode_demo_by_transform(component_names?, displacement, axis)` | 實際移動元件；**保存回傳 `components`** |
| `restore_explode_demo(transforms)` | 傳入上面保存的 `components` |

## 診斷

| 工具 | 用途 |
|---|---|
| `probe_display_api()` | 截圖顯示模式問題時才用，唯讀 |
