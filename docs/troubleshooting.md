# Troubleshooting SolidWorks MCP

## Server does not start

### `ModuleNotFoundError`

Activate the venv and install requirements:

```powershell
.venv\Scripts\pip install -r requirements.txt
```

### Port 8080 is already in use

Change `SW_MCP_PORT` in `.env`, or stop the process already listening on that port.

## MCP client cannot connect

- Confirm the server log shows the expected host and port.
- Use the SolidWorks host's LAN address, not `localhost`, from another machine.
- Verify Windows Firewall allows only the intended client IPs.
- Do not expose the unauthenticated endpoint to the Internet.

## SolidWorks COM errors

### `RPC_E_WRONG_THREAD`

A COM object was used outside the STA worker. Move all COM access into the callable passed to `sw.execute()` and do not retain COM objects across threads.

### `找不到成員` / member not found

SW 2024 late binding frequently exposes methods as properties. Check the project pitfall tables. Write APIs may require `sw_binding.bind()` to the exact interface.

### `類型不符` / type mismatch

Typical causes:

- Passing `None` to a byref parameter.
- Passing a Python tuple where a raw IDispatch VARIANT array is required.
- Calling a generated wrapper with a manual VARIANT where it expects a plain integer out-parameter placeholder.
- Using a late-bound overload instead of the early-bound interface.

### `-2147024156` / 要求的操作需要提升權限

SolidWorks and the MCP server run at different privilege levels. A common cause is the
"Run this program as an administrator" compatibility setting on `SLDWORKS.exe`
(`AppCompatFlags\Layers` = `RUNASADMIN`). Windows blocks COM between an elevated
SolidWorks and a non-elevated Python process, so the COM worker exits at startup and
every tool call then reports a 30 s COM timeout. Either run SolidWorks without
elevation or start the server from an elevated terminal, so both run at the same level.

### Screenshots show only the background

`capture_view` succeeds but the image is blank when the document has no solid bodies
(for example, a part saved before any feature was added). Open a model with geometry
before capturing.

### COM timeout

A timeout does not prove SolidWorks stopped the operation. Check SolidWorks responsiveness before retrying. Repeated writes can queue behind the still-running call.

## Wrong document was modified

Explicit paths should activate through `resolve_document(..., activate=True)`. If multiple files are open and behavior targets the wrong one, verify the tool uses the common resolver rather than a cached ActiveDoc.

## Insert API returned `None`

Do not treat this as automatic failure. Check the corresponding feature/view/annotation counter or active-sketch state. The tool should report its readback evidence.

## Drawing problems

### Crop or broken-out section fails

- Confirm the target view exists.
- Supply a valid closed profile with at least three points, or omit it to use the derived inset rectangle.
- Coordinates are sheet metres.
- Reacquire the sheet/view after creating another view.

### Center marks are missing

- The view must expose circular hole edges.
- Center connection lines require at least two holes in the same view.
- Fillets and slots may require different auto-insert options than holes.

### Revision symbol is missing

Create a revision table and add a revision value first, then insert the revision symbol.

### Balloon listing is empty

Some model views do not expose notes through `GetNotes`. An empty list with a warning does not prove the drawing has no balloons.

## Modeling problems

### Feature creation fails after a valid sketch

- Confirm the intended document is ActiveDoc.
- Confirm the sketch is closed before creating the feature.
- Confirm depth/radius/thickness values are positive.
- Re-list features and geometry after every topology change.

### Linear/circular pattern fails

This is a validated SW 2024 COM limitation. Do not enable the `CreateDefinition` fallback; it made SolidWorks unresponsive. Use mirror or repeated explicit features.

### Exploded view steps cannot be created

Use `explode_demo_by_transform` only for visualization and retain the returned transforms. Restore with `restore_explode_demo`. Never call `DeleteExplodeStep`.

## Tier 4 problems

### Export reports success but no file exists

The Tier 4 tool treats this as failure. Check output directory permissions, format/document compatibility, and whether the target already exists with `overwrite=false`.

### Print-to-file creates no file

- Use an installed printer driver that supports a FILE: port.
- Confirm the output extension and directory are writable.
- Avoid prompt-based ports such as `PORTPROMPT:` in unattended verification.

### Pack and Go uses fallback

The validated COM server rejects native `GetPackAndGo`. Fallback requirements:

- `flatten=true`
- no prefix/suffix
- no duplicate basenames among dependencies

### External reference count differs from feature references

`check_external_references` reports document dependencies, not every feature-level in-context reference. It is intended for missing file detection and remains read-only.

## Test process uses excessive memory

Run tests one file per Python process. Avoid unbounded MagicMock feature chains. Product traversal helpers enforce cycle and count limits. The verified per-process peak is below 100 MB.
