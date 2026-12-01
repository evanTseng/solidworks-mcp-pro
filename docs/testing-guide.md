# Testing Guide

## Test layers

### Unit tests

Unit tests mock COM and validate input contracts, unit conversion, method signatures, result parsing, fallback behavior, and error paths. SolidWorks is not required, but Tier 3/4 modules require pywin32 to import on Windows.

### Real-machine acceptance

Real verifiers call the actual FastMCP tool handlers and STA worker against SolidWorks 2024 SP05. They use temporary files and close documents without saving post-verification mutations.

| Tier | Script | Checks |
|---|---|---:|
| 0 | `tools/smoke_test.py` + `tools/tier0_lifecycle_verify.py` | 7 + 7 |
| 1 | `tools/tier1_verify.py` | 6 |
| 2 | `tools/tier2_verify.py` | 10 |
| 3 | `tools/tier3_verify.py` | 20 |
| 4 | `tools/tier4_verify.py` | 10 |

## Low-memory unit execution

Run each test file in a separate Python process. This prevents pytest plugins and mock graphs from accumulating across the suite.

```powershell
foreach ($file in Get-ChildItem tests\test_*.py) {
    python -m pytest $file.FullName -q
    if ($LASTEXITCODE -ne 0) { break }
}
```

The validated per-process peak is approximately 101 MB. The previous unbounded mate MagicMock chain has been replaced with cycle-limited tests and product traversal guards.

## Standard commands

```powershell
# One module
python -m pytest tests/test_query.py -q

# One case
python -m pytest tests/test_query.py::test_measure_returns_distance -v

# Collection count
python -m pytest tests/ --collect-only -q

# Full suite when memory is not constrained
python -m pytest tests/ -q
```

## Real-machine sequence

Run in tier order so infrastructure failures stop before write-heavy checks:

```powershell
python -X utf8 tools/smoke_test.py
python -X utf8 tools/tier0_lifecycle_verify.py
python -X utf8 tools/tier1_verify.py
python -X utf8 tools/tier2_verify.py
python -X utf8 tools/tier3_verify.py
python -X utf8 tools/tier4_verify.py
```

### Safety rules

- Do not run verifiers against user production files.
- Tier 1–4 scripts create `%TEMP%\sw_tierN_*` data.
- Tier 2 operations are not saved after the baseline drawing is created.
- Physical printing is not part of automated acceptance; Tier 4 uses a FILE: port.
- External-reference breaking is not implemented.
- Never call `DeleteExplodeStep`.
- If SolidWorks becomes unresponsive and user documents may be open, request approval before force-closing it.

## Coverage

Install development dependencies:

```powershell
pip install -e ".[dev]"
```

Collect coverage one test file per process:

```powershell
python -m coverage erase
foreach ($file in Get-ChildItem tests\test_*.py) {
    python -m coverage run --parallel-mode --source=src -m pytest $file.FullName -q
    if ($LASTEXITCODE -ne 0) { break }
}
python -m coverage combine
python -m coverage report -m
python tools/generate_coverage_report.py
```

Current aggregate line coverage is documented in [`coverage-report.md`](coverage-report.md). COM integration acceptance is tracked separately because mock line coverage cannot prove SolidWorks behavior.

## Traceability

[`test-matrix.md`](test-matrix.md) maps all 100 tools to:

- tier/group,
- unit suite,
- real-machine workflow,
- direct real case or workflow/unit-only status.

Regenerate after tool changes:

```powershell
python tools/generate_test_matrix.py
python tools/generate_tool_reference.py
```

## Adding behavior

Every behavior change requires:

1. A unit test for validation/conversion/failure behavior.
2. A real verifier case when the behavior depends on actual COM semantics.
3. An update to the corresponding active spec.
4. Regeneration of tool reference and test matrix when a tool signature changes.
5. A coverage run to ensure the aggregate result does not regress without explanation.

## Pass criteria

A work slice is complete when:

- all relevant unit shards pass,
- the affected tier verifier passes,
- source compiles,
- tool count and generated reference agree,
- active spec and test matrix match implementation,
- no user file was saved or overwritten during verification.
