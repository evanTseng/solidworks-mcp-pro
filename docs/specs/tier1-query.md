---
status: active
tier: 1
target: SolidWorks 2024 SP05
---

# Tier 1 Read-only Query Specification

## Scope

Tier 1 exposes six read-only engineering queries in `src/tools/query.py`:

- `get_custom_properties`
- `get_mass_properties`
- `get_bounding_box`
- `list_sheets_and_views`
- `get_document_info`
- `measure`

## Common contract

- Tools accept an explicit server-side `file_path` or use ActiveDoc as documented.
- Explicit paths are resolved and activated through Tier 0.
- Tools do not save, rebuild destructively, suppress, delete, or change model geometry.
- Results are JSON-safe dictionaries serialized by the MCP handler.
- SI values from COM remain SI unless the response field explicitly names another unit.
- Missing optional COM data is `null` or accompanied by `note`/`warnings`; it is not fabricated.

## Tool behavior

### Custom properties

Return document and configuration properties with name, raw value, resolved value, type, and linked state. Empty property sets are valid.

### Mass properties

Return mass, volume, surface area, center of mass, density, and inertia data when available. The values must be internally consistent within normal SolidWorks tolerance.

### Bounding box

Return min/max, size, and center. Body bounding boxes are supported. Fully lightweight assembly components may return a documented limitation instead of false geometry.

### Sheets and views

For drawings, return all sheets and model views with names, types, scale, referenced model, and dimension count where available. Exclude or identify the sheet-format view.

### Document information

Return path, document type, configurations, active configuration, rebuild state, and feature errors/warnings where available.

### Measure

Activate the target document before measurement. Convert SolidWorks sentinel `-1` values to `null`. Reject unresolved selections instead of returning zero.

## Safety

- `safe_get`/`safe_call` may suppress optional-member COM failures only; mandatory data failures must become `SWError`.
- Measurement selection is cleared before and after the operation when possible.
- No query may leave a document modified or saved.

## Acceptance

- `tests/test_query.py`
- `python -X utf8 tools/tier1_verify.py`

Real-machine acceptance compares mass, volume, bounding box, properties, document info, sheet/view enumeration, and a known-distance measurement against values created in the temporary test model.
