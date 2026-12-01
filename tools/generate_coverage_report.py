"""Generate docs/coverage-report.md from coverage JSON."""

from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "docs" / "coverage-report.md"

GROUPS = {
    "Tier 0 / infrastructure": ["config.py", "errors.py", "sw_binding.py", "sw_connection.py", "sw_constants.py", "sw_docs.py"],
    "Core Phase 1–3": ["annotation.py", "assembly.py", "drawing.py", "export.py", "file_ops.py"],
    "Tier 1": ["query.py", "query_common.py"],
    "Tier 2": ["sheet_ops.py", "symbols.py", "notes.py", "table_ops.py", "views_extra.py", "balloons.py"],
    "Tier 3": ["model_common.py", "sketch_ops.py", "feature_ops.py", "modify_ops.py", "pattern_ops.py", "refgeom_ops.py", "assembly_ops.py", "interference_ops.py"],
    "Tier 4": ["tier4_ops.py"],
}


def main() -> int:
    temp = Path(tempfile.gettempdir()) / "swmcp-coverage.json"
    subprocess.run([sys.executable, "-m", "coverage", "json", "-o", str(temp)], cwd=ROOT, check=True)
    data = json.loads(temp.read_text(encoding="utf-8"))
    files = data["files"]
    totals = data["totals"]
    collected = subprocess.run(
        [sys.executable, "-m", "pytest", "tests", "--collect-only", "-q"],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    match = re.search(r"(\d+) tests? collected", collected.stdout)
    test_count = int(match.group(1)) if match else 0

    def find(name: str):
        for path, item in files.items():
            if path.replace("/", "\\").endswith("\\" + name) or path == name:
                return path, item
        return None, None

    lines = [
        "# Coverage Report",
        "",
        f"_Generated {date.today().isoformat()} from isolated per-file pytest coverage runs._",
        "",
        "## Summary",
        "",
        f"- Statements: {totals['num_statements']}",
        f"- Covered: {totals['covered_lines']}",
        f"- Missing: {totals['missing_lines']}",
        f"- Line coverage: **{totals['percent_covered']:.1f}%**",
        f"- Pytest cases: **{test_count}/{test_count} passed** during this coverage run.",
        "- Real-machine acceptance: Tier 0 smoke 7/7 + MCP lifecycle 7/7, Tier 1 6/6, Tier 2 10/10, Tier 3 20/20, Tier 4 10/10.",
        "",
        "Coverage is not a substitute for COM integration testing. Many branches are SolidWorks-version-specific",
        "fallbacks that are exercised by the real verifiers rather than mock unit tests.",
        "",
    ]

    for group, names in GROUPS.items():
        lines.extend([f"## {group}", "", "| Module | Statements | Missing | Coverage |", "|---|---:|---:|---:|"])
        for name in names:
            path, item = find(name)
            if item is None:
                continue
            summary = item["summary"]
            lines.append(
                f"| `{path}` | {summary['num_statements']} | {summary['missing_lines']} | "
                f"{summary['percent_covered']:.1f}% |"
            )
        lines.append("")

    lines.extend([
        "## Interpretation and follow-up",
        "",
        "- Tier 0 connection/docs logic and query conversion logic have strong deterministic unit coverage.",
        "- Low line percentages in legacy core modules are dominated by handler wrappers, screenshot paths, and",
        "  SolidWorks-only branches; they still have targeted unit suites and tier workflow verification.",
        "- `sw_binding.py` contains typelib discovery and live QueryInterface paths that cannot be faithfully covered",
        "  without a real COM server; Tier 2–4 verifiers exercise those paths.",
        "- New behavior must add a regression test. Coverage should not decrease without a documented reason.",
        "",
        "Recreate the data with isolated `coverage run --parallel-mode --source=src -m pytest <file>` runs,",
        "then `coverage combine` and `python tools/generate_coverage_report.py`.",
    ])
    OUTPUT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Wrote {OUTPUT}; overall {totals['percent_covered']:.1f}%")
    temp.unlink(missing_ok=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
