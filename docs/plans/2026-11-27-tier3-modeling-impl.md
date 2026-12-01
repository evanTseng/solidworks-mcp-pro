# Tier 3 建模寫入類 — 實作記錄

對應設計文件：`docs/plans/2026-11-27-tier3-modeling-design.md`

## 目標

在 Tier 0~2（唯讀查詢 + 出圖）之上補齊寫入類能力：
草圖 → 伸長／旋轉／除料 → 圓角／倒角／薄殼 → 陣列／鏡射 →
參考幾何 → 插入元件與結合 → 干涉檢查 → 爆炸視圖。

Tool 總數由 49 增加到 **82**。

## 實作順序

| # | 階段 | 產出 | 狀態 |
|---|---|---|---|
| 1 | early-binding 基礎層 | `src/sw_binding.py` | 完成 |
| 2 | 建模共用模組 | `src/tools/model_common.py` | 完成 |
| 3 | 草圖 | `src/tools/sketch_ops.py`（4 tools） | 完成 |
| 4 | 伸長／旋轉／除料 | `src/tools/feature_ops.py`（4 tools） | 完成 |
| 5 | 圓角／倒角／薄殼 | `src/tools/modify_ops.py`（5 tools） | 完成 |
| 6 | 陣列／鏡射 | `src/tools/pattern_ops.py`（3 tools） | 完成（陣列受限） |
| 7 | 參考幾何 | `src/tools/refgeom_ops.py`（7 tools） | 完成 |
| 8 | 組立件 | `src/tools/assembly_ops.py`（8 tools） | 完成（爆炸受限） |
| 9 | 干涉檢查 | `src/tools/interference_ops.py`（2 tools） | 完成 |
| 10 | 真機驗證腳本 | `tools/tier3_verify.py` | 完成 |
| 11 | 單元測試 | `tests/test_tier3_modeling.py` | 完成 |
| 12 | 文件更新 | `CLAUDE.md`、`docs/roadmap-priority.md` | 完成 |

## 第 1 步：early-binding 基礎層

### 問題

`sw_connection._init_com` 原本想用 `gencache.EnsureDispatch("SldWorks.Application")`
取得早期繫結，但本機**必定失敗**：

```
This COM object can not automate the makepy process
```

因此一律退回 `win32com.client.Dispatch`（late-binding）。late-binding 下
`FeatureExtrusion3`（23 參數）、`FeatureCut4`（27 參數）這種多載 API
無法正確解析，`doc.FirstFeature()` 回傳的 `CDispatch` 也無法列舉。

### 解法

不依賴 `EnsureDispatch`，直接載入 typelib 已產生的 gen_py 模組：

```python
LIBID = "83A33D31-27C5-11CE-BFD4-00400513BB57"
# gen_py 模組名 = LIBID 去括號 + "x0" + "x{major}x{minor}"
# SW 2024 SP5: RevisionNumber = 32.5.0 → x0x32x0
MODULE = f"win32com.gen_py.{LIBID.replace('-', '_')}x0x32x0"
```

找不到模組時用 `makepy.GenerateFromTypeLibSpec` 現場產生。

```python
def bind(obj, iface):
    if obj is None:
        return None
    return iface(obj._oleobj_.QueryInterface(pythoncom.IID_IDispatch))
```

### 已提供的輔助函式

| 函式 | 用途 |
|---|---|
| `gen_module()` | 載入並回傳 gen_py 模組（快取） |
| `bind(obj, iface)` | 把 late-bound 物件換成早期繫結介面 |
| `bind_varray(items)` | 建 `VARIANT(VT_ARRAY\|VT_DISPATCH, ...)` |
| `feature_list(doc, limit=500)` | 走完整棵特徵樹 |
| `find_features_by_type(doc, type_name)` | 依 `GetTypeName2()` 篩選 |
| `find_feature_by_name(doc, name)` | 依名稱找特徵 |
| `select(obj, append=False, mark=0)` | 自動重繫結成 `IEntity` 再 `Select2` |
| `bounding_box(obj)` | 取包圍盒，`IEdge` 走邊的退路 |
| `box_center_z(box)` | 包圍盒中心的 Z |
| `plane_params(plane)` | 取基準面的原點與法向量 |

### 踩到的坑

**`feature_list` 拿到 `-2147352573 找不到成員`**：`app.NewDocument()` 回傳的
doc 是 late-bound，直接 `doc.FirstFeature()` 會失敗。修法是先
`bind(doc, module.IModelDoc2)` 再走。

**`IEdge` 沒有 `GetBox`**：`list_model_edges` 一開始回傳 0 個。
`IEdge` 只有 `GetStartVertex` / `GetEndVertex` / `GetCurveParams`。
修法是在 `bounding_box` 加退路：

```python
get_box = getattr(obj, "GetBox", None)
if get_box is not None:
    values = to_list(get_box())
    if len(values) == 6:
        try:
            return [float(v) for v in values]
        except (TypeError, ValueError):
            pass
return _edge_box(obj)   # 頂點 → GetCurveParams 兩段退路
```

封閉邊（圓）的 `GetStartVertex()` 回 `None`，兩段都要 guard。

## 第 2 步：建模共用模組

`src/tools/model_common.py` 集中所有建模 tool 的共同需求，
避免 7 個模組各抄一份：

- `MM = 0.001`
- `PLANE_ALIASES` / `PLANE_NORMALS`（zh-TW 基準面名與別名）
- `SYSTEM_FEATURE_TYPES`（不算建模特徵的節點）
- `require_part` / `require_assembly`：型別檢查
- `sketch_manager` / `feature_manager` / `model_doc` / `part_doc` /
  `extension` / `selection_manager`：已繫結的子物件
- `clear_selection` / `selected_count`
- `plane_features` / `find_plane` / `select_plane`：基準面
- `feature_count` / `find_feature` / `last_feature` / `feature_name`
- `bodies` / `faces` / `edges` / `total_face_count` / `total_edge_count`
- `select_faces_by_box` / `select_edges_by_box`
- `build_error_message`

## 第 3 步：草圖

`model_sketch` 是主要入口，一次呼叫就能畫完並退出草圖模式：

```python
await model_sketch(plane="top", rectangles=[[0, 0, 40, 40]], finish=True)
await model_sketch(plane="top", circles=[[10, 10, 2]])
```

### 踩到的坑

**`InsertSketch(True)` 成功時回傳 `None`**：一開始用回傳值判斷成敗，
得到「`InsertSketch 失敗，無法進入草圖模式`」的假錯誤。正確做法是
判斷 `IModelDoc2.GetActiveSketch2()` 是否非 `None`。

**沒有 `GetSketchSegmentCount`**：`ISketch` 上沒有這個成員。改用
`ISketchManager` 的計數器累加，或列舉 `ISketch.GetSketchSegments()`。

**沒有 `ISketch.Name`**：草圖名稱要從對應的 `IFeature.Name` 拿。

## 第 4 步：伸長／旋轉／除料

### `FeatureExtrusion3` — 23 個參數

第一個參數 `Sd` 給 `True`。**這個參數的語意與除料相反**（見下）。

### `FeatureCut4` — 27 個參數，`Sd` 必須是 `False`

這是本次最花時間的 bug。`cut_extrude` 一直回傳 `None`，
特徵數不變。逐一試參數後發現：**`FeatureCut4` 的第一個參數給 `True`
會靜默回傳 `None`，給 `False` 才正常建立除料特徵**。

兩者是同一個 typelib 成員名（`Sd`），但除料版本語意相反，且失敗時
**不拋例外、不回錯誤碼**，只能靠特徵數前後差發現。

### `FeatureRevolve2` — 20 個參數

角度用**弧度**（`math.radians`）。草圖輪廓必須閉合，且**不可跨過旋轉軸**，
否則回 `None`。

## 第 5 步：圓角／倒角／薄殼

### 圓角：`IModelDoc2.FeatureFillet3`（9 參數）

`IFeatureManager.FeatureFillet3`（14 參數）在 SW 2024 SP5 **一律回傳
`None` 且不建立特徵**。14 參數版本的 `Radii` 陣列一給就失敗。

正確的 9 參數版本：

```python
status = model.FeatureFillet3(
    radius_m,        # Radius
    bool(propagate), # PropagateToFace
    int(ftype),      # Ftyp
    0,               # OverflowType
    0,               # ConicRhoType
    0,               # Options
    (),              # Radii：所有邊共用同一半徑
    False,           # SetBack
    False,           # RollAlongEdges
)
```

回傳的是**錯誤碼**（`1` = 成功），不是特徵物件。判斷成敗改用特徵數前後差，
再用 `_last_solid_feature()` 從樹尾撈新特徵。

`IFeatureManager` 上**沒有** `FeatureFillet4` / `FeatureFillet5`。

### 倒角：`IFeatureManager.InsertFeatureChamfer`（8 參數）

```python
feature_manager(doc).InsertFeatureChamfer(
    Options, ChamferType, Width, Angle,
    OtherDist, VertexChamDist1, VertexChamDist2, VertexChamDist3,
)
```

**只掛在 `IFeatureManager`**，`IModelDoc2` 上沒有（會拋 `AttributeError`）。
這與圓角剛好相反，一開始照圓角的習慣寫在 `IModelDoc2` 上就炸了。

### 薄殼：`IModelDoc2.InsertFeatureShell`（2 參數）

```python
model.InsertFeatureShell(thickness_m, outward)
```

成功時**回傳 `None`**。必須用特徵數前後差判定：

```python
before = feature_count(doc)
model.InsertFeatureShell(thickness, outward)
created = feature_count(doc) > before
```

但樹尾節點可能是「實體資料夾」之類的系統節點，所以補了一個
`_last_solid_feature()` 從尾端往前找第一個非 `SYSTEM_FEATURE_TYPES` 的節點。

### 幾何篩選 `_pick_predicate`

`edge_filter={"axis": "z", "pick": "max", "count": 4}` 一開始選到全部 12 條邊。

原因：`grouped = sorted({...}, reverse=True)` 之後只有 2 個不同中心值
（方塊的邊只有 `Z=0` 和 `Z=20`），`min(4, 2) - 1 = 1` 取到 `grouped[1]`，
但那其實是**最小**的那一層，於是門檻變成「全部」。

修法是把 `count` 明確定義成「最多取幾個不同中心值」，並夾在合法範圍：

```python
index = min(max(int(count), 1), len(grouped)) - 1
threshold = grouped[index]
```

驗證結果（12 條邊、只有 2 層）：

| `count` | `pick` | 選中 |
|---|---|---|
| 1 | max | 6 條（Z=20） |
| 1 | min | 6 條（Z=0） |
| 2 / 4 / None | 任意 | 12 條 |

三層的情況則是 `count=1 → 4`、`count=2 → 8`、`count=3 → 12`。

## 第 6 步：陣列／鏡射

### 鏡射：可用

```python
feature_manager(doc).InsertMirrorFeature2(
    BMirrorBody, BGeometryPattern, BMerge, BKnit, ScopeOptions,
)
```

种子特徵 mark 1、鏡射面 mark 2。一次成功。

### 陣列：本機不可用

`FeatureLinearPattern5`（22 參數）與 `FeatureCircularPattern5`（14 參數）
**一律回傳 `None` 且不建立特徵**（特徵數前後相同）。

已排除的變因見設計文件的「已知限制」一節。判斷是環境級限制，不是參數問題：

- 同家族的 `InsertMirrorFeature2` 正常 → 不是整個 `IFeatureManager` 失效
- 舊版 API（`FeatureLinearPattern3` / `4` / `IModelDoc2.FeatureLinearPattern`）
  同樣失敗
- 把 SolidWorks 改成可見（`app.Visible = True`）後仍失敗
- 用 `SelectByID2` 選取同樣失敗

處理方式：工具**優雅失敗**，回傳 `created: false` 加一段說明限制與替代方案的
警告，不拋例外。`tools/tier3_verify.py` 把這一項改成「驗證它會優雅失敗」。

替代方案：`mirror_features`，或逐一 `extrude` / `cut_extrude` 建立。

## 第 7 步：參考幾何

### 偏移／角度基準面

```python
model.CreatePlaneAtOffset3(distance_m, flip, True)   # AutoSize=True
model.CreatePlaneAtAngle3(angle_rad, flip, True)
```

兩者都直接回傳新特徵，好用。

### 基準軸：`InsertAxis2` 回傳 `True` / `False`

```python
model.InsertAxis2(True)   # → True，不是特徵物件
```

選取要先做好（例如 `上基準面` + `右基準面` → `基準軸1`），
之後再從特徵樹撈 `RefAxis` 節點。

### 一般基準面：`IFeatureManager.InsertRefPlane`（6 參數）

`REF_PLANE_CONSTRAINTS` 是約束列舉對照表。

## 第 8 步：組立件

### `AddComponent5` 要求零件已開啟

```python
asm.AddComponent5(CompName, ConfigOption, NewConfigName,
                  UseConfigForPartReferences, ExistingConfigName,
                  X, Y, Z)
```

零件**沒有先開啟**時，這個 API **靜默回傳 `None`**，不報錯、不提示。
所以 `add_component` 會先用 `sw_docs.open_document_by_path` 開零件，
插完再把「本來沒開的」關掉（`_close_if_opened_by_us`）。

`AddComponent4` 在本機拋 `-2147352571 類型不符`，不能用。

### 結合：`AddMate5` 有 14 個真實參數

回傳 `(IMate2, ErrorStatus)`。**不要把 `ErrorStatus` 當參數傳進去**，
那會變成 15 個而失敗。`_split_mate_result()` 負責拆包。

### 干涉：`ToolsCheckInterference2` 需要 VARIANT

```python
asm.ToolsCheckInterference2(
    len(components),
    bind_varray(components),   # 必須是 VARIANT(VT_ARRAY|VT_DISPATCH, ...)
    include_coincident,
)
```

傳 Python tuple 會得到 `-2147353113 記憶體已鎖定`。

### 爆炸視圖

`asm.CreateExplodedView()`（0 參數）可用，產生「爆炸視圖1」；
`GetExplodedViewCount()` / `GetExplodedViewNames()` / `ShowExploded2()` 也都正常。

但**逐階建立爆炸步驟全部失敗**：

| API | 結果 |
|---|---|
| `AddExplodeStep2` | `(None, 3)` |
| `AddExplodeStep` | `None` |
| `AddRadialExplodeStep` | `(None, 3)` |
| `EditExplodeParameters` | `None` |
| `AutoExplode` | `None` |
| `ViewExplodeAssembly` | `None` |

替代方案 `explode_demo_by_transform`：

```python
xform = component.GetXform()          # 16 個浮點數，9/10/11 = X/Y/Z
xform[11] += displacement_m
transform = app.GetMathUtility().CreateTransform(list(xform))
component.SetTransformAndSolve2(transform)
```

> ⚠ `IConfiguration.DeleteExplodeStep` 實測會讓 SolidWorks 卡死超過 5 分鐘，
> 程式碼裡絕對不要呼叫。

## 第 9 步：干涉檢查

`check_interference` 回傳元件兩兩之間的干涉體積與面數。
`check_interference_between` 是只比對兩個元件的簡化版。

`IInterferenceDetectionMgr`（CLSID `{0D82D71B-...}`）本機**未註冊**，
所以只能走 `IAssemblyDoc.ToolsCheckInterference2`。

## 第 10 步：真機驗證腳本

`tools/tier3_verify.py` 透過 `server.mcp._tool_manager._tools[name].run(...)`
呼叫真的 MCP tool，完整走一遍建模鏈。

```bash
python -X utf8 tools/tier3_verify.py
python -X utf8 tools/tier3_verify.py --keep    # 保留暫存檔
```

腳本在 `tempfile.mkdtemp(prefix="sw_tier3_")` 開檔，結束後關閉所有文件，
**不動使用者的檔案**。

### 最終結果：17/17

| # | 項目 | 結果 |
|---|---|---|
| 1 | `model_sketch`（矩形） | 草圖1，8 個圖元 |
| 2 | `extrude`（盲深 20mm） | 填料-伸長1，實體 1 |
| 3 | `cut_extrude`（貫穿除料） | 除料-伸長1 |
| 4 | `add_fillet`（頂層邊 R3） | 圓角1，4 條邊 |
| 5 | `add_chamfer`（底層邊 2mm） | 導角1 |
| 6 | `list_model_edges` / `list_model_faces` | 20 邊、11 面 |
| 7 | `add_shell`（頂面開口 2mm） | 薄殼1 |
| 8 | `insert_ref_plane_offset` | 平面1 |
| 9 | 建立陣列用凸塊 | 填料-伸長2 |
| 10 | `linear_pattern` | 如預期優雅失敗（COM 限制） |
| 11 | `mirror_features`（右基準面） | 鏡射1 |
| 12 | `list_model_features` | 10 個建模特徵，1 實體 |
| 13 | 建立板材零件 | 2 個 |
| 14 | `add_component`（板材 A） | tier3_plate_a-1 |
| 15 | `add_component`（板材 B） | tier3_plate_b-1 |
| 16 | `check_interference` | 2 元件，8 處干涉 |
| 17 | `create_exploded_view` | `['爆炸視圖1']` |

## 第 11 步：單元測試

`tests/test_tier3_modeling.py`，全部用 `MagicMock` 模擬 COM，
`pytest.mark.skipif(not HAS_PYWIN32)`，模組載入時**不 import gen_py**。

重點覆蓋：

- `_pick_predicate` 的兩層／三層中心值語意（本次修的 bug）
- `_fillet` / `_shell` 的「特徵數前後差」判定
- `pattern_ops` 的優雅失敗與專屬警告
- `FeatureCut4` 第一個參數必須是 `False`
- mm → m、deg → rad 的單位換算

## 第 12 步：文件更新

- `CLAUDE.md`：tool 數 49 → 82、新增 `sw_binding.py` 與 `model_common.py`
  到共用模組、補 late-binding 陷阱列、記錄 `tools/tier3_verify.py`
- `docs/roadmap-priority.md`：Tier 3 標記完成

## 遺留問題

1. **直線／環狀陣列不可用**（COM 限制，已文件化並優雅失敗）。
   若要真的需要，可考慮改寫成「重複 `extrude` + 位移」的高階模擬，
   但語意會與真正的特徵陣列不同（不能一次改參數重算）。
2. **爆炸視圖沒有階**（COM 限制，`explode_demo_by_transform` 是替代方案）。
3. `IFeatureManager.FeatureFillet3`（14 參數）不可用，只能用
   `IModelDoc2` 的 9 參數版；若要每條邊不同半徑，目前做不到。
4. `IInterferenceDetectionMgr` 未註冊，干涉只能用
   `ToolsCheckInterference2`（功能較少，沒有「輕微干涉」之類的選項）。

## 驗證指令

```bash
# 單元測試（不需 SolidWorks）
python -m pytest tests/ -q

# 真機驗證（需要 SolidWorks 2024，腳本自行連線開檔）
python -X utf8 tools/tier3_verify.py
```
