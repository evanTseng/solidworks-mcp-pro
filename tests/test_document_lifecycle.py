"""Tests for MCP-only native document lifecycle tools."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from errors import SWError
from tools import file_ops


def test_create_part_uses_template_and_saves(monkeypatch, tmp_path):
    template = tmp_path / "part.PRTDOT"
    template.write_text("template")
    target = tmp_path / "new.sldprt"
    app = MagicMock()
    doc = MagicMock()
    doc.GetTitle = "new.SLDPRT"

    def save(path):
        Path(path).write_text("part")
        return True

    doc.SaveAs.side_effect = save
    app.NewDocument.return_value = doc
    conn = MagicMock()
    conn.get_app.return_value = app
    monkeypatch.setattr(file_ops.SWConnection, "get_instance", staticmethod(lambda: conn))

    result = file_ops._create_native_document(
        "part", str(target), str(template), False
    )

    app.NewDocument.assert_called_once_with(str(template.resolve()), 0, 0.0, 0.0)
    assert result["created"] is True
    assert result["saved"] is True
    assert target.is_file()


def test_create_assembly_rejects_wrong_extension(monkeypatch, tmp_path):
    with pytest.raises(SWError, match="必須是 .sldasm"):
        file_ops._create_native_document(
            "assembly", str(tmp_path / "bad.sldprt"), None, False
        )


def test_create_document_refuses_existing_without_overwrite(tmp_path):
    target = tmp_path / "existing.sldprt"
    target.write_text("existing")
    with pytest.raises(SWError, match="overwrite=False"):
        file_ops._create_native_document("part", str(target), None, False)


def test_rebuild_document_uses_force_rebuild(monkeypatch, tmp_path):
    path = tmp_path / "part.sldprt"
    path.write_text("part")
    doc = MagicMock()
    doc.ForceRebuild3.return_value = True
    doc.Extension.NeedsRebuild2 = 0
    monkeypatch.setattr(
        file_ops,
        "resolve_document",
        lambda *a, **k: {"doc": doc, "path": str(path), "source": "open"},
    )
    monkeypatch.setattr(file_ops, "bind", lambda obj, interface: obj)
    monkeypatch.setattr(file_ops, "gen_module", lambda: MagicMock())

    result = file_ops._rebuild_document(str(path), False)

    doc.ForceRebuild3.assert_called_once_with(False)
    assert result["rebuilt"] is True
    assert result["needs_rebuild"] is False
    assert result["saved"] is False


def test_save_document_rebuilds_and_verifies_file(monkeypatch, tmp_path):
    source = tmp_path / "part.sldprt"
    source.write_text("old")
    target = tmp_path / "copy.sldprt"
    doc = MagicMock()
    doc.ForceRebuild3.return_value = True

    def save(path):
        Path(path).write_text("saved")
        return True

    doc.SaveAs.side_effect = save
    monkeypatch.setattr(
        file_ops,
        "resolve_document",
        lambda *a, **k: {"doc": doc, "path": str(source), "source": "open"},
    )
    monkeypatch.setattr(file_ops, "bind", lambda obj, interface: obj)
    monkeypatch.setattr(file_ops, "gen_module", lambda: MagicMock())

    result = file_ops._save_document(
        str(source), str(target), False, True
    )

    doc.ForceRebuild3.assert_called_once_with(False)
    doc.SaveAs.assert_called_once_with(str(target.resolve()))
    assert result["saved"] is True
    assert target.read_text() == "saved"


def test_save_document_refuses_existing_copy(monkeypatch, tmp_path):
    source = tmp_path / "part.sldprt"
    target = tmp_path / "copy.sldprt"
    source.write_text("source")
    target.write_text("existing")
    doc = MagicMock()
    monkeypatch.setattr(
        file_ops,
        "resolve_document",
        lambda *a, **k: {"doc": doc, "path": str(source), "source": "open"},
    )
    monkeypatch.setattr(file_ops, "bind", lambda obj, interface: obj)
    monkeypatch.setattr(file_ops, "gen_module", lambda: MagicMock())

    with pytest.raises(SWError, match="overwrite=False"):
        file_ops._save_document(str(source), str(target), False, False)


def test_registers_seven_file_tools_and_handler_returns_json():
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
    sw.execute = AsyncMock(return_value={"created": True, "saved": True})
    file_ops.register_tools(mcp, sw)

    assert len(mcp.tools) == 7
    create = next(fn for fn in mcp.tools if fn.__name__ == "create_part")
    result = json.loads(asyncio.run(create("C:/tmp/new.sldprt")))
    assert result["created"] is True
