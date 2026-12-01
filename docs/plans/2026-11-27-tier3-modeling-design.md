# Tier 3 建模寫入類 Tools — 設計

## 概述

Tier 3 補齊「從零建出一個零件、再把零件組成組立件」的寫入能力。
Tier 0~2 只讀不寫（查詢、出圖），Tier 3 是第一個會**修改模型本身**的層級。

新增 7 個模組、33 個 tool，總數由 49 增加到 82：

| 模組 | 職責 | tool 數 |
|---|---|---|
| `src/tools/sketch_ops.py` | 草圖建立與圖元繪製 | 4 |
| `src/tools/feature_ops.py` | 伸長／旋轉／除料 | 4 |
| `src/tools/modify_ops.py` | 圓角／倒角／薄殼、邊面列舉 | 5 |
| `src/tools/pattern_ops.py` | 直線陣列／環狀陣列／鏡射 | 3 |
| `src/tools/refgeom_ops.py` | 參考平面／軸／點／座標系 | 7 |
| `src/tools/assembly_ops.py` | 插入元件／結合／爆炸視圖 | 8 |
| `src/tools/interference_ops.py` | 干涉檢查 | 2 |

另新增兩個共用模組：

- `src/sw_binding.py` — early-binding 層。`gencache.EnsureDispatch` 在本機
  **永遠失敗**（`This COM object can not automate the makepy process`），
  late-binding 下多數建模 API 不可用，因此直接載入 typelib 已產生的
  `win32com.gen_py` 模組，用 `QueryInterface(IID_IDispatch)` 換成早期繫結介面。
- `src/tools/model_common.py` — 建模類共用的零件／特徵／幾何存取。

## 核心設計：early-binding 層

### 為什麼不能只用 late-binding

`gencache.EnsureDispatch("SldWorks.Application")` 會拋
`This COM object can not automate the makepy process`，`sw_connection._init_com`
一律退回 `win32com.client.Dispatch`。late-binding 下：

- 成員一律當屬性讀，分不出「方法」與「屬性」
- 多載（overload）無法解析，`FeatureExtrusion3` 這種 23 參數的 API 直接失效
- 取回的物件仍是 `CDispatch`，無法列舉特徵樹

### 解法

```python
from win32com.client import makepy          # 注意：不是 wincom.makepy
makepy.GenerateFromTypeLibSpec("SldWorks")  # 產生 gen_py 快取

# gen_py 模組名 = LIBID 去掉大括號 + "x0" + "x{major}x{minor}"
# 83A33D31-27C5-11CE-BFD4-00400513BB57 → x0x32x0（SW 2024 SP5, RevisionNumber 32.5.0）
import win32com.gen_py.83A33D31_27C5_11CE_BFD4_00400513BB57x0x32x0 as M
```

`sw_binding.bind(obj, M.IFeature)` 的實作：

```python
if obj is None:
    return None
return iface(obj._oleobj_.QueryInterface(pythoncom.IID_IDispatch))
```

`bind(None, ...)` 回傳 `None`，讓呼叫端可以安全地串接。

### 已繫結 vs 未繫結

| 物件 | 狀態 |
|---|---|
| `Extension` / `FeatureManager` / `SketchManager` / `SelectionManager` | `IModelDoc2` 取回時已繫結 |
| `doc.FirstFeature()` / `FeatureByPositionReverse()` | 回傳 late-bound `CDispatch`，**必須 `bind(f, M.IFeature)`** |
| `IPartDoc.GetBodies2(0, True)` | 回傳已繫結 `IBody2` |
| `IEdge` / `IFace2` | 沒有 `Select2`，要 `bind(e, M.IEntity)` 才能選取 |

`sw_binding.select()` 已封裝「重新繫結成 `IEntity` 再 `Select2(append, mark)`」。

## Tool 定義

### 1. 草圖（`sketch_ops.py`）

#### model_sketch

```
model_sketch(file_path=None, plane=None, rectangles=None, lines=None,
             circles=None, centerlines=None, polygon=None, finish=True)
```

- `plane`：基準面別名（`front` / `top` / `right`）或中文名（前基準面…）
- `rectangles`：`[[x1, y1, x2, y2], ...]`（mm，另可給 z）
- `lines`：`[[x1, y1, x2, y2], ...]`
- `circles`：`[[cx, cy, r], ...]`
- `centerlines`：同 `lines`，但建成建構線
- `polygon`：`{"sides": 6, "x": 0, "y": 0, "r": 25}`

#### create_sketch / finish_sketch / list_sketches

`create_sketch(plane='前基準面', file_path=None)` 只進入草圖模式不畫東西；
`finish_sketch(file_path=None)` 退出草圖模式；`list_sketches` 列出所有草圖。

#### 回傳格式

```json
{
  "file_path": "C:\\...\\part.SLDPRT",
  "source": "open",
  "plane": "上基準面",
  "sketch": "草圖1",
  "segment_count": 8,
  "segments": [
    {"kind": "rectangle", "index": 0},
    {"kind": "line", "index": 4}
  ],
  "active_sketch": false,
  "warnings": []
}
```

#### COM API 路徑

```
1. IModelDoc2.ClearSelection2(True)
2. 選基準面：IModelDoc2.Extension.SelectByID2(name, "PLANE", 0,0,0, False, 0, None, 0)
   或 IFace2/IEntity.Select2(False, 0)
3. IModelDoc2.SketchManager.InsertSketch(True)   ← 成功時回傳 None！
4. 用 IModelDoc2.GetActiveSketch2() 判斷是否真的進入草圖模式
5. ISketchManager.CreateCornerRectangle / CreateLine / CreateCircleByRadius
   / CreateCenterLine
6. ISketchManager.InsertSketch(True)              ← 退出草圖模式
```

### 2. 特徵（`feature_ops.py`）

```
extrude(file_path=None, sketch_name=None, depth=10.0, direction='blind',
        reverse=False, draft_angle=0.0, both_directions=False,
        depth2=0.0, merge=True)

revolve(file_path=None, sketch_name=None, angle=360.0, axis=None,
        reverse=False, both_directions=False, merge=True)

cut_extrude(file_path=None, sketch_name=None, depth=None, through_all=True,
            direction='blind', reverse=False, flip_side=False, optimize=True)

list_model_features(file_path=None)
```

`direction`：`blind`（盲深）／`through_all`（貫穿）／`up_to_next` 等，
對照 `END_CONDITIONS`。

#### COM API 路徑

```
1. 選草圖（找不到就用最後一個草圖特徵）
2. IFeatureManager.FeatureExtrusion3(...)   ← 23 個參數
   Root 第一個參數 Sd 要給 True
3. 除料用 IFeatureManager.FeatureCut4(...)  ← 27 個參數
   Root 第一個參數 Sd **必須給 False**（給 True 會靜默回傳 None）
4. 旋轉用 IFeatureManager.FeatureRevolve2(...)  ← 20 個參數，角度用弧度
5. list_model_features 走 sw_binding.feature_list() 逐節點列舉
```

#### 回傳格式

```json
{
  "file_path": "C:\\...\\part.SLDPRT",
  "source": "open",
  "operation": "extrude",
  "created": true,
  "feature": "填料-伸長1",
  "depth_mm": 20.0,
  "direction": "blind",
  "body_count": 1,
  "body_count_before": 0,
  "warnings": []
}
```

### 3. 修改（`modify_ops.py`）

```
add_fillet(file_path=None, radius=2.0, edge_indexes=None, edge_filter=None,
           face_indexes=None, face_filter=None, fillet_type='simple',
           propagate=True)

add_chamfer(file_path=None, distance=1.0, angle=45.0, edge_indexes=None,
            edge_filter=None, chamfer_type='equal_distance',
            other_distance=None)

add_shell(file_path=None, thickness=2.0, outward=False,
          face_indexes=None, face_filter=None)

list_model_edges(file_path=None)
list_model_faces(file_path=None)
```

#### 幾何篩選 `edge_filter` / `face_filter`

```json
{"axis": "z", "pick": "max", "count": 1, "min_size": 0.5}
```

- `axis`：`x` / `y` / `z`，比較包圍盒中心
- `pick`：`max`（靠正向端）／`min`
- `count`：最多取幾個**不同中心值**
- `min_size`：最小尺寸（mm），濾掉太小的邊／面

`count` 的語意是「不同中心值」而不是「實體個數」。方塊的 12 條邊只有
`Z=0` 與 `Z=20` 兩層中心值，所以 `count=4` 與 `count=1` 同效（都只取最上層），
`count=2` 才會兩層全選。這點在 `_pick_predicate` 的 docstring 有寫明。

#### COM API 路徑

```
圓角：
  IFace2 / IEdge 先 bind 成 IEntity 再 Select2(False, 0)
  IModelDoc2.FeatureFillet3(Radius, PropagateToFace, Ftyp, OverflowType,
                            ConicRhoType, Options, Radii, SetBack,
                            RollAlongEdges)            ← 9 參數，回傳錯誤碼
  ⚠ IFeatureManager.FeatureFillet3（14 參數）在 SW 2024 SP5 一律回傳 None
    且不建特徵，不要用。

倒角：
  IFeatureManager.InsertFeatureChamfer(Options, ChamferType, Width, Angle,
                                       OtherDist, VertexChamDist1,
                                       VertexChamDist2, VertexChamDist3)
  ⚠ 只掛在 IFeatureManager，IModelDoc2 上沒有（會拋 AttributeError）。

薄殼：
  IModelDoc2.InsertFeatureShell(Thickness, Outward)   ← 2 參數
  ⚠ 成功時回傳 None，要看特徵數前後差。
```

#### 邊包圍盒

`IEdge` **沒有 `GetBox`**（只有 `IFace2` 有）。`sw_binding.bounding_box` 會退回
`_edge_box`：先試 `GetStartVertex()` / `GetEndVertex()` → `IVertex.GetPoint()`，
封閉邊（圓）兩端都回 `None` 時再退回 `IEdge.GetCurveParams()` 前 6 個浮點數。

### 4. 陣列與鏡射（`pattern_ops.py`）

```
linear_pattern(file_path=None, feature_names=None, count=2, spacing=20.0,
               direction='right', reverse=False, count2=0, spacing2=0.0,
               direction2=None, geometry_pattern=False)

circular_pattern(file_path=None, feature_names=None, count=4, angle=360.0,
                 axis='基準軸1', equal_spacing=True, reverse=False,
                 geometry_pattern=False)

mirror_features(file_path=None, feature_names=None, plane='right',
                mirror_body=False, merge=True, knit=True)
```

#### 選取 mark 約定

| mark | 用途 |
|---|---|
| 1 | 要複製／鏡射的種子特徵 |
| 2 | 方向參考、旋轉軸、鏡射面 |

#### COM API 路徑

```
鏡射（可用）：
  IFeatureManager.InsertMirrorFeature2(BMirrorBody, BGeometryPattern,
                                       BMerge, BKnit, ScopeOptions)  ← 5 參數

直線陣列（本機不可用）：
  IFeatureManager.FeatureLinearPattern5(...)   ← 22 參數
環狀陣列（本機不可用）：
  IFeatureManager.FeatureCircularPattern5(...) ← 14 參數
```

### 5. 參考幾何（`refgeom_ops.py`）

```
insert_ref_plane_offset(file_path=None, base_plane='front', distance=50.0,
                        reverse=False)
insert_ref_plane_angle(file_path=None, base_plane='front', angle=30.0,
                       edge_or_axis=None, reverse=False)
insert_ref_plane(file_path=None, references=None, distances=None, angle=None)
insert_axis(file_path=None, references=None, auto_size=True)
insert_ref_point(file_path=None, point_type='face_center',
                 along_curve_type='distance', distance=None, count=1,
                 references=None)
insert_coordinate_system(file_path=None, origin=None, flip_x=False,
                         flip_y=False, flip_z=False)
list_reference_geometry(file_path=None)
```

#### COM API 路徑

```
偏移基準面：IModelDoc2.CreatePlaneAtOffset3(Val, FlipDir, AutoSize)
角度基準面：IModelDoc2.CreatePlaneAtAngle3(Val, FlipDir, AutoSize)
一般基準面：IFeatureManager.InsertRefPlane(...)     ← 6 參數
基準軸：    IModelDoc2.InsertAxis2(AutoSize)  ← 回傳 True/False，不是特徵！
           選取要先做好（例如 上基準面 + 右基準面 → 基準軸1），
           之後再從特徵樹撈 RefAxis 節點。
參考點：    IFeatureManager.InsertReferencePoint(...)
座標系：    IFeatureManager.InsertCoordinateSystem(XFlip, YFlip, ZFlip)
```

### 6. 組立件（`assembly_ops.py`）

```
add_component(part_path, assembly_path=None, x=0.0, y=0.0, z=0.0,
              fix=False, config_name=None)
insert_components(parts, assembly_path=None)
fix_components(component_names, assembly_path=None, fix=True)
add_mate(mate_type, references, assembly_path=None, align='closest',
         flip=False, distance=None, angle=None, lock_rotation=False)
create_exploded_view(assembly_path=None)
show_exploded_view(assembly_path=None, name=None, show=True)
list_explode_steps(assembly_path=None)
explode_demo_by_transform(component_names=None, assembly_path=None,
                          displacement=30.0, axis='z')
```

`mate_type` 對照 `MATE_TYPES`：`coincident` / `parallel` / `perpendicular` /
`tangent` / `concentric` / `distance` / `angle` / `lock`。
`references` 是 2 個 `{"component": ..., "entity": ...}`。

#### COM API 路徑

```
插入元件：
  IAssemblyDoc.AddComponent5(CompName, ConfigOption, NewConfigName,
                             UseConfigForPartReferences, ExistingConfigName,
                             X, Y, Z)               ← 7 參數
  ⚠ 零件必須**已經開啟**，否則靜默回傳 None。add_component 會先開零件。

固定／浮動：
  IAssemblyDoc.FixComponent() / UnfixComponent()   ← 0 參數，作用在選取上

結合：
  IAssemblyDoc.AddMate5(...)                       ← 14 個參數
  回傳 (IMate2, ErrorStatus)；不要多塞 ErrorStatus 參數

干涉：
  IAssemblyDoc.ToolsCheckInterference2(NumComponents, LpComponents,
                                       CoincidentInterference)
  LpComponents 必須是 VARIANT(VT_ARRAY|VT_DISPATCH, [c._oleobj_, ...])，
  傳 Python tuple 會得到 -2147353113「記憶體已鎖定」。

爆炸視圖：
  IAssemblyDoc.CreateExplodedView()                ← 0 參數，可用
  IAssemblyDoc.ShowExploded2(bool, name)
  IAssemblyDoc.GetExplodedViewCount() / GetExplodedViewNames()
  ⚠ 逐階建立（AddExplodeStep2 / AddRadialExplodeStep /
    EditExplodeParameters / AutoExplode）在本機全部失敗，只能建立
    「空的」爆炸視圖。要做出視覺效果請用 explode_demo_by_transform。
```

### 7. 干涉（`interference_ops.py`）

```
check_interference(assembly_path=None, component_names=None,
                   include_coincident=True)
check_interference_between(component_a, component_b, assembly_path=None)
```

## 回傳格式（共通）

所有建模 tool 都回傳同樣的骨架：

```json
{
  "file_path": "C:\\...\\x.SLDPRT",
  "source": "open",
  "operation": "<tool 名>",
  "created": true,
  "feature": "圓角1",
  "warnings": []
}
```

`source` 由 `sw_docs.resolve_document` 提供（`open` / `active`）。
`created` 一律以**特徵數前後差**為準，不看 API 回傳值。

單位：所有 tool **接收與回傳都是 mm / 度**，內部乘 `MM = 0.001`
與 `math.radians` 轉成公尺／弧度。

## 列舉對照表

### `swEndConditions_e`（伸長終止條件）

| 值 | 回傳字串 |
|---|---|
| 0 | blind |
| 1 | through_all |
| 2 | up_to_next |
| 3 | up_to_vertex |
| 4 | offset_from_surface |
| 5 | mid_plane |
| 6 | up_to_body |
| 7 | up_to_surface |

### `swFeatureFilletType_e`

| 值 | 回傳字串 |
|---|---|
| 0 | simple |
| 1 | variable |
| 2 | face |
| 3 | full_round |

### `swFeatureChamferType_e`

| 值 | 回傳字串 |
|---|---|
| 0 | equal_distance |
| 1 | distance_angle |
| 2 | distance_distance |
| 3 | vertex |

### `swMateType_e`

| 值 | 回傳字串 |
|---|---|
| 0 | coincident |
| 1 | concentric |
| 2 | perpendicular |
| 3 | parallel |
| 4 | tangent |
| 5 | distance |
| 6 | angle |
| 10 | gear |
| 13 | cam_follower |
| 16 | lock |
| 17 | symmetric |
| 22 | width |

### 系統特徵型別（`SYSTEM_FEATURE_TYPES`，不列為建模特徵）

`MaterialFolder`、`DocsFolder`、`RefPlane`、`FavoriteFolder`、
`LiveSectionFolder`、`SolidBodyFolder`、`HistoryFolder`、`MateGroup`、
`CommentsFolder`、`Reference`、`InkMarkupFolder`、`CoordinateSystem`、
`SelectionSetFolder`、`RefAxis`、`SurfaceBodyFolder`、`EnvFolder`、
`DetailCabinet`、`OriginProfileFeature`、`SensorFolder`、`EqnFolder`

### 基準面別名

| 別名 | zh-TW 實際名稱 |
|---|---|
| front / 前 | 前基準面 |
| top / 上 | 上基準面 |
| right / 右 | 右基準面 |

英文名稱直接查會失敗，別名表會轉成中文名。

## 錯誤處理

- 文件型別不符（對零件呼叫組立件 tool 等）→ `SWError`
- 找不到草圖／特徵／參考幾何 → `SWError`，訊息列出可用名稱
- 篩選條件選不到任何邊／面 → `SWError`，提示放寬條件
- 半徑／厚度非正數 → `SWError`
- 方向參考找不到 → `SWError`，列出可用 plane 與基準軸
- COM 例外一律包成 `SWError`，由 tool handler 轉 `ToolError`

### 「回傳 None 不代表失敗」

這是 Tier 3 最重要的一條規則。實測結果：

| API | 回傳 | 實際 |
|---|---|---|
| `ISketchManager.InsertSketch(True)` | `None` | **成功**（看 `ActiveSketch`） |
| `IModelDoc2.InsertFeatureShell` | `None` | **成功**（看特徵數 +1） |
| `IModelDoc2.InsertAxis2` | `True` / `False` | 不是特徵物件 |
| `IModelDoc2.FeatureFillet3` | 錯誤碼 `0/1` | `1` = 成功 |
| `IFeatureManager.FeatureCut4` | 特徵或 `None` | `Sd=True` 時必定 `None` |

因此所有插入式 API 都改用「特徵數前後差」，並在回傳值裡附上
`feature_count_before` / `feature_count_after` 供除錯。

## 測試案例

### 單元測試（fake COM，`tests/test_tier3_modeling.py`）

1. `_pick_predicate`：兩層 / 三層中心值的 `count=1/2/3/4/None` 各自選中幾何
2. `_box_filter`：非法 `axis` / `pick` 拋 `SWError`
3. `_fillet`：`FeatureFillet3` 回 `1` 且特徵數 +1 → `created=True`
4. `_fillet`：特徵數不變 → `created=False` 且 `warnings` 非空
5. `_shell`：`InsertFeatureShell` 回 `None` 但特徵數 +1 → `created=True`
6. `linear_pattern` / `circular_pattern`：COM 失敗時回 `created=False`
   與專屬 `warnings`
7. `_cut`：確認 `FeatureCut4` 第一個參數是 `False`
8. 單位換算：深度 mm→m、圓角半徑 mm→m、角度 deg→rad
9. 錯誤路徑：半徑 `<= 0`、厚度 `<= 0`、沒有實體幾何
10. `sketch_ops`：`InsertSketch` 回 `None` 時以 `ActiveSketch` 判定成敗

### 真機驗證（`tools/tier3_verify.py`）

完整走一遍建模鏈，每步都呼叫真的 MCP tool：

```
建立零件 → model_sketch（矩形）
        → extrude（盲深 20mm）
        → model_sketch（除料圓）→ cut_extrude（貫穿）
        → add_fillet（頂層邊 R3）
        → add_chamfer（底層邊 2mm）
        → list_model_edges / list_model_faces
        → add_shell（頂面開口 2mm）
        → insert_ref_plane_offset
        → 建凸塊 → linear_pattern（已知限制）/ mirror_features
        → list_model_features
建立組立件 → add_component ×2 → check_interference → create_exploded_view
```

執行：

```bash
python -X utf8 tools/tier3_verify.py
```

腳本在 `tempfile.mkdtemp(prefix="sw_tier3_")` 開檔，結束後關閉所有文件，
**不會動到使用者的檔案**。`--keep` 可保留暫存檔。

## pywin32 注意事項

### early-binding

- `gencache.EnsureDispatch("SldWorks.Application")` 在本機**必定失敗**，
  不要當成初始化成功的條件
- gen_py 模組名要自己組：LIBID 去大括號 + `x0x{major}x{minor}`；
  `major = RevisionNumber 的整數部`、`minor = 小數第一位`
- `makepy` 要 `from win32com.client import makepy`（不是 `import wincom.makepy`）
- 所有 `bind()` 必須在 COM Worker Thread 內呼叫，`gen_module()` 也是

### 成員是屬性的陷阱

SW 2024 SP5 實測，以下成員是**屬性**，加 `()` 會拋
`'X' object is not callable` 或 `'NoneType' object is not callable`：

`doc.GetTitle`、`doc.FirstFeature`、`doc.IsExploded`、
`app.GetDocumentCount`、`app.RevisionNumber`、`app.Visible`、
`app.GetProcessID`、`app.GetFirstDocument`、`IFeature.Name`

（`ISurface.IsPlane()` 反而是**方法**，`ISketchManager.InsertSketch` 也是方法。）

### COM 物件生命週期

- `GetBodies2` / `GetEdges` / `GetFaces` 取回的指標在特徵建立後會失效，
  每次寫入後都要重新取，否則得到 `-2147417848` 或 `-2147352573`
- 文件由本 tool 開啟的要負責關（`app.CloseDoc(doc.GetTitle)`），
  但**絕不存檔**使用者的原檔
- 殘留的未關文件會讓下一次 `app.NewDocument` 丟
  `61704 "內部應用程式錯誤"`，驗證腳本要先清乾淨

### 型別不符

以下呼叫在本機會拋 `-2147352571 類型不符`，要改用較新或較舊的替代 API：

- `Extension.SaveAs3` 系列（改用 `Extension.SaveAs2`）
- `ISketchSegment.Select4`（改用 `ISketchSegment.Select`）
- `IAssemblyDoc.AddComponent4`（改用 `AddComponent5`）
- `InsertMirrorFeature`（4 參數，改用 `InsertMirrorFeature2` 5 參數）

### 陣列參數

`ToolsCheckInterference2` 的 `LpComponents` 要傳
`VARIANT(VT_ARRAY | VT_DISPATCH, [obj._oleobj_, ...])`，
`sw_binding.bind_varray()` 已封裝。傳 Python tuple 會得到
`-2147353113 記憶體已鎖定`。

## 已知限制

實測 SolidWorks 2024 SP5（`RevisionNumber = 32.5.0`），以下功能**經 COM
自動化做不到**，工具會回傳 `created: false` 與明確警告，不會拋例外：

### 1. 直線陣列／環狀陣列

`IFeatureManager.FeatureLinearPattern5`（22 參數）與
`FeatureCircularPattern5`（14 參數）**一律回傳 `None` 且不建立特徵**
（特徵數前後相同）。

已排除的變因：

- 方向參考：基準面、X 向實體邊、Z 向實體邊、基礎伸長特徵、
  草圖建構線、完全不給參考
- `DName1` 給空字串 / 給基準軸名 / 給真實尺寸名（`D1@草圖1`）
- `CtrlByNum1`、`HasOffset1`、`FlipDir1`、`GeometryPattern` 各種組合
- 種子特徵單獨選 / 加上 mark 2 的方向參考
- 舊版 API：`FeatureLinearPattern3`、`FeatureLinearPattern4`、
  `IModelDoc2.FeatureLinearPattern`
- `SelectByID2` 選取 vs `IFeature.Select2`
- 最小 6mm 立方體、無基礎實體
- `app.Visible = True`（已確認 SolidWorks 以隱藏視窗執行，但改可見後仍失敗）

同家族的 `InsertMirrorFeature2` 正常，故不是整個 `IFeatureManager` 失效。
**需要重複幾何時請改用 `mirror_features` 或逐一 `extrude` / `cut_extrude`。**

### 2. 爆炸視圖的階

`CreateExplodedView()` 可以建立空的「爆炸視圖1」，但：

- `AddExplodeStep2` → `(None, 3)`
- `AddExplodeStep` → `None`
- `AddRadialExplodeStep` → `(None, 3)`
- `EditExplodeParameters` / `AutoExplode` / `ViewExplodeAssembly` → `None`

`explode_demo_by_transform` 走替代方案：
讀 `IComponent2.GetXform()`（16 個浮點數，索引 9/10/11 是 X/Y/Z），
用 `IMathUtility.CreateTransform(list)` + `SetTransformAndSolve2(t)` 直接搬元件。

> ⚠ **絕對不要呼叫 `IConfiguration.DeleteExplodeStep`**，實測會讓
> SolidWorks 卡死超過 5 分鐘。

### 3. `IFeatureManager.FeatureFillet3`

14 參數版本一律回傳 `None` 且不建特徵。必須用
`IModelDoc2.FeatureFillet3`（9 參數）。`Radii` 陣列給了反而失敗，
所有選取的邊共用同一個 `Radius`。

### 4. `IInterferenceDetectionMgr`

CLSID `{0D82D71B-...}` 本機**未註冊**，無法用 `IInterferenceDetectionMgr`。
干涉檢查改走 `IAssemblyDoc.ToolsCheckInterference2`。

### 5. `IAssemblyDoc.AddComponent5` 要求零件已開啟

零件未開啟時**靜默回傳 `None`**。`add_component` 會先
`sw_docs.open_document_by_path` 開零件、用完再關掉（若原本沒開）。

## 檔案清單

| 檔案 | 行數 | 內容 |
|---|---|---|
| `src/sw_binding.py` | ~338 | early-binding、特徵列舉、選取、包圍盒 |
| `src/tools/model_common.py` | ~326 | 零件／特徵／幾何共用存取 |
| `src/tools/sketch_ops.py` | ~407 | 草圖 |
| `src/tools/feature_ops.py` | ~603 | 伸長／旋轉／除料 |
| `src/tools/modify_ops.py` | ~607 | 圓角／倒角／薄殼、邊面列舉 |
| `src/tools/pattern_ops.py` | ~525 | 陣列／鏡射 |
| `src/tools/refgeom_ops.py` | 611 | 參考幾何 |
| `src/tools/assembly_ops.py` | ~868 | 組立件 |
| `src/tools/interference_ops.py` | 234 | 干涉 |
| `tools/tier3_verify.py` | ~348 | 真機驗證腳本 |
| `tests/test_tier3_modeling.py` | — | 單元測試 |
