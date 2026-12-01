# Tier 2 / Tier 3 設計複查與完成紀錄

_目標版本：SolidWorks 2024 SP05；完成日期：2026-11-29_

## 結論

原設計的模組分層、FastMCP 註冊方式與單一 STA worker 架構可以保留，但「Tier 2、
Tier 3 已完成」的判定過早。主要缺失不是工具數，而是繫結方式、SolidWorks 的
ActiveDoc 行為、缺少的草圖修改功能，以及只在單文件／mock COM 下驗證。

本輪修正後：

- MCP tools：目前 100 個（Tier 2/3 完成時 89 個，Tier 4 新增 5 個，MCP-only 文件生命週期新增 4 個，截圖相關的 capture_view_oriented、probe_display_api 2 個）。
- 單元測試：396/396 通過。
- Tier 2 真機：10/10 通過。
- Tier 3 真機：20/20 通過。
- 驗證環境最高合計 working set 約 648 MB，未超過 8 GiB 限制。

## 原設計缺失與處理

### 1. Tier 2 只用 late-binding

`InsertCenterLine2`、`NewGtol`、`Crop2`、`CreateBreakOutSection`、
`CreateStackedBalloonOptions` 等方法在 late-binding 下會變成屬性或找不到成員。
原設計把這些現象誤判為 SolidWorks API 不支援。

處理：Tier 2 寫入方法改用 `sw_binding.bind()` 綁定 `IDrawingDoc`、`IView`、
`ISheet`、`IModelDocExtension` 等 SW 2024 介面。

### 2. COM 簽章與 enum 錯誤

原實作的修訂表、表面粗糙度、熔接符號、氣球 style/size、Crop2 參數語意與
SW 2024 typelib 不一致。

處理：直接以本機 `sldworks.tlb`、gen_py 與 `SolidWorks.Interop.swconst.dll`
核對簽章和 enum。修訂表可加入第一個版次；氣球 enum 使用正式值。
`InsertTitleBlock` 實際需要 `INote[]`，因此 `title_block` 改為圖紙註記選擇器：
`"*"`／`"all"` 選全部，或以逗號分隔文字片段選取註記。

### 3. 裁切與局部剖視沒有建立輪廓

`profile_points` 原本只產生警告，沒有繪製草圖；`Crop2` 與
`CreateBreakOutSection` 因缺少封閉輪廓必然失敗。

處理：在指定工程圖視圖建立封閉草圖、選取新草圖／線段，再呼叫對應 API。

### 4. 中斷視圖流程錯誤

原實作呼叫兩次 InsertBreak，且完全沒有使用使用者傳入的位置。

處理：只插入一組 break line，取得 `IBreakLine` 後呼叫
`SetPosition(pos1, pos2)`，重建，再呼叫 `BreakView`。

### 5. 中心記號與中心線策略錯誤

兩個圓不能直接當成一般 `InsertCenterLine2` 的兩條平行線。原設計因此無法建立
孔中心連接線。

處理：孔使用 `AutoInsertCenterMarks2`；多孔使用 linear connection option。
真機雙孔零件驗證產生 4 個中心記號與 2 條中心連接線。

### 6. 多段引線封送型別錯誤

`InsertMultiJogLeader3` 的 Points 不是巢狀浮點清單，而是 `IMathPoint` 陣列。

處理：`IMathUtility.CreatePoint()` 建立點，使用 `bind_varray()` 傳原始
IDispatch VARIANT 陣列。

### 7. 註記座標參數未真正使用

原 `add_note` 回傳 x/y/z，但 `InsertNewNote2` 不接受位置，因此回傳資料具有誤導性。

處理：改用 `IDrawingDoc.CreateText2(text, x, y, z, height, angle)`，真機確認
`created=True`、`positioned=True`。

### 8. Tier 3.2 草圖修改整段遺漏

路線圖列出 trim、offset、convert entities、草圖 fillet/chamfer、fully define，
原程式沒有任何對應 MCP tool。

處理：新增：

- `trim_sketch`
- `offset_sketch`
- `sketch_fillet`
- `sketch_chamfer`
- `convert_sketch_entities`
- `fully_define_sketch`

Tier 3 真機鏈已驗證草圖修改流程。

### 9. 指定文件未保證成為 ActiveDoc

原 `resolve_document(path)` 只回傳正確 COM 物件。SolidWorks 許多寫入 API
仍操作 ActiveDoc；同時開兩份文件時會寫錯文件或靜默失敗。

處理：指定路徑時預設呼叫 `ActivateDoc3`。可用 `activate=False` 明確停用。

### 10. Mate 特徵測試會耗盡記憶體

過期測試讓 MagicMock 無限產生 `GetNextSubFeature()` 鏈，曾導致主機記憶體 100%。

處理：移除預期舊 bug 的測試，加入 cycle detection；產品端 `_mate_features()`
也限制最多 500 項。

### 11. 爆炸 transform 沒有可靠還原

原文件提到 `revert=True`，實際介面沒有該參數，反向位移也不能保證精確還原。

處理：`explode_demo_by_transform` 回傳每個元件的原始 4×4 transform；新增
`restore_explode_demo` 依原矩陣還原。真機移動／還原通過。

## 保留的 SolidWorks 2024 COM 限制

### 原生線性／環狀陣列

`FeatureLinearPattern5`、`FeatureCircularPattern5` 不建立特徵。
`CreateDefinition(swFmLPattern) + CreateFeature` fallback 也已真機測試，但會讓
SolidWorks 停止回應，並使後續 COM 全部逾時。因此線上工具禁止使用該 fallback，
改成快速回 `created=False` 與警告。替代方案為鏡射或逐一建立特徵。

### 原生爆炸步驟

可建立空爆炸視圖，但 `AddExplodeStep2` 等逐步 API 仍不可用。
不得呼叫 `IConfiguration::DeleteExplodeStep`。視覺化替代方案使用 transform，
並可由 `restore_explode_demo` 精確還原。

## 驗收方式

```powershell
# 單元測試
python -m pytest tests/ -q

# Tier 2 真機暫存工程圖
python -X utf8 tools/tier2_verify.py

# Tier 3 真機建模與組立
python -X utf8 tools/tier3_verify.py
```

真機腳本只建立 `%TEMP%` 測試文件；Tier 2/3 操作完成後不儲存變更，並關閉腳本
建立的文件。使用者文件不在驗證範圍內。
