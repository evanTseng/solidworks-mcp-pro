<#
.SYNOPSIS
  Install the solidworks-mcp Agent Skill for the AI tools on this machine.

.DESCRIPTION
  Copies skills/solidworks-mcp into each tool's personal skills directory.
  Re-run after pulling a new version to update the installed copies.

  Targets (personal scope):
    agents   ~/.agents/skills   Codex, Gemini CLI, GitHub Copilot, Kiro CLI 3.7.1+, Cursor
    claude   ~/.claude/skills   Claude Code
    kiro     ~/.kiro/skills     Kiro IDE and Kiro CLI
    cursor   ~/.cursor/skills   Cursor (only if your Cursor version ignores ~/.agents/skills)
    copilot  ~/.copilot/skills  GitHub Copilot (already covered by "agents")
    gemini   ~/.gemini/skills   Gemini CLI (already covered by "agents")

  The defaults (agents, claude, kiro) cover every tool above. For Codex, Claude Code,
  Gemini CLI, GitHub Copilot and Kiro the documented lookup rules load only one copy.
  Cursor's personal skill folders are not documented; if Cursor lists the skill twice,
  remove one copy.

  An existing folder is replaced only if its SKILL.md has the same name AND points at
  this repository (metadata.server). Local edits to an installed copy are overwritten;
  edit the copy in the repository instead.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File skills\install.ps1

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File skills\install.ps1 -Target claude
#>
[CmdletBinding()]
param(
    [ValidateSet('agents', 'claude', 'kiro', 'cursor', 'copilot', 'gemini')]
    [string[]]$Target = @('agents', 'claude', 'kiro')
)

$ErrorActionPreference = 'Stop'
$skillName = 'solidworks-mcp'
$serverUrl = 'https://github.com/evanTseng/solidworks-mcp-pro'
$source = Join-Path $PSScriptRoot $skillName
if (-not (Test-Path (Join-Path $source 'SKILL.md'))) {
    throw "Cannot find $source\SKILL.md"
}

$homeDir = [Environment]::GetFolderPath('UserProfile')
$roots = @{
    agents  = '.agents\skills'
    claude  = '.claude\skills'
    kiro    = '.kiro\skills'
    cursor  = '.cursor\skills'
    copilot = '.copilot\skills'
    gemini  = '.gemini\skills'
}

foreach ($t in $Target) {
    $root = Join-Path $homeDir $roots[$t]
    $dest = Join-Path $root $skillName

    if (Test-Path $dest) {
        # Only replace a folder that is this skill from this repository;
        # a same-named skill from another publisher is left alone.
        $existing = Join-Path $dest 'SKILL.md'
        $isOurs = (Test-Path $existing) -and
            (Select-String -Path $existing -Pattern "^name:\s*$skillName\s*$" -Quiet) -and
            (Select-String -Path $existing -Pattern "^\s+server:\s*$([regex]::Escape($serverUrl))\s*$" -Quiet)
        if (-not $isOurs) {
            Write-Warning "[$t] $dest exists but is not this repository's $skillName skill; skipped."
            continue
        }
        Remove-Item $dest -Recurse -Force
    }

    New-Item -ItemType Directory -Force $root | Out-Null
    Copy-Item $source $dest -Recurse
    Write-Host "[$t] installed -> $dest"
}

Write-Host ''
Write-Host 'Restart the AI tool (or reload skills) so it picks up the change.'
Write-Host 'The tool also needs the MCP server configured, e.g. http://127.0.0.1:8080/mcp.'
