"""從 @mcp.tool() handler 產生 docs/tool-reference.md。"""

from __future__ import annotations

import ast
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "src" / "tools"
OUTPUT = ROOT / "docs" / "tool-reference.md"

GROUPS = {
    "Core / Phase 1–3": {
        "file_ops", "drawing", "annotation", "export", "assembly",
    },
    "Tier 1 — Read-only queries": {"query"},
    "Tier 2 — Drawing completion": {
        "sheet_ops", "symbols", "notes", "table_ops", "views_extra", "balloons",
    },
    "Tier 3 — Modeling and assembly": {
        "sketch_ops", "feature_ops", "modify_ops", "pattern_ops", "refgeom_ops",
        "assembly_ops", "interference_ops",
    },
    "Tier 4 — Output and integration": {"tier4_ops"},
}


def is_tool(node: ast.AsyncFunctionDef) -> bool:
    for decorator in node.decorator_list:
        call = decorator if isinstance(decorator, ast.Call) else None
        target = call.func if call else decorator
        if isinstance(target, ast.Attribute) and target.attr == "tool":
            return True
    return False


def annotation(node: ast.expr | None) -> str:
    return ast.unparse(node) if node is not None else "Any"


def signature(node: ast.AsyncFunctionDef) -> str:
    args = list(node.args.args)
    defaults = [None] * (len(args) - len(node.args.defaults)) + list(node.args.defaults)
    rendered = []
    for item, default in zip(args, defaults):
        value = f"{item.arg}: {annotation(item.annotation)}"
        if default is not None:
            value += f" = {ast.unparse(default)}"
        rendered.append(value)
    return f"{node.name}({', '.join(rendered)}) -> {annotation(node.returns)}"


def tools_in(path: Path) -> list[dict]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.AsyncFunctionDef) and is_tool(node):
            found.append({
                "name": node.name,
                "module": path.stem,
                "signature": signature(node),
                "doc": ast.get_docstring(node, clean=True) or "（尚無 docstring）",
                "line": node.lineno,
            })
    return sorted(found, key=lambda item: item["name"])


def group_for(module: str) -> str:
    for group, modules in GROUPS.items():
        if module in modules:
            return group
    return "Other"


def main() -> int:
    items = []
    for path in sorted(TOOLS.glob("*.py")):
        if path.name == "__init__.py":
            continue
        items.extend(tools_in(path))
    items.sort(key=lambda item: (list(GROUPS).index(group_for(item["module"])), item["module"], item["name"]))

    lines = [
        "# SolidWorks MCP Tool Reference",
        "",
        f"_Generated from source on {date.today().isoformat()}; {len(items)} tools._",
        "",
        "> Do not edit signatures manually. Run `python tools/generate_tool_reference.py` after changing tools.",
        "",
        "## Common conventions",
        "",
        "- File paths are server-side Windows paths unless a tool says otherwise.",
        "- Modeling distances are millimetres externally and converted to metres for COM.",
        "- Drawing sheet coordinates are metres where explicitly documented.",
        "- Tool handlers return a JSON string. Fields named `warnings` may contain partial-success details.",
        "- All SolidWorks COM work runs on the single STA worker through `sw.execute(...)`.",
        "- An explicit `file_path` activates that document before write operations.",
        "",
        "## Index",
        "",
        "| Tool | Group | Module |",
        "|---|---|---|",
    ]
    for item in sorted(items, key=lambda value: value["name"]):
        lines.append(
            f"| [`{item['name']}`](#{item['name'].replace('_', '-')}) | "
            f"{group_for(item['module'])} | `src/tools/{item['module']}.py` |"
        )

    current_group = None
    for item in items:
        group = group_for(item["module"])
        if group != current_group:
            lines.extend(["", f"## {group}", ""])
            current_group = group
        lines.extend([
            f"### `{item['name']}`",
            "",
            f"Source: `src/tools/{item['module']}.py:{item['line']}`",
            "",
            "```python",
            item["signature"],
            "```",
            "",
            item["doc"],
            "",
        ])

    OUTPUT.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    print(f"Wrote {OUTPUT} with {len(items)} tools")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
