---
status: active
tier: 4
target: SolidWorks 2024 SP05
---

# Tier 4 Output and Integration Specification

## Scope

Five tools in `src/tools/tier4_ops.py`:

- `export_to_format`
- `print_drawing`
- `batch_export`
- `pack_and_go`
- `check_external_references`

## Format export

- Supported: STEP/STP, IGES/IGS, STL, Parasolid X_T/X_B, DXF, DWG.
- STEP/IGES/STL/Parasolid accept parts and assemblies.
- DXF/DWG accept parts and drawings.
- Format is driven by the output extension.
- `SaveAs3` is primary; `SaveAs2` is fallback.
- Early-bound wrappers receive plain integer placeholders for Errors/Warnings out parameters.
- Success requires an actual non-empty output file.
- Source SolidWorks files are never overwritten; existing outputs require `overwrite=true`.

## Printing

- Only drawings are accepted.
- Default behavior does not submit a physical print job.
- Caller must supply `output_path`, or explicitly set `physical_print=true`.
- Page ranges are inclusive one-based `[first,last]` pairs.
- Print-to-file success requires an actual output file.

## Batch export

- At least one input path is required.
- Batch processing is a sequential STA workflow, not 3DEXPERIENCE `RunBatchSaveProcess`.
- Each item records success or error.
- `continue_on_error=false` stops after the first failed item.
- Only documents opened by the batch tool are closed by it.

## Pack and Go

- Native Pack and Go is attempted first.
- The validated SW 2024 COM server rejects `GetPackAndGo()` despite its typelib declaration.
- Safe fallback uses `GetDocumentDependencies2` and copies the root plus dependencies.
- Fallback supports `flatten=true` only and rejects prefix/suffix.
- Basename collisions stop the operation.
- ZIP uses a temporary staging directory and removes it afterward.

## External references

- `check_external_references` is read-only.
- It uses `GetDocumentDependencies2` for ordinary assembly/drawing dependencies.
- Each reference reports display name, path, existence, and resolved/broken status.
- It never calls Break external reference APIs.

## Acceptance

- `tests/test_tier4_ops.py`
- `tests/test_export_logic.py`
- `python -X utf8 tools/tier4_verify.py`

Real acceptance includes STEP, IGES, STL, Parasolid, DXF, DWG, two-file batch STEP, two resolved assembly dependencies, three-document Pack and Go, and print-to-file without physical paper output.
