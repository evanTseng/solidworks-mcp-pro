---
status: active
tier: 2
target: SolidWorks 2024 SP05
---

# Tier 2 Drawing Completion Specification

## Scope

Tier 2 contains 22 tools across:

- `sheet_ops.py`: sheet properties, title block, revision table.
- `symbols.py`: center marks/connection lines, datum/GTOL, surface finish, weld symbols.
- `notes.py`: hole callouts/table, revision symbols, positioned notes, multi-jog leaders.
- `table_ops.py`: list/insert/export/sort tables.
- `views_extra.py`: detailed view listing, auxiliary/break/crop/broken-out views.
- `balloons.py`: list/add/edit balloons.

The exact signatures are authoritative in `docs/tool-reference.md`.

## Common contract

- All tools require a drawing document and reject part/assembly input.
- Drawing sheet coordinates are metres unless a parameter explicitly says millimetres.
- Write operations do not save the drawing automatically.
- Insert APIs returning `None` are verified by counters, object return, or readback.
- Methods unavailable in late binding use `sw_binding.bind()` with the SolidWorks 2024 interface.
- `sheet.GetViews` is treated as a snapshot and reacquired after view creation.

## Sheet setup

- Scale and size are validated by readback.
- Revision table uses the SW 2024 seven-argument signature and may add an initial revision value.
- `title_block="*"` or `"all"` selects all sheet notes; comma-separated text selects matching notes for `InsertTitleBlock(INote[])`.
- Existing title blocks are not duplicated.

## Symbols and notes

- Hole center marks use `AutoInsertCenterMarks2`; multi-hole views use linear connection lines.
- GTOL uses complete frame setters and treats successful setter return as creation evidence.
- Surface finish and weld arguments follow the local 2024 typelib order.
- Positioned notes use `CreateText2` so x/y/z are not merely echoed.
- Multi-jog leader points are `IMathPoint` objects marshalled as an IDispatch VARIANT array.
- Revision symbols require a revision table and a revision value.

## Advanced views

- Break view inserts one `IBreakLine`, sets both positions, rebuilds, then calls `BreakView`.
- Crop and broken-out section create a closed sketch profile in the target view and select it before the operation.
- Supplied profile points are validated; omitted profiles derive an inset rectangle from the view outline.

## Tables and balloons

- Table export verifies the output file.
- BOM sorting rejects non-BOM tables.
- Balloon style/size values use official SW 2024 enums.
- If a view does not expose notes, listing returns a warning rather than claiming no balloons exist.

## Safety

- Verification works only on temporary drawings and never saves Tier 2 mutations after the baseline drawing is created.
- User drawings must be opened, operated, inspected, and closed without save during verification.

## Acceptance

- `tests/test_tier2_drawing.py`
- `tests/test_annotation_helpers.py`
- `tests/test_balloon.py`
- `tests/test_bom_table.py`
- `tests/test_drawing.py`
- `tests/test_custom_view.py`
- `python -X utf8 tools/tier2_verify.py`

The real verifier must pass revision table/value, center marks and connection lines, datum/GTOL, surface finish, weld, positioned note, revision symbol, multi-jog leader, crop, and broken-out section.
