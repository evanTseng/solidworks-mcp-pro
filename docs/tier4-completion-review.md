# Tier 4 完成與設計複查

_目標版本：SolidWorks 2024 SP05；完成日期：2026-11-29_

## 完成範圍

新增 5 個 MCP tools：

- `export_to_format`
- `print_drawing`
- `batch_export`
- `pack_and_go`
- `check_external_references`

實作位於 `src/tools/tier4_ops.py`，由 `src/server.py` 統一註冊。Tier 4 完成時
Tool 總數由 89 增至 94；後續 MCP-only 文件生命週期新增 4 個，目前為 98。

## 原設計複查

### `RunBatchSaveProcess` 不適合一般批次匯出

原路線圖把 `ISldWorks::RunBatchSaveProcess` 當成 batch export，但該方法是
3DEXPERIENCE Batch Save。現在改為 STA worker 中逐檔：

1. `resolve_document(path)` 開啟並啟用目標。
2. 呼叫共用格式輸出。
3. 收集每檔結果與錯誤。
4. 只關閉工具自行開啟的文件。

### SaveAs out 參數

SW 2024 early-bound `IModelDocExtension.SaveAs3/SaveAs2` 會自行建立 Errors/Warnings
byref out 參數。手動傳 `VARIANT` 會得到型別錯誤。實作傳普通 `0`，並從回傳 tuple
解析 `ok/errors/warnings`。

### Pack and Go COM 不一致

本機 typelib 宣告 `GetPackAndGo()` 為零參數 method，但 COM server 實際拒絕該
呼叫。工具保留原生 API 優先，失敗時使用安全 fallback：

- `GetDocumentDependencies2` 收集根文件與相依文件。
- 保持原始檔名並複製到單一資料夾，或先 staging 再建立 ZIP。
- fallback 只支援 `flatten=True`。
- fallback 禁止 prefix/suffix，避免改名後破壞文件參考。
- 同名檔案衝突時停止，不覆蓋未知檔案。

### 外部參考 API 選擇

`ListExternalFileReferences2` 主要列出特徵層級的外部參考，不能代表一般組立件
元件相依。Tier 4 的 `check_external_references` 改用
`ISldWorks.GetDocumentDependencies2`，並以磁碟存在狀態判定 resolved/broken。
工具保持唯讀，不呼叫任何 Break external reference API。

### 列印安全

`print_drawing` 預設禁止送實體印表機。呼叫者必須：

- 指定 `output_path` 列印到檔案；或
- 明確設定 `physical_print=True`。

真機測試使用 FILE: port 的 HP 驅動產生 `.prn`，沒有送出實體紙張。

## 格式支援

| 格式 | 適用文件 |
|---|---|
| STEP / STP | Part、Assembly |
| IGES / IGS | Part、Assembly |
| STL | Part、Assembly |
| Parasolid X_T / X_B | Part、Assembly |
| DXF / DWG | Part、Drawing |

輸出由副檔名驅動。工具拒絕覆蓋來源 SolidWorks 文件，預設也不覆蓋既有輸出檔。

## 驗證

```powershell
python -m pytest tests/test_tier4_ops.py -q
python -X utf8 tools/tier4_verify.py
```

真機 10/10：

- STEP：15,879 bytes
- IGES：22,386 bytes
- STL：684 bytes
- Parasolid：7,716 bytes
- DXF：21,953 bytes
- DWG：27,958 bytes
- Batch STEP：2/2
- External references：2 個，broken=0
- Pack and Go：3 documents
- Print to file：1,054-byte PRN

Tier 4 真機驗證合計 working set 峰值 667.5 MB，低於 8 GiB 限制。所有文件與輸出
均位於 `%TEMP%\sw_tier4_*`，沒有修改使用者文件。
