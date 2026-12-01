---
status: active
tier: 0
target: SolidWorks 2024 SP05
---

# Tier 0 Infrastructure Specification

## Purpose

Provide a deterministic, thread-safe foundation for every MCP tool, including native Part／Assembly creation, rebuild, save, open, close, and list operations through the same STA worker.

## Required behavior

### STA worker

- `SWConnection` is a process singleton.
- `start()` creates one dedicated STA COM worker and initializes COM on that thread.
- Every SolidWorks COM access executes through `SWConnection.execute()`.
- `get_app()` and `get_active_doc()` reject calls from any other thread.
- `shutdown()` stops the queue and uninitializes COM without saving documents.

### Execution and timeout

- Default COM timeout is 30 seconds.
- `execute(..., timeout=N)` supports a per-call override.
- Timeout raises `SWTimeoutError` and identifies the callable.
- A timed-out COM call may still occupy the STA worker; callers must not assume cancellation reached SolidWorks.

### Document resolution

`resolve_document(file_path, allow_open=True, activate=True)` must:

1. Return ActiveDoc when no path is supplied.
2. Search full path, then basename, among open documents.
3. Open a supported closed document with `OpenDoc6` when permitted.
4. Reject missing or unsupported paths with `SWFileError`.
5. Activate an explicitly named document with `ActivateDoc3` by default.
6. Return `doc`, canonical path, source, errors, and warnings.

Activation is mandatory by default because many SolidWorks write APIs operate on ActiveDoc even when invoked through another document object.

### Native document lifecycle

- `create_part` uses `NewDocument` with a `.prtdot`, validates the `.sldprt` target, refuses existing files unless `overwrite=true`, saves, and verifies the file.
- `create_assembly` follows the same contract with `.asmdot` and `.sldasm`.
- `rebuild_document` uses early-bound `IModelDoc2::ForceRebuild3` and never saves.
- `save_document` optionally rebuilds, supports current-path save or Save As, and verifies the resulting native file.
- These tools run only through `sw.execute()`; client scripts must not import `pythoncom` or `win32com` for SolidWorks operations.

### Constants and errors

- Document types, open/save options, and error descriptions live in `sw_constants.py`.
- Tools must not redefine shared constants.
- COM/domain failures use `SWError`; MCP handlers convert them to `ToolError`.
- Unknown COM errors must retain the original message.

### Binding

- `sw_binding.py` loads the SolidWorks 2024 gen_py module without `EnsureDispatch`.
- `bind()` uses `QueryInterface(IID_IDispatch)` and is only called on the STA worker.
- `feature_list()` and mate traversal have cycle/size limits.
- COM pointers are reacquired after topology-changing operations.

## Security and deployment

- The HTTP server has no built-in authentication.
- Deploy only on a trusted LAN, bind to a specific interface when possible, and restrict the port with Windows Firewall.
- Secrets and internal paths belong in `.env`, never source or logs.

## Acceptance

- `tests/test_sw_connection.py`
- `tests/test_sw_connection_timeout.py`
- `tests/test_sw_docs.py`
- `tests/test_config.py`
- `python -X utf8 tools/smoke_test.py`
- `python -X utf8 tools/tier0_lifecycle_verify.py`

A Tier 0 release passes both 7-item verifiers, creates/saves/rebuilds/closes Part, Assembly, and Drawing through an MCP session without direct COM imports, resolves the same explicit document twice without reopening it, activates the target among multiple open documents, and closes only documents opened by the verifier.
