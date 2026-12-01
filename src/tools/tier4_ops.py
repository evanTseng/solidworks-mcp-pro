"""Tier 4：格式輸出、列印、批次匯出、Pack and Go、外部參考檢查。

所有 COM 呼叫由 register_tools() 透過單一 STA worker 執行。實體列印必須由
呼叫端明確設定 physical_print=True；預設只允許列印到檔案。
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
from pathlib import Path
from typing import Any

import pythoncom
from mcp.server.fastmcp import FastMCP

from errors import SWError, ToolError
from sw_binding import bind, gen_module
from sw_connection import SWConnection
from sw_constants import SW_DOC_ASSEMBLY, SW_DOC_DRAWING, SW_DOC_PART
from sw_docs import find_open_document, resolve_document
from tools.query_common import safe_get, to_list

TIER4_TIMEOUT = 300
SW_SAVE_AS_CURRENT_VERSION = 0
SW_SAVE_AS_OPTIONS_SILENT = 1

FORMAT_EXTENSIONS = {
    "step": ".step",
    "stp": ".stp",
    "iges": ".igs",
    "igs": ".igs",
    "dxf": ".dxf",
    "dwg": ".dwg",
    "stl": ".stl",
    "parasolid": ".x_t",
    "x_t": ".x_t",
    "x_b": ".x_b",
}

FORMAT_DOCUMENT_TYPES = {
    "step": {SW_DOC_PART, SW_DOC_ASSEMBLY},
    "stp": {SW_DOC_PART, SW_DOC_ASSEMBLY},
    "iges": {SW_DOC_PART, SW_DOC_ASSEMBLY},
    "igs": {SW_DOC_PART, SW_DOC_ASSEMBLY},
    "stl": {SW_DOC_PART, SW_DOC_ASSEMBLY},
    "parasolid": {SW_DOC_PART, SW_DOC_ASSEMBLY},
    "x_t": {SW_DOC_PART, SW_DOC_ASSEMBLY},
    "x_b": {SW_DOC_PART, SW_DOC_ASSEMBLY},
    "dxf": {SW_DOC_PART, SW_DOC_DRAWING},
    "dwg": {SW_DOC_PART, SW_DOC_DRAWING},
}

PACK_AND_GO_STATUS = {
    0: "succeed",
    1: "user_input_not_correct",
    2: "file_already_exists",
    3: "save_to_empty",
    4: "save_error",
}

PRINT_SCOPES = {
    "all": 0,
    "current_sheet": 1,
    "screen": 2,
    "selection": 3,
}


def _value(obj: Any, name: str, default: Any = None) -> Any:
    value = safe_get(obj, name, default)
    if callable(value):
        try:
            return value()
        except Exception:  # noqa: BLE001
            return default
    return value


def _doc_type(doc: Any) -> int:
    value = _value(doc, "GetType")
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise SWError(f"無法取得文件類型：{value!r}") from exc


def _doc_title(doc: Any) -> str:
    return str(_value(doc, "GetTitle", "") or "")


def _extension(doc: Any) -> Any:
    # SW 2024 late-binding 的 Extension 是屬性 CDispatch；不可因 callable() 為真就加 ()。
    raw = safe_get(doc, "Extension", None)
    if raw is None:
        raise SWError("取不到 IModelDocExtension")
    return bind(raw, gen_module().IModelDocExtension)


def _normalize_format(value: str) -> str:
    key = str(value or "").strip().lower().lstrip(".")
    if key not in FORMAT_EXTENSIONS:
        raise SWError(
            f"不支援的輸出格式 {value!r}；可用："
            f"{', '.join(sorted(FORMAT_EXTENSIONS))}"
        )
    return key


def _output_path(
    source_path: str,
    output_path: str | None,
    output_dir: str | None,
    format_key: str,
) -> str:
    extension = FORMAT_EXTENSIONS[format_key]
    if output_path:
        target = os.path.abspath(output_path)
        if not os.path.splitext(target)[1]:
            target += extension
        return target
    directory = os.path.abspath(output_dir or os.path.dirname(source_path))
    stem = Path(source_path).stem or "export"
    return os.path.join(directory, stem + extension)


def _parse_save_result(result: Any) -> tuple[bool, int, int]:
    values = to_list(result)
    ok = bool(values[0]) if values else False
    errors = 0
    warnings = 0
    if len(values) >= 2:
        try:
            errors = int(values[1] or 0)
        except (TypeError, ValueError):
            pass
    if len(values) >= 3:
        try:
            warnings = int(values[2] or 0)
        except (TypeError, ValueError):
            pass
    return ok, errors, warnings


def _export_resolved_document(
    resolved: dict,
    format_key: str,
    output_path: str,
    overwrite: bool,
) -> dict:
    doc = resolved["doc"]
    doc_type = _doc_type(doc)
    allowed = FORMAT_DOCUMENT_TYPES[format_key]
    if doc_type not in allowed:
        raise SWError(
            f"格式 {format_key} 不支援目前文件類型 {doc_type}；"
            f"允許類型：{sorted(allowed)}"
        )

    target = os.path.abspath(output_path)
    source = os.path.abspath(str(resolved.get("path") or ""))
    if source and os.path.normcase(source) == os.path.normcase(target):
        raise SWError("輸出路徑不可覆蓋來源 SolidWorks 文件")
    if os.path.exists(target) and not overwrite:
        raise SWError(f"輸出檔已存在，且 overwrite=False：{target}")
    os.makedirs(os.path.dirname(target) or ".", exist_ok=True)

    extension = _extension(doc)
    used_api = "SaveAs3"
    try:
        raw_result = extension.SaveAs3(
            target,
            SW_SAVE_AS_CURRENT_VERSION,
            SW_SAVE_AS_OPTIONS_SILENT,
            None,
            None,
            0,
            0,
        )
    except Exception:
        # SW 2024 部分格式在 SaveAs3 的 AdvancedSaveAsOptions 封送失敗；
        # SaveAs2 是相同 extension 上的穩定退路。early-bound wrapper 會自行
        # 提供 Errors/Warnings out 參數，不能手動傳 VARIANT。
        used_api = "SaveAs2"
        raw_result = extension.SaveAs2(
            target,
            SW_SAVE_AS_CURRENT_VERSION,
            SW_SAVE_AS_OPTIONS_SILENT,
            None,
            "",
            False,
            0,
            0,
        )
    ok, error_code, warning_code = _parse_save_result(raw_result)

    exists = os.path.isfile(target)
    if not exists:
        raise SWError(
            f"{format_key} 輸出失敗：未產生 {target}；"
            f"errors={error_code} warnings={warning_code}"
        )
    return {
        "source_path": resolved.get("path"),
        "output_path": target,
        "format": format_key,
        "size_bytes": os.path.getsize(target),
        "created": exists,
        "api": used_api,
        "com_result": ok,
        "errors": error_code,
        "warnings": warning_code,
    }


def _export_to_format(
    file_path: str | None,
    format_name: str,
    output_path: str | None,
    output_dir: str | None,
    overwrite: bool,
) -> dict:
    format_key = _normalize_format(format_name)
    resolved = resolve_document(file_path)
    source = str(resolved.get("path") or file_path or "")
    if not source:
        raise SWError("未儲存的文件必須指定可推導輸出檔名的 file_path")
    target = _output_path(source, output_path, output_dir, format_key)
    return _export_resolved_document(resolved, format_key, target, overwrite)


def _print_drawing(
    file_path: str | None,
    printer: str,
    output_path: str | None,
    pages: list[list[int]] | None,
    copies: int,
    scope: str,
    high_quality: bool,
    physical_print: bool,
) -> dict:
    resolved = resolve_document(file_path)
    doc = resolved["doc"]
    if _doc_type(doc) != SW_DOC_DRAWING:
        raise SWError("print_drawing 僅適用於工程圖")
    if int(copies) < 1:
        raise SWError("copies 必須至少為 1")
    scope_key = str(scope or "all").strip().lower()
    if scope_key not in PRINT_SCOPES:
        raise SWError(f"scope 必須是：{', '.join(PRINT_SCOPES)}")
    if not output_path and not physical_print:
        raise SWError(
            "安全限制：預設不送實體列印。請指定 output_path，或明確設定 "
            "physical_print=True"
        )

    target = os.path.abspath(output_path) if output_path else ""
    if target:
        os.makedirs(os.path.dirname(target) or ".", exist_ok=True)
        if os.path.exists(target):
            raise SWError(f"列印輸出檔已存在：{target}")

    extension = _extension(doc)
    raw_spec = extension.GetPrintSpecification()
    if raw_spec is None:
        raise SWError("GetPrintSpecification 未回傳列印設定")
    spec = bind(raw_spec, gen_module().IPrintSpecification)
    spec.RestoreDefaults()
    spec.NumberOfCopies = int(copies)
    spec.Collate = int(copies) > 1
    spec.ConvertToHighQuality = bool(high_quality)
    spec.ScaleMethod = PRINT_SCOPES[scope_key]
    spec.PrintToFile = bool(target)
    spec.PrintFile = target
    spec.PrinterQueue = str(printer or "")
    spec.ResetPrintRange()
    normalized_pages = []
    for index, pair in enumerate(pages or []):
        if not isinstance(pair, (list, tuple)) or len(pair) != 2:
            raise SWError(f"pages[{index}] 必須是 [first, last]")
        first, last = int(pair[0]), int(pair[1])
        if first < 1 or last < first:
            raise SWError(f"無效頁碼範圍：{pair}")
        spec.AddPrintRange(first, last)
        normalized_pages.append([first, last])

    extension.PrintOut4(str(printer or ""), target, spec)
    created = os.path.isfile(target) if target else True
    if target and not created:
        raise SWError(f"PrintOut4 未產生列印檔：{target}")
    return {
        "file_path": resolved.get("path"),
        "printer": str(printer or ""),
        "output_path": target or None,
        "pages": normalized_pages,
        "copies": int(copies),
        "scope": scope_key,
        "high_quality": bool(high_quality),
        "physical_print": bool(physical_print),
        "created": created,
        "size_bytes": os.path.getsize(target) if target and created else None,
    }


def _batch_export(
    file_paths: list[str],
    output_dir: str,
    format_name: str,
    overwrite: bool,
    continue_on_error: bool,
) -> dict:
    if not file_paths:
        raise SWError("batch_export 至少需要一個 file_path")
    format_key = _normalize_format(format_name)
    destination = os.path.abspath(output_dir)
    os.makedirs(destination, exist_ok=True)
    app = SWConnection.get_instance().get_app()
    items = []

    for index, raw_path in enumerate(file_paths):
        path = os.path.abspath(str(raw_path))
        was_open = find_open_document(app, path) is not None
        try:
            resolved = resolve_document(path)
            target = _output_path(path, None, destination, format_key)
            result = _export_resolved_document(
                resolved, format_key, target, overwrite
            )
            result["index"] = index
            result["ok"] = True
            items.append(result)
        except Exception as exc:  # noqa: BLE001
            items.append({"index": index, "source_path": path, "ok": False, "error": str(exc)})
            if not continue_on_error:
                break
        finally:
            if not was_open:
                opened = find_open_document(app, path)
                if opened is not None:
                    title = _doc_title(opened)
                    if title:
                        try:
                            app.CloseDoc(title)
                        except Exception:  # noqa: BLE001
                            pass

    succeeded = sum(1 for item in items if item.get("ok"))
    return {
        "format": format_key,
        "output_dir": destination,
        "requested": len(file_paths),
        "processed": len(items),
        "succeeded": succeeded,
        "failed": len(items) - succeeded,
        "items": items,
    }


def _dependency_pairs(path: str) -> list[tuple[str, str]]:
    app = SWConnection.get_instance().get_app()
    sw_app = bind(app, gen_module().ISldWorks)
    values = [str(value) for value in to_list(
        sw_app.GetDocumentDependencies2(path, True, True, False)
    )]
    return [
        (values[index], values[index + 1])
        for index in range(0, len(values) - 1, 2)
    ]


def _manual_pack_and_go(
    source_path: str,
    target: str,
    is_zip: bool,
    include_drawings: bool,
    include_simulation: bool,
    include_toolbox: bool,
    flatten: bool,
    prefix: str,
    suffix: str,
    overwrite: bool,
    native_error: Exception,
) -> dict:
    if not flatten:
        raise SWError(
            "原生 Pack and Go 不可用時，安全 fallback 只支援 flatten=True"
        )
    if prefix or suffix:
        raise SWError(
            "原生 Pack and Go 不可用時不能套用 prefix/suffix，否則會破壞內部參考"
        )

    pairs = _dependency_pairs(source_path)
    source_files = [source_path] + [path for _name, path in pairs]
    if include_drawings:
        for path in list(source_files):
            drawing = os.path.splitext(path)[0] + ".SLDDRW"
            if os.path.isfile(drawing):
                source_files.append(drawing)

    unique: list[str] = []
    seen: set[str] = set()
    for path in source_files:
        absolute = os.path.abspath(path)
        key = os.path.normcase(absolute)
        if key not in seen and os.path.isfile(absolute):
            seen.add(key)
            unique.append(absolute)

    staging = tempfile.mkdtemp(prefix="sw_pack_") if is_zip else target
    if not is_zip:
        os.makedirs(staging, exist_ok=True)
    copied = []
    names: set[str] = set()
    try:
        for source in unique:
            name = os.path.basename(source)
            key = name.lower()
            if key in names:
                raise SWError(f"flatten 後發生同名檔案衝突：{name}")
            names.add(key)
            destination = os.path.join(staging, name)
            if os.path.exists(destination) and not overwrite:
                raise SWError(f"Pack and Go 檔案已存在：{destination}")
            shutil.copy2(source, destination)
            copied.append(destination)
        if is_zip:
            archive_base = os.path.splitext(target)[0]
            created_zip = shutil.make_archive(archive_base, "zip", staging)
            if os.path.normcase(created_zip) != os.path.normcase(target):
                shutil.move(created_zip, target)
    finally:
        if is_zip:
            shutil.rmtree(staging, ignore_errors=True)

    created = os.path.isfile(target) if is_zip else bool(os.listdir(target))
    warnings = [f"原生 GetPackAndGo 不可用，已改用相依檔複製：{native_error}"]
    if include_simulation:
        warnings.append("manual fallback 無法辨識 Simulation 結果，只複製文件相依檔")
    if include_toolbox:
        warnings.append("manual fallback 只複製 GetDocumentDependencies2 回報的 Toolbox 檔")
    return {
        "source_path": source_path,
        "destination": target,
        "zip": is_zip,
        "document_count": len(copied),
        "documents": [os.path.basename(path) for path in copied],
        "statuses": [0] * len(copied),
        "created": created,
        "api": "manual_dependency_copy",
        "warnings": warnings,
    }


def _native_pack_and_go(
    doc: Any,
    source_path: str,
    target: str,
    is_zip: bool,
    include_drawings: bool,
    include_simulation: bool,
    include_toolbox: bool,
    include_suppressed: bool,
    flatten: bool,
    prefix: str,
    suffix: str,
) -> dict:
    extension = _extension(doc)
    raw_extension = safe_get(doc, "Extension", None)
    raw_pack = safe_get(raw_extension, "GetPackAndGo", None)
    if callable(raw_pack) and not hasattr(raw_pack, "_oleobj_"):
        try:
            raw_pack = raw_pack()
        except Exception:
            raw_pack = raw_extension._oleobj_.InvokeTypes(
                207,
                0,
                pythoncom.DISPATCH_PROPERTYGET,
                (pythoncom.VT_DISPATCH, 0),
                (),
            )
    if raw_pack is None:
        raise SWError("GetPackAndGo 未回傳介面")
    pack = bind(raw_pack, gen_module().IPackAndGo)
    pack.IncludeDrawings = bool(include_drawings)
    pack.IncludeSimulationResults = bool(include_simulation)
    pack.IncludeToolboxComponents = bool(include_toolbox)
    pack.IncludeSuppressed = bool(include_suppressed)
    pack.FlattenToSingleFolder = bool(flatten)
    pack.AddPrefix = str(prefix or "")
    pack.AddSuffix = str(suffix or "")

    document_count = int(pack.GetDocumentNamesCount())
    if not pack.SetSaveToName(True, target):
        raise SWError(f"SetSaveToName 拒絕目的地：{target}")
    statuses = [int(value) for value in to_list(extension.SavePackAndGo(pack))]
    failed = [code for code in statuses if code != 0]
    if failed:
        raise SWError(
            "SavePackAndGo 失敗："
            + ", ".join(PACK_AND_GO_STATUS.get(code, str(code)) for code in failed)
        )
    created = os.path.isfile(target) if is_zip else bool(os.listdir(target))
    if not created:
        raise SWError(f"Pack and Go 未在目的地產生檔案：{target}")
    return {
        "source_path": source_path,
        "destination": target,
        "zip": is_zip,
        "document_count": document_count,
        "documents": [],
        "statuses": statuses,
        "created": created,
        "api": "native_pack_and_go",
        "warnings": [],
    }


def _pack_and_go(
    file_path: str,
    destination: str,
    include_drawings: bool,
    include_simulation: bool,
    include_toolbox: bool,
    include_suppressed: bool,
    flatten: bool,
    prefix: str,
    suffix: str,
    overwrite: bool,
) -> dict:
    resolved = resolve_document(file_path)
    target = os.path.abspath(destination)
    is_zip = target.lower().endswith(".zip")
    if os.path.exists(target) and not overwrite:
        if is_zip or (os.path.isdir(target) and os.listdir(target)):
            raise SWError(f"Pack and Go 目的地已存在：{target}")
    if is_zip:
        os.makedirs(os.path.dirname(target) or ".", exist_ok=True)
    else:
        os.makedirs(target, exist_ok=True)

    try:
        return _native_pack_and_go(
            resolved["doc"],
            str(resolved.get("path") or file_path),
            target,
            is_zip,
            include_drawings,
            include_simulation,
            include_toolbox,
            include_suppressed,
            flatten,
            prefix,
            suffix,
        )
    except Exception as exc:  # noqa: BLE001
        return _manual_pack_and_go(
            str(resolved.get("path") or file_path),
            target,
            is_zip,
            include_drawings,
            include_simulation,
            include_toolbox,
            flatten,
            prefix,
            suffix,
            overwrite,
            exc,
        )


def _check_external_references(file_path: str | None) -> dict:
    resolved = resolve_document(file_path)
    path = str(resolved.get("path") or file_path or "")
    if not path:
        raise SWError("未儲存文件無法列出磁碟相依檔")

    app = SWConnection.get_instance().get_app()
    sw_app = bind(app, gen_module().ISldWorks)
    values = [str(value) for value in to_list(
        sw_app.GetDocumentDependencies2(path, True, True, False)
    )]
    references = []
    for index in range(0, len(values) - 1, 2):
        display_name = values[index]
        reference_path = values[index + 1]
        exists = os.path.isfile(reference_path)
        references.append({
            "display_name": display_name,
            "reference_path": reference_path,
            "status": "resolved" if exists else "broken",
            "exists": exists,
        })
    return {
        "file_path": resolved.get("path"),
        "reference_count": len(references),
        "references": references,
        "broken_count": sum(1 for item in references if not item["exists"]),
        "read_only": True,
    }


def register_tools(mcp: FastMCP, sw: SWConnection) -> None:
    async def dispatch(func, *args):
        try:
            return await sw.execute(func, *args, timeout=TIER4_TIMEOUT)
        except SWError as exc:
            raise ToolError(str(exc)) from exc
        except Exception as exc:  # noqa: BLE001
            raise ToolError(f"未預期錯誤：{exc}") from exc

    @mcp.tool()
    async def export_to_format(
        format: str,
        file_path: str | None = None,
        output_path: str | None = None,
        output_dir: str | None = None,
        overwrite: bool = False,
    ) -> str:
        """輸出 STEP/IGES/DXF/DWG/STL/Parasolid；格式由副檔名驅動。"""
        result = await dispatch(
            _export_to_format, file_path, format, output_path, output_dir, overwrite
        )
        return json.dumps(result, ensure_ascii=False)

    @mcp.tool()
    async def print_drawing(
        file_path: str | None = None,
        printer: str = "",
        output_path: str | None = None,
        pages: list[list[int]] | None = None,
        copies: int = 1,
        scope: str = "all",
        high_quality: bool = True,
        physical_print: bool = False,
    ) -> str:
        """列印工程圖。預設只輸出到檔案；實體列印需 physical_print=True。"""
        result = await dispatch(
            _print_drawing,
            file_path,
            printer,
            output_path,
            pages,
            copies,
            scope,
            high_quality,
            physical_print,
        )
        return json.dumps(result, ensure_ascii=False)

    @mcp.tool()
    async def batch_export(
        file_paths: list[str],
        output_dir: str,
        format: str,
        overwrite: bool = False,
        continue_on_error: bool = True,
    ) -> str:
        """逐檔開啟並批次輸出；只關閉本工具自行開啟的 SolidWorks 文件。"""
        result = await dispatch(
            _batch_export,
            file_paths,
            output_dir,
            format,
            overwrite,
            continue_on_error,
        )
        return json.dumps(result, ensure_ascii=False)

    @mcp.tool()
    async def pack_and_go(
        file_path: str,
        destination: str,
        include_drawings: bool = True,
        include_simulation: bool = False,
        include_toolbox: bool = False,
        include_suppressed: bool = True,
        flatten: bool = True,
        prefix: str = "",
        suffix: str = "",
        overwrite: bool = False,
    ) -> str:
        """收集組立件／零件及參考文件到資料夾或 ZIP。"""
        result = await dispatch(
            _pack_and_go,
            file_path,
            destination,
            include_drawings,
            include_simulation,
            include_toolbox,
            include_suppressed,
            flatten,
            prefix,
            suffix,
            overwrite,
        )
        return json.dumps(result, ensure_ascii=False)

    @mcp.tool()
    async def check_external_references(file_path: str | None = None) -> str:
        """唯讀列出外部參考及 broken/dangling 狀態，不斷開任何參考。"""
        result = await dispatch(_check_external_references, file_path)
        return json.dumps(result, ensure_ascii=False)
