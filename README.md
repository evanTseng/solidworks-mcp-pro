![solidworks-mcp-pro banner](assets/banner-solidworks-mcp-pro.svg)

# solidworks-mcp-pro

[![CI](https://github.com/evanTseng/solidworks-mcp-pro/actions/workflows/ci.yml/badge.svg)](https://github.com/evanTseng/solidworks-mcp-pro/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](pyproject.toml)

English | [繁體中文](README.zh-TW.md)

An MCP server that lets Claude — or any MCP client that speaks Streamable HTTP — drive **SolidWorks 2024 SP05** to create engineering drawings over your LAN, through the pywin32 COM API.

Open a part, generate first-angle standard views, add dimensions and balloons, insert a BOM table, then export to PDF — all from a Claude conversation.

## Features

**100 tools** across the completed Phase 1–7 scope:

| Category | Count | Coverage |
|----------|------:|----------|
| Core drawing workflow | 25 | Native document lifecycle, files, drawing views, dimensions, balloons, BOM, captures, PDF, assembly analysis |
| Read-only engineering queries | 6 | Properties, mass, bounding box, sheets/views, document health, measurement |
| Tier 2 drawing completion | 22 | Sheet setup, center marks/lines, GTOL, symbols, notes, tables, advanced views |
| Tier 3 modeling and assembly | 40 | Sketch creation/modification, features, reference geometry, components, mates, interference, explode visualization |
| Tier 4 output and integration | 5 | Multi-format export, safe printing, batch export, Pack and Go, external references |

The reference below lists the original core tools. Tier 2/3 status and validation are documented in
[`docs/roadmap-priority.md`](docs/roadmap-priority.md) and
[`docs/tier2-tier3-completion-review.md`](docs/tier2-tier3-completion-review.md).

## Architecture

```
Claude Code ◄── Streamable HTTP ──► src/server.py (FastMCP)
                                         │
                                    async tool handlers
                                         │
                                    sw.execute(func)  ← asyncio + Future
                                         │
                                    COM Worker Thread (STA, singleton)
                                         │
                                    pywin32 COM → SolidWorks 2024 SP05
```

SolidWorks COM must be driven from a single STA thread. All tool handlers are async and dispatch their COM callables onto a dedicated worker thread, bridged back with `concurrent.futures.Future`.

## Requirements

- Windows 10/11 host with **SolidWorks 2024 SP05** installed
- **Python 3.10+**
- An MCP client that supports Streamable HTTP (e.g. Claude Code, Codex CLI, Gemini CLI, Cursor — see [Compatible MCP clients](#compatible-mcp-clients)) on the same **trusted LAN**
- Optional: a drawing template (`.drwdot`) and an SMB shared folder for large screenshots / PDFs

> Only SolidWorks 2024 SP05 has been tested. Other versions may work since the COM API is largely stable, but no guarantees.

## Quick Start

### 1. Install (on the SolidWorks host)

```powershell
git clone https://github.com/evanTseng/solidworks-mcp-pro.git
cd solidworks-mcp-pro
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
```

<details>
<summary>Offline installation (host without internet access)</summary>

On a machine with internet access:

```powershell
pip download -d ./wheels -r requirements.txt
```

Copy the repo (including `wheels/`) to the SolidWorks host, then:

```powershell
.venv\Scripts\pip install --no-index --find-links wheels -r requirements.txt
```

</details>

### 2. Configure

```powershell
Copy-Item .env.example .env
# edit .env — see Configuration below
```

The server binds to `127.0.0.1` (this machine only) by default. If your MCP client runs on another machine in the LAN, set `SW_MCP_HOST` in `.env` to this SolidWorks host's LAN IP.

### 3. Run

```powershell
.venv\Scripts\python src\server.py
```

### 4. Connect from Claude Code (client machine)

```bash
claude mcp add --transport http solidworks http://<sw-host>:8080/mcp
```

Then just ask Claude: *"Open bracket.sldprt and create a first-angle 3-view drawing with dimensions, then export it as PDF."*

## Compatible MCP clients

Any MCP client that supports **Streamable HTTP** and runs on your machine (or inside the LAN) can connect. Verified examples:

| Client | Config |
|--------|--------|
| Claude Code | `claude mcp add --transport http solidworks http://<sw-host>:8080/mcp` |
| Codex CLI | `config.toml`: `[mcp_servers.solidworks]`<br>`url = "http://<sw-host>:8080/mcp"` |
| Gemini CLI | `gemini mcp add --transport http solidworks http://<sw-host>:8080/mcp` |
| Cursor | `mcp.json`: `{ "mcpServers": { "solidworks": { "url": "http://<sw-host>:8080/mcp" } } }` |
| VS Code Copilot | `.vscode/mcp.json`: `{ "servers": { "solidworks": { "type": "http", "url": "http://<sw-host>:8080/mcp" } } }` |
| Cline | `cline_mcp_settings.json`: `{ "mcpServers": { "solidworks": { "type": "streamableHttp", "url": "http://<sw-host>:8080/mcp" } } }` |
| Windsurf | `~/.codeium/windsurf/mcp_config.json`: `{ "mcpServers": { "solidworks": { "serverUrl": "http://<sw-host>:8080/mcp" } } }` |
| Continue / Zed / JetBrains AI Assistant / opencode / Goose | see their MCP docs (`url` / `uri` field) |

Agent frameworks work too: OpenAI Agents SDK (`MCPServerStreamableHttp`), LangChain (`langchain-mcp-adapters`).

> Cloud-brokered connectors cannot reach a LAN-only server: Claude Desktop / claude.ai custom connectors and the Anthropic Messages API MCP connector all connect from the vendor's cloud, which is exactly what the trusted-LAN security model blocks.

## Configuration

All settings are loaded from `.env` (see `.env.example`):

| Variable | Default | Description |
|----------|---------|-------------|
| `SW_MCP_HOST` | `127.0.0.1` | Address the server binds to; local-only by default, set to this host's LAN IP to accept LAN clients |
| `SW_MCP_PORT` | `8080` | Server port |
| `SW_MCP_TRANSPORT` | `streamable-http` | MCP transport: `streamable-http`, or `stdio` so a stdio-only client launches the server as a subprocess (host/port are then unused) |
| `SW_MCP_SMB_PATH` | `C:\mcp-share` | Server-side folder for screenshots / PDFs that exceed the base64 limit |
| `SW_MCP_SMB_CLIENT_PATH` | (empty) | The same folder as seen from the client (e.g. `U:\mcp-share`); used to rewrite returned paths |
| `SW_MCP_TEMPLATE` | (empty) | Drawing template (`.drwdot`) used by `create_drawing` |
| `SW_MCP_PAPER_SIZE` | `A3` | Default paper size |
| `SW_MCP_MAX_BASE64` | `1048576` | Max screenshot size (bytes) returned inline as base64; larger images are saved to the shared folder |
| `SW_MCP_SW_EXIT_POLICY` | `owned` | What happens to SolidWorks when the server stops or reconnects: `owned` closes only an instance the server launched, `always` closes any connected instance (unsaved changes are lost), `never` only releases COM |
| `SW_MCP_SW_EXIT_TIMEOUT` | `15` | Seconds to wait for SolidWorks to exit normally before it is force-terminated |
| `SW_MCP_STUCK_TIMEOUT` | `300` | After a COM timeout, seconds the previous call may keep the worker busy before the connection is treated as hung and rebuilt |
| `SW_MCP_SESSION_DIR` | `logs/` | Per-server session records used to clean up a SolidWorks left behind by a crashed server |

## Security

**This server has no authentication.** Anyone who can reach the port can drive your SolidWorks instance and read/write files through it.

- Deploy on a **trusted LAN only** — never expose the port to the internet
- The default bind address is `127.0.0.1`, so only this machine can connect. When you need LAN access, bind to a specific LAN interface instead of `0.0.0.0`
- Consider OS-level firewall rules restricting access to known client IPs

## Tool Reference

### File operations

| Tool | Description |
|------|-------------|
| `open_document` | Open a SolidWorks document (`.sldprt` / `.sldasm` / `.slddrw`) |
| `close_document` | Close the specified document |
| `list_open_documents` | List all documents currently open in SolidWorks |

### Drawing views

| Tool | Description |
|------|-------------|
| `create_drawing` | Create a new drawing document from a template |
| `insert_standard_views` | Insert independent standard views (no projection alignment, custom scale) |
| `insert_standard_views_aligned` | Create first-angle aligned front / top / right views with auto scale |
| `insert_section_view` | Create a section view on a parent view |
| `insert_detail_view` | Create a detail (magnified) view on a parent view |
| `insert_custom_view` | Insert a named-orientation or arbitrary XYZ-rotation view |

### Annotation

| Tool | Description |
|------|-------------|
| `insert_model_dimensions` | Import model dimensions into drawing views |
| `probe_drawing_edges` | Inspect visible edges (index / type / coordinates in mm) before dimensioning |
| `add_dimension` | Add a linear / diameter / radius / angle dimension between probed edges |
| `auto_add_reference_dimensions` | Auto-add reference dimensions (bounding box + circles) for non-parametric geometry |
| `insert_balloon` | Insert balloons on an assembly drawing view (optionally filtered by component) |
| `insert_bom_table` | Insert a top-level-only BOM table |

### Export

| Tool | Description |
|------|-------------|
| `capture_drawing` | Capture the current drawing as JPEG (inline base64 or shared-folder path) |
| `capture_view` | Capture multi-angle screenshots from the 3D model |
| `save_as_pdf` | Export the current drawing to PDF |
| `save_drawing` | Save the current drawing (`.slddrw`) |

### Assembly analysis

| Tool | Description |
|------|-------------|
| `read_assembly_mates` | Read all mate relationships of a component in an assembly |
| `get_feature_tree` | Read the feature tree of a document |

## Documentation

- [Complete 100-tool reference](docs/tool-reference.md)
- [Operations guide](docs/operations-guide.md)
- [Local Kiro deployment](docs/local-deployment.md)
- [Troubleshooting](docs/troubleshooting.md)
- [Tier 0–4 active specifications](docs/specs/)
- [Testing guide](docs/testing-guide.md)
- [100-tool test traceability matrix](docs/test-matrix.md)
- [Coverage report](docs/coverage-report.md)

## Development

```powershell
# run all tests (no SolidWorks needed — the COM layer is fully mocked)
.venv\Scripts\pytest tests/ -v
```

Behavior contracts live in `docs/specs/` — specs with `status: active` describe the expected behavior of shipped features. Design history is in `docs/plans/`.

See [CONTRIBUTING.md](CONTRIBUTING.md) for development setup and PR guidelines.

## License

[MIT](LICENSE). Based on [haunchen/solidworks-mcp](https://github.com/haunchen/solidworks-mcp),
distributed under the original MIT copyright notice listed in [LICENSE](LICENSE).

## Trademark notice

SOLIDWORKS is a registered trademark of Dassault Systèmes. This is an independent open-source project and is not affiliated with, endorsed by, or sponsored by Dassault Systèmes. You need your own valid SOLIDWORKS license to use it.
