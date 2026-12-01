"""Tier 4 輸出與資料整合單元測試（mock COM）。"""

import asyncio
import json
import os
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from errors import SWError
from tools import tier4_ops


def _resolved(doc, path):
    return {"doc": doc, "path": str(path), "source": "open", "errors": 0, "warnings": 0}


def test_normalize_format_and_output_path(tmp_path):
    assert tier4_ops._normalize_format(".STEP") == "step"
    assert tier4_ops._output_path(
        str(tmp_path / "part.sldprt"), None, str(tmp_path / "out"), "parasolid"
    ).endswith("part.x_t")
    with pytest.raises(SWError, match="不支援的輸出格式"):
        tier4_ops._normalize_format("obj")


def test_export_to_format_uses_saveas3_and_verifies_file(monkeypatch, tmp_path):
    source = tmp_path / "part.sldprt"
    source.write_text("source")
    target = tmp_path / "part.step"
    doc = MagicMock()
    extension = MagicMock()

    def save_as(name, *_args):
        Path(name).write_text("step")
        return True

    extension.SaveAs3.side_effect = save_as
    monkeypatch.setattr(tier4_ops, "resolve_document", lambda *a, **k: _resolved(doc, source))
    monkeypatch.setattr(tier4_ops, "_extension", lambda value: extension)
    monkeypatch.setattr(tier4_ops, "_doc_type", lambda value: tier4_ops.SW_DOC_PART)

    result = tier4_ops._export_to_format(str(source), "step", str(target), None, False)

    assert result["created"] is True
    assert result["api"] == "SaveAs3"
    assert result["size_bytes"] == 4
    extension.SaveAs3.assert_called_once()


def test_export_falls_back_to_saveas2(monkeypatch, tmp_path):
    source = tmp_path / "part.sldprt"
    source.write_text("source")
    target = tmp_path / "part.igs"
    doc = MagicMock()
    extension = MagicMock()
    extension.SaveAs3.side_effect = RuntimeError("type mismatch")

    def save_as2(name, *_args):
        Path(name).write_text("iges")
        return True

    extension.SaveAs2.side_effect = save_as2
    monkeypatch.setattr(tier4_ops, "resolve_document", lambda *a, **k: _resolved(doc, source))
    monkeypatch.setattr(tier4_ops, "_extension", lambda value: extension)
    monkeypatch.setattr(tier4_ops, "_doc_type", lambda value: tier4_ops.SW_DOC_PART)

    result = tier4_ops._export_to_format(str(source), "iges", str(target), None, False)

    assert result["api"] == "SaveAs2"
    assert target.is_file()


def test_export_rejects_wrong_document_type_and_overwrite(monkeypatch, tmp_path):
    source = tmp_path / "drawing.slddrw"
    source.write_text("source")
    target = tmp_path / "drawing.step"
    doc = MagicMock()
    monkeypatch.setattr(tier4_ops, "resolve_document", lambda *a, **k: _resolved(doc, source))
    monkeypatch.setattr(tier4_ops, "_doc_type", lambda value: tier4_ops.SW_DOC_DRAWING)

    with pytest.raises(SWError, match="不支援目前文件類型"):
        tier4_ops._export_to_format(str(source), "step", str(target), None, False)

    target.write_text("old")
    monkeypatch.setattr(tier4_ops, "_doc_type", lambda value: tier4_ops.SW_DOC_PART)
    with pytest.raises(SWError, match="已存在"):
        tier4_ops._export_to_format(str(source), "step", str(target), None, False)


def test_print_requires_explicit_physical_permission(monkeypatch, tmp_path):
    doc = MagicMock()
    monkeypatch.setattr(
        tier4_ops, "resolve_document", lambda *a, **k: _resolved(doc, tmp_path / "d.slddrw")
    )
    monkeypatch.setattr(tier4_ops, "_doc_type", lambda value: tier4_ops.SW_DOC_DRAWING)

    with pytest.raises(SWError, match="預設不送實體列印"):
        tier4_ops._print_drawing(None, "", None, None, 1, "all", True, False)


def test_print_to_file_configures_specification(monkeypatch, tmp_path):
    doc = MagicMock()
    extension = MagicMock()
    spec = MagicMock()
    extension.GetPrintSpecification.return_value = spec
    target = tmp_path / "drawing.prn"

    def print_out(_printer, output, _spec):
        Path(output).write_bytes(b"print")

    extension.PrintOut4.side_effect = print_out
    monkeypatch.setattr(
        tier4_ops, "resolve_document", lambda *a, **k: _resolved(doc, tmp_path / "d.slddrw")
    )
    monkeypatch.setattr(tier4_ops, "_doc_type", lambda value: tier4_ops.SW_DOC_DRAWING)
    monkeypatch.setattr(tier4_ops, "_extension", lambda value: extension)
    monkeypatch.setattr(tier4_ops, "bind", lambda obj, interface: obj)
    monkeypatch.setattr(tier4_ops, "gen_module", lambda: MagicMock())

    result = tier4_ops._print_drawing(
        None, "Test Printer", str(target), [[1, 2]], 2, "all", True, False
    )

    spec.AddPrintRange.assert_called_once_with(1, 2)
    assert spec.NumberOfCopies == 2
    assert spec.PrintToFile is True
    assert result["created"] is True
    assert result["size_bytes"] == 5


def test_batch_export_collects_errors_and_closes_only_opened_by_tool(monkeypatch, tmp_path):
    paths = [tmp_path / "a.sldprt", tmp_path / "b.sldprt"]
    for path in paths:
        path.write_text("part")
    app = MagicMock()
    conn = MagicMock()
    conn.get_app.return_value = app
    monkeypatch.setattr(tier4_ops.SWConnection, "get_instance", staticmethod(lambda: conn))

    opened = {}
    def find(_app, path):
        return opened.get(os.path.abspath(path))

    def resolve(path):
        doc = MagicMock()
        doc.GetTitle = os.path.basename(path)
        opened[os.path.abspath(path)] = doc
        return _resolved(doc, path)

    def export(resolved, fmt, target, overwrite):
        if str(resolved["path"]).endswith("b.sldprt"):
            raise SWError("boom")
        Path(target).write_text("ok")
        return {"source_path": resolved["path"], "output_path": target}

    monkeypatch.setattr(tier4_ops, "find_open_document", find)
    monkeypatch.setattr(tier4_ops, "resolve_document", resolve)
    monkeypatch.setattr(tier4_ops, "_export_resolved_document", export)

    result = tier4_ops._batch_export(
        [str(path) for path in paths], str(tmp_path / "out"), "step", False, True
    )

    assert result["succeeded"] == 1
    assert result["failed"] == 1
    assert app.CloseDoc.call_count == 2


def test_pack_and_go_applies_options_and_checks_status(monkeypatch, tmp_path):
    source = tmp_path / "asm.sldasm"
    source.write_text("asm")
    destination = tmp_path / "pack"
    doc = MagicMock()
    extension = MagicMock()
    pack = MagicMock()
    pack.GetDocumentNamesCount.return_value = 2
    pack.GetDocumentNames.return_value = ["asm.sldasm", "part.sldprt"]
    pack.SetSaveToName.return_value = True
    extension.GetPackAndGo.return_value = pack
    doc.Extension.GetPackAndGo = pack

    def save(_pack):
        destination.mkdir(exist_ok=True)
        (destination / "asm.sldasm").write_text("packed")
        return [0, 0]

    extension.SavePackAndGo.side_effect = save
    monkeypatch.setattr(tier4_ops, "resolve_document", lambda *a, **k: _resolved(doc, source))
    monkeypatch.setattr(tier4_ops, "_extension", lambda value: extension)
    monkeypatch.setattr(tier4_ops, "bind", lambda obj, interface: obj)
    monkeypatch.setattr(tier4_ops, "gen_module", lambda: MagicMock())

    result = tier4_ops._pack_and_go(
        str(source), str(destination), True, False, False, True, True, "P_", "_S", False
    )

    assert pack.IncludeDrawings is True
    assert pack.FlattenToSingleFolder is True
    assert pack.AddPrefix == "P_"
    assert result["created"] is True
    assert result["document_count"] == 2


def test_manual_pack_and_go_fallback_copies_dependencies(monkeypatch, tmp_path):
    source = tmp_path / "asm.sldasm"
    part = tmp_path / "part.sldprt"
    source.write_text("asm")
    part.write_text("part")
    doc = MagicMock()
    destination = tmp_path / "fallback"
    monkeypatch.setattr(tier4_ops, "resolve_document", lambda *a, **k: _resolved(doc, source))
    monkeypatch.setattr(
        tier4_ops, "_native_pack_and_go", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("native unavailable"))
    )
    monkeypatch.setattr(tier4_ops, "_dependency_pairs", lambda path: [("part.sldprt", str(part))])

    result = tier4_ops._pack_and_go(
        str(source), str(destination), False, False, False, True, True, "", "", False
    )

    assert result["api"] == "manual_dependency_copy"
    assert result["document_count"] == 2
    assert (destination / "asm.sldasm").is_file()
    assert (destination / "part.sldprt").is_file()


def test_document_dependencies_and_read_only_check(monkeypatch, tmp_path):
    source = tmp_path / "asm.sldasm"
    source.write_text("asm")
    part = tmp_path / "part.sldprt"
    part.write_text("part")
    doc = MagicMock()
    app = MagicMock()
    app.GetDocumentDependencies2.return_value = ["part.sldprt", str(part)]
    conn = MagicMock()
    conn.get_app.return_value = app
    monkeypatch.setattr(tier4_ops.SWConnection, "get_instance", staticmethod(lambda: conn))
    monkeypatch.setattr(
        tier4_ops, "resolve_document", lambda *a, **k: _resolved(doc, source)
    )
    monkeypatch.setattr(tier4_ops, "bind", lambda obj, interface: obj)
    monkeypatch.setattr(tier4_ops, "gen_module", lambda: MagicMock())

    result = tier4_ops._check_external_references(None)

    assert result["reference_count"] == 1
    assert result["broken_count"] == 0
    assert result["references"][0]["status"] == "resolved"
    assert result["read_only"] is True


def test_registers_five_tools_and_handler_returns_json(monkeypatch):
    class FakeMCP:
        def __init__(self):
            self.tools = []
        def tool(self):
            def decorate(fn):
                self.tools.append(fn)
                return fn
            return decorate

    mcp = FakeMCP()
    sw = MagicMock()
    sw.execute = AsyncMock()
    tier4_ops.register_tools(mcp, sw)
    assert len(mcp.tools) == 5

    sw.execute.return_value = {
        "created": True,
        "output_path": "C:/tmp/a.step",
    }
    export = next(fn for fn in mcp.tools if fn.__name__ == "export_to_format")
    payload = json.loads(asyncio.run(export(format="step", file_path="C:/a.sldprt")))
    assert payload["created"] is True
