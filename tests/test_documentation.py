"""Documentation and registration consistency checks."""

from __future__ import annotations

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _tool_nodes():
    result = []
    for path in (ROOT / "src" / "tools").glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.AsyncFunctionDef):
                continue
            for decorator in node.decorator_list:
                target = decorator.func if isinstance(decorator, ast.Call) else decorator
                if isinstance(target, ast.Attribute) and target.attr == "tool":
                    result.append((path.stem, node))
                    break
    return result


def test_all_tools_have_docstrings_and_expected_count():
    tools = _tool_nodes()
    assert len(tools) == 100
    assert all(ast.get_docstring(node) for _module, node in tools)


def test_generated_tool_reference_has_every_tool():
    expected = len(_tool_nodes())
    text = (ROOT / "docs" / "tool-reference.md").read_text(encoding="utf-8")
    assert text.count("\n### `") == expected
    assert "尚無 docstring" not in text


def test_test_matrix_has_every_tool():
    expected = len(_tool_nodes())
    text = (ROOT / "docs" / "test-matrix.md").read_text(encoding="utf-8")
    rows = [line for line in text.splitlines() if line.startswith("| `")]
    assert len(rows) == expected


def test_tier_specs_are_active():
    expected = [
        "tier0-infrastructure.md",
        "tier1-query.md",
        "tier2-drawing.md",
        "tier3-modeling.md",
        "tier4-integration.md",
    ]
    for name in expected:
        text = (ROOT / "docs" / "specs" / name).read_text(encoding="utf-8")
        assert "status: active" in text


def test_operations_and_testing_documents_exist():
    for name in (
        "operations-guide.md",
        "local-deployment.md",
        "troubleshooting.md",
        "testing-guide.md",
        "coverage-report.md",
        "test-matrix.md",
        "tool-reference.md",
    ):
        path = ROOT / "docs" / name
        assert path.is_file() and path.stat().st_size > 500


def test_readmes_and_handoff_report_current_tool_count():
    expected = str(len(_tool_nodes()))
    for name in ("README.md", "README.zh-TW.md", "HANDOFF.md", "CLAUDE.md"):
        text = (ROOT / name).read_text(encoding="utf-8")
        assert expected in text, f"{name} 未反映目前的 tool 數 {expected}"
        for stale in ("94 tools", "94 個", "89 tools", "89 個", "98 tools", "98 個"):
            assert stale not in text, f"{name} 仍殘留過期的 tool 數：{stale}"


def test_operational_docs_and_verifiers_do_not_hard_code_stale_tool_count():
    stale = re.compile(
        r"\b(?:89|94|98)(?:[- ]tools?| 個)|tool count is (?:89|94|98)\b|!= *(?:89|94|98)\b"
    )
    for path in (
        ROOT / "docs" / "operations-guide.md",
        ROOT / "docs" / "local-deployment.md",
        ROOT / "docs" / "testing-guide.md",
        ROOT / "tools" / "tier0_lifecycle_verify.py",
    ):
        match = stale.search(path.read_text(encoding="utf-8"))
        assert match is None, f"{path.name} 仍殘留過期的 tool 數：{match.group(0)}"


def test_all_verification_scripts_exist():
    for name in (
        "smoke_test.py",
        "tier0_lifecycle_verify.py",
        "tier1_verify.py",
        "tier2_verify.py",
        "tier3_verify.py",
        "tier4_verify.py",
    ):
        assert (ROOT / "tools" / name).is_file()
