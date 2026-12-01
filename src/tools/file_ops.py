"""檔案操作 tools — open, close, list documents."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path

from mcp.server.fastmcp import FastMCP

import config
from errors import SWError, SWFileError, SWNotRunningError, ToolError
from sw_binding import bind, gen_module
from sw_connection import SWConnection
from sw_constants import TYPE_NAMES
from sw_docs import resolve_document

logger = logging.getLogger(__name__)


def register_tools(mcp: FastMCP, sw: SWConnection) -> None:

    @mcp.tool()
    async def open_document(file_path: str) -> str:
        """開啟 SolidWorks 文件（.sldprt / .sldasm / .slddrw）。
        若文件已開啟則直接沿用，不會重複開檔。回傳文件名稱、類型、開啟狀態。"""
        try:
            result = await sw.execute(_open_document, file_path)
            return json.dumps(result, ensure_ascii=False)
        except (SWNotRunningError, SWFileError) as e:
            raise ToolError(str(e))
        except SWError as e:
            raise ToolError(f"open_document 失敗: {e}")

    @mcp.tool()
    async def close_document(file_path: str) -> str:
        """關閉指定的 SolidWorks 文件。"""
        try:
            result = await sw.execute(_close_document, file_path)
            return json.dumps(result, ensure_ascii=False)
        except SWError as e:
            raise ToolError(f"close_document 失敗: {e}")

    @mcp.tool()
    async def list_open_documents() -> str:
        """列出所有目前在 SolidWorks 中開啟的文件。"""
        try:
            result = await sw.execute(_list_open_documents)
            return json.dumps(result, ensure_ascii=False)
        except SWError as e:
            raise ToolError(f"list_open_documents 失敗: {e}")

    @mcp.tool()
    async def create_part(
        output_path: str,
        template_path: str | None = None,
        overwrite: bool = False,
    ) -> str:
        """建立並儲存空白 SolidWorks Part，所有 COM 操作都在 MCP STA worker。

        Args:
            output_path: 新 `.sldprt` 完整路徑。
            template_path: 可選 `.prtdot`；省略時從 SolidWorks 2024 templates 搜尋。
            overwrite: 目標已存在時是否明確覆寫。
        """
        try:
            result = await sw.execute(
                _create_native_document,
                "part",
                output_path,
                template_path,
                overwrite,
                timeout=120,
            )
            return json.dumps(result, ensure_ascii=False)
        except SWError as exc:
            raise ToolError(f"create_part 失敗: {exc}") from exc

    @mcp.tool()
    async def create_assembly(
        output_path: str,
        template_path: str | None = None,
        overwrite: bool = False,
    ) -> str:
        """建立並儲存空白 SolidWorks Assembly，所有 COM 操作都在 MCP STA worker。

        Args:
            output_path: 新 `.sldasm` 完整路徑。
            template_path: 可選 `.asmdot`；省略時從 SolidWorks 2024 templates 搜尋。
            overwrite: 目標已存在時是否明確覆寫。
        """
        try:
            result = await sw.execute(
                _create_native_document,
                "assembly",
                output_path,
                template_path,
                overwrite,
                timeout=120,
            )
            return json.dumps(result, ensure_ascii=False)
        except SWError as exc:
            raise ToolError(f"create_assembly 失敗: {exc}") from exc

    @mcp.tool()
    async def rebuild_document(
        file_path: str | None = None,
        top_only: bool = False,
    ) -> str:
        """重建指定文件但不儲存。

        Args:
            file_path: 文件路徑；省略則用作用中文件。
            top_only: True 只重建頂層，False 強制重建全部。
        """
        try:
            result = await sw.execute(
                _rebuild_document, file_path, top_only, timeout=120
            )
            return json.dumps(result, ensure_ascii=False)
        except SWError as exc:
            raise ToolError(f"rebuild_document 失敗: {exc}") from exc

    @mcp.tool()
    async def save_document(
        file_path: str | None = None,
        output_path: str | None = None,
        overwrite: bool = False,
        rebuild: bool = True,
    ) -> str:
        """儲存 Part／Assembly／Drawing，或另存成新的原生 SolidWorks 文件。

        Args:
            file_path: 來源文件；省略則用作用中文件。
            output_path: 另存路徑；省略則儲存目前路徑。
            overwrite: 另存目標已存在時是否明確覆寫。
            rebuild: 儲存前是否完整重建。
        """
        try:
            result = await sw.execute(
                _save_document,
                file_path,
                output_path,
                overwrite,
                rebuild,
                timeout=180,
            )
            return json.dumps(result, ensure_ascii=False)
        except SWError as exc:
            raise ToolError(f"save_document 失敗: {exc}") from exc


def _template_candidates(kind: str) -> list[Path]:
    suffix = ".PRTDOT" if kind == "part" else ".ASMDOT"
    directories: list[Path] = []
    if config.TEMPLATE_PATH:
        directories.append(Path(config.TEMPLATE_PATH).parent)
    directories.extend([
        Path(r"C:\ProgramData\SolidWorks\SOLIDWORKS 2024\templates"),
        Path(r"C:\ProgramData\SOLIDWORKS\SOLIDWORKS 2024\templates"),
    ])
    found: list[Path] = []
    seen: set[str] = set()
    for directory in directories:
        if not directory.is_dir():
            continue
        for path in directory.iterdir():
            if path.is_file() and path.suffix.upper() == suffix:
                key = os.path.normcase(str(path.resolve()))
                if key not in seen:
                    seen.add(key)
                    found.append(path)
    return found


def _resolve_template(kind: str, template_path: str | None) -> str:
    if template_path:
        template = Path(template_path).resolve()
        expected = ".prtdot" if kind == "part" else ".asmdot"
        if template.suffix.lower() != expected or not template.is_file():
            raise SWError(f"{kind} template 不存在或副檔名錯誤：{template}")
        return str(template)
    candidates = _template_candidates(kind)
    if not candidates:
        raise SWError(f"找不到 SolidWorks 2024 {kind} template")
    return str(candidates[0])


def _create_native_document(
    kind: str,
    output_path: str,
    template_path: str | None,
    overwrite: bool,
) -> dict:
    extensions = {"part": ".sldprt", "assembly": ".sldasm"}
    if kind not in extensions:
        raise SWError(f"不支援的文件類型：{kind}")
    target = Path(output_path).resolve()
    if target.suffix.lower() != extensions[kind]:
        raise SWError(f"{kind} output_path 必須是 {extensions[kind]}：{target}")
    if target.exists() and not overwrite:
        raise SWError(f"目標文件已存在，且 overwrite=False：{target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    template = _resolve_template(kind, template_path)

    app = SWConnection.get_instance().get_app()
    doc = app.NewDocument(template, 0, 0.0, 0.0)
    if doc is None:
        raise SWError(f"NewDocument 未建立 {kind} 文件")
    title = str(doc.GetTitle or "")
    try:
        saved = bool(doc.SaveAs(str(target)))
    except Exception as exc:  # noqa: BLE001
        if title:
            try:
                app.CloseDoc(title)
            except Exception:  # noqa: BLE001
                pass
        raise SWError(f"SaveAs 失敗：{exc}") from exc
    if not saved or not target.is_file():
        raise SWError(f"SaveAs 未產生文件：{target}")
    return {
        "document_type": kind,
        "file_path": str(target),
        "file_name": target.name,
        "template_path": template,
        "created": True,
        "saved": True,
        "size_bytes": target.stat().st_size,
    }


def _rebuild_document(file_path: str | None, top_only: bool) -> dict:
    resolved = resolve_document(file_path)
    doc = resolved["doc"]
    model = bind(doc, gen_module().IModelDoc2)
    result = bool(model.ForceRebuild3(bool(top_only)))
    extension = bind(doc.Extension, gen_module().IModelDocExtension)
    needs_rebuild = bool(extension.NeedsRebuild2)
    return {
        "file_path": resolved["path"],
        "rebuilt": result,
        "top_only": bool(top_only),
        "needs_rebuild": needs_rebuild,
        "saved": False,
    }


def _save_document(
    file_path: str | None,
    output_path: str | None,
    overwrite: bool,
    rebuild: bool,
) -> dict:
    resolved = resolve_document(file_path)
    doc = resolved["doc"]
    model = bind(doc, gen_module().IModelDoc2)
    rebuild_result = None
    if rebuild:
        rebuild_result = bool(model.ForceRebuild3(False))

    source = Path(str(resolved.get("path") or "")) if resolved.get("path") else None
    target = Path(output_path).resolve() if output_path else source
    if target is None:
        raise SWError("未儲存文件必須指定 output_path")
    if output_path and target.exists():
        same_file = bool(source) and os.path.normcase(str(source.resolve())) == os.path.normcase(str(target))
        if not same_file and not overwrite:
            raise SWError(f"另存目標已存在，且 overwrite=False：{target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        saved = bool(doc.SaveAs(str(target)))
    except Exception as exc:  # noqa: BLE001
        raise SWError(f"SaveAs 失敗：{exc}") from exc
    if not saved or not target.is_file():
        raise SWError(f"儲存後找不到文件：{target}")
    return {
        "source_path": str(source) if source else None,
        "file_path": str(target),
        "file_name": target.name,
        "saved": True,
        "rebuilt": rebuild_result,
        "size_bytes": target.stat().st_size,
    }


def _open_document(file_path: str) -> dict:
    resolved = resolve_document(file_path)
    doc = resolved["doc"]
    return {
        "file_name": os.path.basename(file_path),
        "file_path": resolved["path"] or file_path,
        "type": TYPE_NAMES.get(doc.GetType, "unknown"),
        "status": "opened",
        "source": resolved["source"],
        "warnings": resolved["warnings"],
    }


def _close_document(file_path: str) -> dict:
    sw = SWConnection.get_instance()
    app = sw.get_app()

    file_name = os.path.basename(file_path)
    app.CloseDoc(file_name)

    return {
        "file_name": file_name,
        "status": "closed",
    }


def _list_open_documents() -> dict:
    sw = SWConnection.get_instance()
    app = sw.get_app()

    docs = []
    open_docs = app.GetDocuments
    if open_docs:
        for doc in open_docs:
            doc_type = doc.GetType
            docs.append({
                "file_name": doc.GetTitle,
                "file_path": doc.GetPathName,
                "type": TYPE_NAMES.get(doc_type, "unknown"),
            })

    return {
        "count": len(docs),
        "documents": docs,
    }
