# SolidWorks MCP Operations Guide

_Target: SolidWorks 2024 SP05 on Windows; Python 3.10+._

## 1. Install and configure

```powershell
cd solidworks-mcp-pro
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
Copy-Item .env.example .env
```

Configure `.env`:

- `SW_MCP_HOST`: default `127.0.0.1` (local only). For LAN clients, bind to the trusted
  LAN interface rather than `0.0.0.0`.
- `SW_MCP_PORT`: default 8080.
- `SW_MCP_TRANSPORT`: `streamable-http` (default) or `stdio`. With `stdio` the MCP client
  launches the server itself and `SW_MCP_HOST` / `SW_MCP_PORT` are ignored; see
  `docs/local-deployment.md`.
- `SW_MCP_SMB_PATH`: server-side output folder.
- `SW_MCP_SMB_CLIENT_PATH`: optional client-visible mapping of that folder.
- `SW_MCP_TEMPLATE`: drawing template (`.drwdot`).
- `SW_MCP_PAPER_SIZE`: default paper size.
- `SW_MCP_SW_EXIT_POLICY`: `owned` (default), `always`, or `never`. See "Connection lifecycle"
  in `docs/local-deployment.md`.
- `SW_MCP_SW_EXIT_TIMEOUT` / `SW_MCP_STUCK_TIMEOUT`: exit wait and hung-call threshold in seconds.

The server has no built-in authentication. Do not expose it to the public Internet.

## 2. Start and connect

SolidWorks does not need to be open first.

```powershell
.venv\Scripts\python src\server.py
```

Claude Code example:

```bash
claude mcp add --transport http solidworks http://<sw-host>:8080/mcp
```

Stop the server with `Ctrl+C`. The MCP process stops its COM worker; it does not save user documents automatically.

## 3. Tool reference

The complete generated reference is [`tool-reference.md`](tool-reference.md). It includes all 100 tool signatures, parameter types/defaults, source locations, and handler documentation.

Regenerate it after changing a tool:

```powershell
python tools/generate_tool_reference.py
```

## 4. Common conventions

- Paths refer to files on the SolidWorks host.
- Explicit `file_path` activates that document before write operations.
- Modeling lengths are millimetres unless documented otherwise.
- Drawing sheet positions are metres where documented.
- Most tools return JSON text containing status, readback, and optional `warnings`.
- A warning can mean partial success. Inspect `created`, counters, and output files.
- Write tools change the in-memory document but do not save unless a save/export tool is called.

## 5. Recommended workflows

### Tier 0 — connectivity check

```powershell
python -X utf8 tools/smoke_test.py
```

Use this first when COM connection, path activation, or timeout behavior is uncertain.

### Tier 0 — create and save native documents

Use `create_part` and `create_assembly` instead of direct `win32com` client code. Use `save_document` for Part／Assembly／Drawing and `rebuild_document` when a rebuild without save is required. Every SolidWorks COM action must remain behind the MCP endpoint and STA worker.

```text
create_part(output_path="C:\\jobs\\new_part.sldprt")
create_assembly(output_path="C:\\jobs\\new_assembly.sldasm")
save_document(file_path="C:\\jobs\\new_part.sldprt", rebuild=true)
```

### Tier 1 — inspect a model

Typical sequence:

1. `get_document_info(file_path)`
2. `get_custom_properties(file_path)`
3. `get_mass_properties(file_path)`
4. `get_bounding_box(file_path)`
5. `measure(file_path, ...)`

Example request:

> Open `C:\jobs\bracket.sldprt`, report its mass, volume, overall dimensions, active configuration, rebuild state, and custom properties. Do not save it.

### Tier 2 — complete a drawing

Typical sequence:

1. Open or create a drawing.
2. Insert standard views.
3. `set_sheet_properties` with scale/paper/revision table.
4. Add center marks, datum/GTOL, finish/weld symbols, notes, tables, and balloons.
5. Add crop/broken-out/auxiliary views as needed.
6. Capture and inspect the drawing.
7. Save only after explicit approval.

Title block examples:

- `title_block="*"`: use all notes in the sheet-format view.
- `title_block="DRAWN BY,CHECKED BY"`: include matching notes.

Profile points for crop/broken-out views are sheet coordinates in metres. Omit them to derive an inset rectangle from the target view.

### Tier 3 — model a part

Typical sequence:

1. `create_sketch(plane="top")`
2. `model_sketch(..., finish=False)`
3. Optional trim/offset/fillet/chamfer/convert/fully-define tools.
4. `finish_sketch()`
5. `extrude`, `revolve`, or `cut_extrude`.
6. Add model fillet/chamfer/shell and reference geometry.
7. Query feature/edge/face lists between topology changes.

Modeling APIs invalidate old face/edge pointers. Always call the list tools again after creating a feature.

Linear/circular pattern APIs are unavailable in the validated COM environment. Use `mirror_features` or create repeated features explicitly.

### Tier 3 — assemble and inspect

1. Create/open an assembly.
2. `add_component` or `insert_components`.
3. `fix_components` as required.
4. `add_mate` using exactly two references.
5. `check_interference`.
6. Optional exploded visualization.

`explode_demo_by_transform` changes component transforms in memory. Retain its returned `components` list and pass it to `restore_explode_demo` for exact restoration.

Never call `IConfiguration::DeleteExplodeStep`.

### Tier 4 — export

```text
export_to_format(format="step", file_path="C:\jobs\part.sldprt",
                 output_dir="C:\jobs\out")
```

Supported formats: STEP/STP, IGES/IGS, STL, Parasolid X_T/X_B, DXF, DWG.
Existing output files are not overwritten unless `overwrite=true`.

### Tier 4 — batch export

```text
batch_export(file_paths=[...], output_dir="C:\jobs\out",
             format="step", continue_on_error=true)
```

The tool processes files sequentially on the STA worker and closes only documents it opened.

### Tier 4 — print

Safe print-to-file:

```text
print_drawing(file_path="C:\jobs\drawing.slddrw",
              printer="<installed printer>",
              output_path="C:\jobs\out\drawing.prn",
              pages=[[1, 2]])
```

Physical printing requires `physical_print=true`. Confirm printer, page range, and copies before invoking it.

### Tier 4 — Pack and Go

```text
pack_and_go(file_path="C:\jobs\machine.sldasm",
            destination="C:\jobs\package", flatten=true)
```

The validated machine uses the dependency-copy fallback because native `GetPackAndGo` is rejected by the COM server. In fallback mode:

- `flatten` must be true.
- Prefix/suffix must be empty.
- Same-name collisions stop the operation.

### Tier 4 — external references

`check_external_references` is read-only. It reports dependency paths and whether each file exists. It never breaks references.

## 6. Verification

```powershell
python -m pytest tests/ -q
python -X utf8 tools/smoke_test.py
python -X utf8 tools/tier0_lifecycle_verify.py
python -X utf8 tools/tier1_verify.py
python -X utf8 tools/tier2_verify.py
python -X utf8 tools/tier3_verify.py
python -X utf8 tools/tier4_verify.py
```

All real-machine scripts use temporary files. Do not point them at user production files.

## 7. Recovery rules

- If a write operation fails, close the affected user document without saving unless the user explicitly wants to keep partial changes.
- If the COM worker times out, do not immediately submit more writes. Check whether SolidWorks is responsive first.
- If SolidWorks is unresponsive, request approval before force-closing it when user documents may be open.
- For exploded visualization, use `restore_explode_demo` before closing or saving.
- Never overwrite an existing export unless the caller explicitly requests it.
