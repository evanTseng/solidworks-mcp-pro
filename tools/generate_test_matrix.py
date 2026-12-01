"""Generate docs/test-matrix.md from registered tool definitions."""

from __future__ import annotations

import ast
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "src" / "tools"
OUTPUT = ROOT / "docs" / "test-matrix.md"

MODULE_MATRIX = {
    "file_ops": ("Tier 0/Core", "test_sw_docs.py; test_sw_connection.py; test_document_lifecycle.py", "smoke_test.py + tier0_lifecycle_verify.py"),
    "drawing": ("Core drawing", "test_drawing.py; test_custom_view.py", "tier1/2 verifier setup"),
    "annotation": ("Core annotation", "test_annotation_helpers.py", "tier2_verify.py workflow"),
    "export": ("Core export", "test_export_logic.py", "capture/PDF covered by existing workflow, not every mode"),
    "assembly": ("Core assembly analysis", "test_assembly.py", "tier3_verify.py assembly model"),
    "query": ("Tier 1", "test_query.py", "tier1_verify.py 6/6"),
    "sheet_ops": ("Tier 2", "test_tier2_drawing.py", "tier2_verify.py"),
    "symbols": ("Tier 2", "test_tier2_drawing.py", "tier2_verify.py"),
    "notes": ("Tier 2", "test_tier2_drawing.py", "tier2_verify.py"),
    "table_ops": ("Tier 2", "test_tier2_drawing.py; test_bom_table.py", "workflow-level; table variants unit-tested"),
    "views_extra": ("Tier 2", "test_tier2_drawing.py", "tier2_verify.py"),
    "balloons": ("Tier 2", "test_tier2_drawing.py; test_balloon.py", "workflow-level; options unit-tested"),
    "sketch_ops": ("Tier 3", "test_tier3_modeling.py", "tier3_verify.py"),
    "feature_ops": ("Tier 3", "test_tier3_modeling.py", "tier3_verify.py"),
    "modify_ops": ("Tier 3", "test_tier3_modeling.py", "tier3_verify.py"),
    "pattern_ops": ("Tier 3", "test_tier3_modeling.py", "tier3_verify.py safe failure + mirror"),
    "refgeom_ops": ("Tier 3", "test_tier3_modeling.py", "tier3_verify.py"),
    "assembly_ops": ("Tier 3", "test_tier3_modeling.py", "tier3_verify.py"),
    "interference_ops": ("Tier 3", "test_tier3_modeling.py", "tier3_verify.py"),
    "tier4_ops": ("Tier 4", "test_tier4_ops.py", "tier4_verify.py 10/10"),
}

REAL_TOOL_CASES = {
    "create_part", "create_assembly", "save_document", "rebuild_document",
    # Tier 1
    "get_custom_properties", "get_mass_properties", "get_bounding_box",
    "list_sheets_and_views", "get_document_info", "measure",
    # Tier 2 strict checks
    "set_sheet_properties", "add_center_lines_and_marks", "add_datum_and_gtol",
    "add_surface_finish", "add_weld_symbol", "add_note", "add_revision_symbol",
    "add_multi_jog_leader", "crop_view", "create_break_out_section",
    # Tier 3 chain
    "create_sketch", "model_sketch", "finish_sketch", "sketch_fillet",
    "fully_define_sketch", "extrude", "cut_extrude", "add_fillet", "add_chamfer",
    "add_shell", "list_model_edges", "list_model_faces", "insert_ref_plane_offset",
    "linear_pattern", "mirror_features", "list_model_features", "add_component",
    "check_interference", "create_exploded_view", "explode_demo_by_transform",
    "restore_explode_demo",
    # Tier 4
    "export_to_format", "print_drawing", "batch_export", "pack_and_go",
    "check_external_references",
}


def is_tool(node: ast.AsyncFunctionDef) -> bool:
    for decorator in node.decorator_list:
        target = decorator.func if isinstance(decorator, ast.Call) else decorator
        if isinstance(target, ast.Attribute) and target.attr == "tool":
            return True
    return False


def main() -> int:
    tools = []
    for path in sorted(TOOLS.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.AsyncFunctionDef) and is_tool(node):
                tier, unit, real = MODULE_MATRIX[path.stem]
                tools.append((node.name, path.stem, tier, unit, real))
    tools.sort(key=lambda row: row[0])

    lines = [
        "# Test Traceability Matrix",
        "",
        f"_Generated {date.today().isoformat()} from {len(tools)} MCP tools._",
        "",
        "## Verification layers",
        "",
        "- **Unit**: deterministic mock-COM behavior, validation, conversion, and failure paths.",
        "- **Real workflow**: temporary SolidWorks files through the actual MCP handler and STA worker.",
        "- A workflow-level mark means the module participates in a real chain, not every parameter combination.",
        "- Physical printing and destructive reference breaking are intentionally not automated.",
        "",
        "## Tier-level acceptance",
        "",
        "| Tier | Unit suites | Real verifier | Latest result |",
        "|---|---|---|---|",
        "| 0 | connection, timeout, docs, config, lifecycle | `smoke_test.py` + `tier0_lifecycle_verify.py` | 7/7 + 7/7 |",
        "| 1 | `test_query.py` | `tier1_verify.py` | 6/6 |",
        "| 2 | Tier 2 + drawing/annotation/table/balloon suites | `tier2_verify.py` | 10/10 |",
        "| 3 | `test_tier3_modeling.py` | `tier3_verify.py` | 20/20 |",
        "| 4 | `test_tier4_ops.py` + export logic | `tier4_verify.py` | 10/10 |",
        "",
        "## Tool matrix",
        "",
        "| Tool | Tier/group | Unit evidence | Real-machine evidence | Direct real case |",
        "|---|---|---|---|---|",
    ]
    for name, module, tier, unit, real in tools:
        lines.append(
            f"| `{name}` | {tier} | {unit} | {real} | "
            f"{'yes' if name in REAL_TOOL_CASES else 'workflow/unit only'} |"
        )

    lines.extend([
        "",
        "## Deliberate exclusions",
        "",
        "- `physical_print=true` is not automated because it sends an external physical action.",
        "- Breaking external references is not implemented; the Tier 4 checker is read-only.",
        "- `DeleteExplodeStep` is prohibited because it hangs the validated SolidWorks instance.",
        "- Native linear/circular pattern success is not expected; the real test verifies safe fast failure.",
        "",
        "Regenerate with `python tools/generate_test_matrix.py` after changing tool registration.",
    ])
    OUTPUT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Wrote {OUTPUT} with {len(tools)} tools")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
