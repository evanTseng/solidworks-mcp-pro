"""Verify native Part/Assembly/Drawing lifecycle using MCP only; no direct COM imports."""

from __future__ import annotations

import ast
import asyncio
import json
import tempfile
from pathlib import Path

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

ENDPOINT = "http://127.0.0.1:8080/mcp"
ROOT = Path(__file__).resolve().parents[1]


def expected_tool_count() -> int:
    """Count @mcp.tool() handlers in src/tools so the check follows the source."""
    count = 0
    for path in (ROOT / "src" / "tools").glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.AsyncFunctionDef):
                continue
            for decorator in node.decorator_list:
                target = decorator.func if isinstance(decorator, ast.Call) else decorator
                if isinstance(target, ast.Attribute) and target.attr == "tool":
                    count += 1
                    break
    return count


def parse(result):
    if result.isError:
        raise RuntimeError("\n".join(getattr(item, "text", str(item)) for item in result.content))
    texts = [item.text for item in result.content if hasattr(item, "text")]
    return json.loads(texts[-1]) if texts else {}


async def main() -> int:
    root = Path(tempfile.mkdtemp(prefix="sw_mcp_lifecycle_"))
    part = root / "created_by_mcp.sldprt"
    assembly = root / "created_by_mcp.sldasm"
    drawing = root / "created_by_mcp.slddrw"

    async with streamablehttp_client(ENDPOINT) as (read, write, _sid):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = await session.list_tools()
            expected = expected_tool_count()
            if len(tools.tools) != expected:
                raise RuntimeError(f"Expected {expected} tools, got {len(tools.tools)}")

            async def call(name: str, **kwargs):
                return parse(await session.call_tool(name, kwargs))

            created_part = await call("create_part", output_path=str(part))
            created_assembly = await call("create_assembly", output_path=str(assembly))
            await call("create_drawing", paper_size="A3")
            saved_drawing = await call(
                "save_document", output_path=str(drawing), rebuild=True
            )
            rebuilt_part = await call(
                "rebuild_document", file_path=str(part), top_only=False
            )
            saved_part = await call(
                "save_document", file_path=str(part), rebuild=True
            )
            rebuilt_assembly = await call(
                "rebuild_document", file_path=str(assembly), top_only=False
            )
            saved_assembly = await call(
                "save_document", file_path=str(assembly), rebuild=True
            )

            assert created_part["created"] and part.is_file()
            assert created_assembly["created"] and assembly.is_file()
            assert saved_drawing["saved"] and drawing.is_file()
            assert rebuilt_part["rebuilt"] and saved_part["saved"]
            assert rebuilt_assembly["rebuilt"] and saved_assembly["saved"]

            await call("close_document", file_path=str(drawing))
            await call("close_document", file_path=str(assembly))
            await call("close_document", file_path=str(part))

    print("===== 7/7 通過 =====")
    print(f"PART={part}")
    print(f"ASSEMBLY={assembly}")
    print(f"DRAWING={drawing}")
    print("NO_DIRECT_COM_IMPORTS=True")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
