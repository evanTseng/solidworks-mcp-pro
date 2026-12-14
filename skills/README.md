# Agent Skill: solidworks-mcp

`solidworks-mcp/` is an [Agent Skills](https://agentskills.io) package that teaches an AI
assistant how to use this MCP server reliably: check before writing, read results back,
watch out for the active-document trap and the three unit systems, and stop instead of
retrying after a timeout. The SKILL.md format is an open standard, so the same folder
works in Claude Code, Codex, Gemini CLI, GitHub Copilot, Cursor, Kiro and other
compatible tools.

The skill only contains instructions. The AI tool still needs the MCP server itself
configured (see [Compatible MCP clients](../README.md#compatible-mcp-clients)).

## Install

On the machine where you run the AI tool:

```powershell
# Windows
powershell -ExecutionPolicy Bypass -File skills\install.ps1
```

```sh
# macOS / Linux
sh skills/install.sh
```

Both scripts copy `solidworks-mcp/` into these personal skill folders by default:

| Folder | Read by |
|---|---|
| `~/.agents/skills/` | Codex, Gemini CLI, GitHub Copilot, Kiro CLI 3.7.1+, Cursor |
| `~/.claude/skills/` | Claude Code |
| `~/.kiro/skills/` | Kiro IDE and Kiro CLI |

For Codex, Claude Code, Gemini CLI, GitHub Copilot and Kiro, the documented lookup rules
load only one of these copies (Kiro CLI prefers `~/.kiro/skills` over `~/.agents/skills`;
Gemini CLI prefers `~/.agents/skills` over `~/.gemini/skills`). Cursor's personal skill
folders are not documented, so this has not been verified for Cursor. If Cursor lists
`solidworks-mcp` twice, delete one of the copies.

Pass target names to install only some of them, for example `-Target claude` or
`sh skills/install.sh claude`. Extra targets `cursor`, `copilot` and `gemini` write to
`~/.cursor/skills`, `~/.copilot/skills` and `~/.gemini/skills` for tool versions that do
not read `~/.agents/skills`.

Re-run the script after `git pull` to update. Restart the AI tool afterwards.

The script replaces an existing folder only when its `SKILL.md` has the name
`solidworks-mcp` **and** `metadata.server` points at this repository; a same-named skill
from someone else is skipped with a warning. Re-running overwrites any local edits to the
installed copies, so make changes in `skills/solidworks-mcp/` in the repository instead.

To install by hand, copy the whole `solidworks-mcp/` folder (not only `SKILL.md`) into
one of the folders above. Kiro IDE can also import it with **Import a skill → from a
repository URL** pointing at this `skills/solidworks-mcp` folder.

## Use

Ask for a SolidWorks task in plain language, for example:

> Open C:\jobs\bracket.sldprt, make an A3 first-angle drawing with dimensions and export it as PDF.

Most tools also let you call the skill by name (`/solidworks-mcp` in Claude Code and Kiro,
`$solidworks-mcp` in Codex).

## Contents

| File | Loaded |
|---|---|
| `SKILL.md` | When the skill activates: pre-flight checks, rules, measured tool behavior, ordering |
| `references/tool-catalog.md` | On demand: every tool by category with units and gotchas |
| `references/workflows.md` | On demand: drawing, assembly drawing, modeling, assembly and export recipes |
| `references/troubleshooting.md` | On demand: error messages, known limits and workarounds |

The measured behavior notes in `SKILL.md` come from runs against SolidWorks 2024 SP5.
Update them when a tool's behavior changes.

## Trademark notice

SOLIDWORKS is a registered trademark of Dassault Systèmes. This skill and the MCP server
are independent open-source projects, not affiliated with, endorsed by, or sponsored by
Dassault Systèmes. You need your own valid SOLIDWORKS license to use them.
