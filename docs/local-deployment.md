# Local Kiro CLI Deployment

## Current topology

```text
Kiro CLI -> http://127.0.0.1:8080/mcp
         -> FastMCP Streamable HTTP
         -> single STA COM worker
         -> SolidWorks 2024 SP05
```

The server binds to localhost only. It is not reachable from other LAN hosts or the public Internet.

## Configuration files

### Server

`.env` contains:

- `SW_MCP_HOST=127.0.0.1`
- `SW_MCP_PORT=8080`
- a local `C:\mcp-share` output directory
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

This stops the MCP endpoint. SolidWorks is a separate process and may remain open. Do not close SolidWorks automatically when user documents may be open.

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
