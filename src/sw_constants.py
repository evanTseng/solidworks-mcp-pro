"""SolidWorks COM 常數與型別／錯誤碼對照表。

集中管理 swDocumentTypes_e、swOpenDocOptions_e 等列舉值，以及 OpenDoc/SaveAs
回傳的錯誤碼與警告碼對照，避免各 tool 模組各自定義常數。
"""

from __future__ import annotations

import os

# --- swDocumentTypes_e ---
SW_DOC_PART = 1
SW_DOC_ASSEMBLY = 2
SW_DOC_DRAWING = 3

TYPE_NAMES = {
    SW_DOC_PART: "part",
    SW_DOC_ASSEMBLY: "assembly",
    SW_DOC_DRAWING: "drawing",
}

DOC_TYPES = {
    ".sldprt": SW_DOC_PART,
    ".sldasm": SW_DOC_ASSEMBLY,
    ".slddrw": SW_DOC_DRAWING,
}

# --- swOpenDocOptions_e ---
SW_OPEN_SILENT = 1
SW_OPEN_READ_ONLY = 2
SW_OPEN_VIEW_ONLY = 4
SW_OPEN_RAPID_DRAFT = 8
SW_OPEN_LOAD_REFERENCED = 16
SW_OPEN_LIGHTWEIGHT = 32

# --- OpenDoc 錯誤碼（errors out-param） ---
OPEN_ERRORS = {
    0: "無錯誤",
    1: "一般錯誤",
    2: "檔案不存在或無法開啟",
    3: "檔案為唯讀",
    4: "檔案由其他使用者鎖定",
    5: "無法開啟檔案，請確認版本或檔案完整性",
    6: "找不到參照模型",
    7: "無法開啟檔案（非 SolidWorks 檔案或已損毀）",
}

# --- OpenDoc 警告碼（warnings out-param） ---
OPEN_WARNINGS = {
    0: "無警告",
    1: "檔案為唯讀",
    2: "檔案為未來版本",
    3: "檔案含有未來版本特徵",
    4: "檔案已重建",
    5: "參照模型已更新",
    6: "模型尺寸過大或單位不一致",
    7: "需要更新參照檔案",
    8: "檔案含有損壞的參考",
    9: "無法載入部分參照",
}

# --- 存檔錯誤碼（SldWorks::GetLastSaveError、SaveAs 的 errors out-param） ---
SAVE_ERRORS = {
    0: "無錯誤",
    1: "一般錯誤",
    2: "檔案已存在且為唯讀",
    3: "無寫入權限",
    4: "路徑不存在",
    5: "檔名無效",
    6: "磁碟空間不足",
    7: "不支援的格式",
}


def describe(code: int, table: dict[int, str]) -> str:
    """把列舉／錯誤碼轉成人可讀字串；未知碼保留原始數字。"""
    return table.get(code, f"未知代碼 {code}")


def document_type_of(file_path: str) -> int | None:
    """依副檔名回傳 swDocumentTypes_e，不支援時回傳 None。"""
    return DOC_TYPES.get(os.path.splitext(file_path)[1].lower())
