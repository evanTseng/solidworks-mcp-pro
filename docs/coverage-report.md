# Coverage Report

_Generated 2026-11-29 from isolated per-file pytest coverage runs._

## Summary

- Statements: 6456
- Covered: 3685
- Missing: 2771
- Line coverage: **57.1%**
- Pytest cases: **396/396 passed** during this coverage run.
- Real-machine acceptance: Tier 0 smoke 7/7 + MCP lifecycle 7/7, Tier 1 6/6, Tier 2 10/10, Tier 3 20/20, Tier 4 10/10.

Coverage is not a substitute for COM integration testing. Many branches are SolidWorks-version-specific
fallbacks that are exercised by the real verifiers rather than mock unit tests.

## Tier 0 / infrastructure

| Module | Statements | Missing | Coverage |
|---|---:|---:|---:|
| `src\config.py` | 10 | 0 | 100.0% |
| `src\errors.py` | 14 | 3 | 78.6% |
| `src\sw_binding.py` | 185 | 121 | 34.6% |
| `src\sw_connection.py` | 130 | 20 | 84.6% |
| `src\sw_constants.py` | 20 | 0 | 100.0% |
| `src\sw_docs.py` | 92 | 11 | 88.0% |

## Core Phase 1–3

| Module | Statements | Missing | Coverage |
|---|---:|---:|---:|
| `src\tools\annotation.py` | 1217 | 608 | 50.0% |
| `src\tools\assembly.py` | 220 | 186 | 15.5% |
| `src\tools\drawing.py` | 316 | 150 | 52.5% |
| `src\tools\export.py` | 184 | 121 | 34.2% |
| `src\tools\file_ops.py` | 173 | 87 | 49.7% |

## Tier 1

| Module | Statements | Missing | Coverage |
|---|---:|---:|---:|
| `src\tools\query.py` | 281 | 70 | 75.1% |
| `src\tools\query_common.py` | 72 | 11 | 84.7% |

## Tier 2

| Module | Statements | Missing | Coverage |
|---|---:|---:|---:|
| `src\tools\sheet_ops.py` | 178 | 74 | 58.4% |
| `src\tools\symbols.py` | 258 | 80 | 69.0% |
| `src\tools\notes.py` | 253 | 126 | 50.2% |
| `src\tools\table_ops.py` | 190 | 99 | 47.9% |
| `src\tools\views_extra.py` | 317 | 140 | 55.8% |
| `src\tools\balloons.py` | 221 | 88 | 60.2% |

## Tier 3

| Module | Statements | Missing | Coverage |
|---|---:|---:|---:|
| `src\tools\model_common.py` | 176 | 118 | 33.0% |
| `src\tools\sketch_ops.py` | 332 | 131 | 60.5% |
| `src\tools\feature_ops.py` | 169 | 62 | 63.3% |
| `src\tools\modify_ops.py` | 211 | 54 | 74.4% |
| `src\tools\pattern_ops.py` | 160 | 50 | 68.8% |
| `src\tools\refgeom_ops.py` | 208 | 60 | 71.2% |
| `src\tools\assembly_ops.py` | 383 | 141 | 63.2% |
| `src\tools\interference_ops.py` | 104 | 26 | 75.0% |

## Tier 4

| Module | Statements | Missing | Coverage |
|---|---:|---:|---:|
| `src\tools\tier4_ops.py` | 328 | 80 | 75.6% |

## Interpretation and follow-up

- Tier 0 connection/docs logic and query conversion logic have strong deterministic unit coverage.
- Low line percentages in legacy core modules are dominated by handler wrappers, screenshot paths, and
  SolidWorks-only branches; they still have targeted unit suites and tier workflow verification.
- `sw_binding.py` contains typelib discovery and live QueryInterface paths that cannot be faithfully covered
  without a real COM server; Tier 2–4 verifiers exercise those paths.
- New behavior must add a regression test. Coverage should not decrease without a documented reason.

Recreate the data with isolated `coverage run --parallel-mode --source=src -m pytest <file>` runs,
then `coverage combine` and `python tools/generate_coverage_report.py`.
