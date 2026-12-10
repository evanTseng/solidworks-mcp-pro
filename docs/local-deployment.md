# Local Kiro CLI Deployment

## Current topology

```text
Kiro CLI -> http://127.0.0.1:8080/mcp
         -> FastMCP Streamable HTTP
         -> single STA COM worker
         -> SolidWorks 2024 SP05
```

The server binds to localhost only (`127.0.0.1`, also the built-in default when
`SW_MCP_HOST` is unset). It is not reachable from other LAN hosts or the public Internet.

## Configuration files

### Server

`.env` contains:

- `SW_MCP_HOST=127.0.0.1`
- `SW_MCP_PORT=8080`
- a local output directory (for example `C:\mcp-share`)
- the installed SolidWorks 2024 drawing template
- A3 default paper size

`.env` is ignored by Git and must not be committed.

### Kiro workspace

`.kiro/settings/mcp.json`:

```json
{
  "mcpServers": {
    "solidworks": {
      "url": "http://127.0.0.1:8080/mcp"
    }
  }
}
```

Kiro CLI hot-reloads this file at the next idle boundary.

## stdio transport (optional)

Some MCP clients only speak stdio. Set
`SW_MCP_TRANSPORT=stdio` and let the client start the server as a subprocess:

```json
{
  "mcpServers": {
    "solidworks": {
      "command": "python",
      "args": [
        "-X", "utf8",
        "C:\\path\\to\\solidworks-mcp-pro\\src\\server.py"
      ],
      "env": { "SW_MCP_TRANSPORT": "stdio" }
    }
  }
}
```

- The client owns the server process: it starts and stops it. Do not also run the
  background HTTP server for the same client.
- `SW_MCP_HOST` / `SW_MCP_PORT` are not used and no port is opened.
- stdout carries the MCP protocol. Server logs go to stderr, so do not add `print()`
  calls to server code.
- `.env` is still loaded from the project root, so the output folder and template
  settings stay the same.
- Each client process starts its own COM worker. Avoid running an HTTP server and a
  stdio server against the same SolidWorks at the same time.
- Some clients force-kill the server about two seconds after closing stdin. SolidWorks
  still exits because `ExitApp` is requested first, but the session record may stay
  behind; the next start removes it.

## Connection lifecycle

The server tracks whether it launched SolidWorks itself (`owned`) or attached to an
instance that was already running. `SW_MCP_SW_EXIT_POLICY` decides what is closed:

| Policy | On server stop / reconnect |
|---|---|
| `owned` (default) | Close only the SolidWorks the server launched; keep a user-started instance |
| `always` | Close whichever SolidWorks the server connected to (unsaved work is lost) |
| `never` | Release COM only |

Closing means `CloseAllDocuments(True)` + `ExitApp()` with **no save**, then a forced
terminate after `SW_MCP_SW_EXIT_TIMEOUT` seconds.

- **Normal stop** (Ctrl+C, Ctrl+Break, console window closed, stdio client closed):
  COM is released and SolidWorks is closed per the policy.
- **Crash or hard kill** (`Stop-Process`, `taskkill /F`, Task Manager): no cleanup can
  run. Each server writes `logs/sw_session_<pid>.json`; the next start finds records
  whose server no longer exists and terminates the SolidWorks they launched. Records of a
  server that is still running are only reported, never touched.
- **Startup**: the connection is health-checked (`RevisionNumber`). A failed connection
  is reported immediately instead of as a 30 s timeout, and the server keeps running;
  the next tool call tries to connect again.
- **During use**: the next tool call rebuilds the connection when a call failed with a
  disconnect HRESULT, the SolidWorks process has exited, or a health check after a
  timeout fails. The failed call is **not** retried automatically. If the timed-out call
  is still running, new calls report "still processing" until it has held the worker for
  `SW_MCP_STUCK_TIMEOUT` seconds; then the connection is rebuilt and the hung owned
  SolidWorks is terminated.
- A hung SolidWorks that the server did not launch is never terminated under `owned`.
  Close it manually or use `always`.

Verify on a real machine with `python -X utf8 tools/lifecycle_verify.py` (terminates
SolidWorks; it aborts if SolidWorks has open documents).

## Foreground start

```powershell
cd C:\path\to\solidworks-mcp-pro
python -X utf8 src\server.py
```

Use `Ctrl+C` for a normal foreground shutdown.

## Background start

```powershell
$root = 'C:\path\to\solidworks-mcp-pro'
$logs = Join-Path $root 'logs'
New-Item -ItemType Directory -Path $logs -Force | Out-Null

$p = Start-Process python `
  -ArgumentList @('-X', 'utf8', 'src\server.py') `
  -WorkingDirectory $root `
  -RedirectStandardOutput (Join-Path $logs 'server.stdout.log') `
  -RedirectStandardError (Join-Path $logs 'server.stderr.log') `
  -PassThru

Set-Content (Join-Path $logs 'server.pid') $p.Id
```

Logs and PID files live under `logs/`, which is ignored by Git.

## Health checks

### Port

```powershell
Get-NetTCPConnection -LocalPort 8080 -State Listen
```

Expected bind address: `127.0.0.1`.

### Logs

```powershell
Get-Content logs\server.stderr.log -Tail 30
```

Expected messages include:

- SolidWorks COM connection succeeded.
- COM worker started.
- StreamableHTTP session manager started.
- Uvicorn listening on `http://127.0.0.1:8080`.

### MCP protocol

Use an MCP client session to initialize, list tools, and call `list_open_documents`. The expected tool count is 100.

## Stop a background server

First confirm the PID belongs to this deployment:

```powershell
$pidValue = [int](Get-Content logs\server.pid)
Get-CimInstance Win32_Process -Filter "ProcessId=$pidValue" |
  Select-Object ProcessId, Name, CommandLine
```

Then stop only that Python server process:

```powershell
Stop-Process -Id $pidValue
Remove-Item logs\server.pid -ErrorAction SilentlyContinue
```

This is a hard kill, so the server cannot close SolidWorks. A SolidWorks instance the
server launched stays open until the next server start, which terminates it (see
"Connection lifecycle"). A SolidWorks you started yourself is kept under the default
`owned` policy. To close SolidWorks immediately, stop the server from its own console
with Ctrl+C or Ctrl+Break instead.

## Restart

1. Stop the PID recorded in `logs/server.pid` after verifying its command line.
2. Confirm port 8080 is free.
3. Start the background process again.
4. Confirm the port, logs, MCP initialization, and 100-tool count.

## Security boundary

- No built-in MCP authentication is enabled.
- Keep `SW_MCP_HOST=127.0.0.1` for local-only use.
- Do not switch to `0.0.0.0` without firewall rules, source-IP restrictions, and an explicit LAN deployment decision.
- Physical printing still requires `physical_print=true`.
- External-reference checks remain read-only.

## Persistence

This deployment is currently a user background process. It does **not** auto-start after Windows reboot or sign-in. Creating a Scheduled Task or Windows service changes machine persistence and should be done only after explicit approval.
