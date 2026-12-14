#!/usr/bin/env sh
# Install the solidworks-mcp Agent Skill on macOS / Linux client machines.
# Usage: sh skills/install.sh [agents] [claude] [kiro] [cursor] [copilot] [gemini]
# Default targets: agents claude kiro (see install.ps1 for which tools read which folder).
set -eu

skill=solidworks-mcp
server_url='https://github.com/evanTseng/solidworks-mcp-pro'
src="$(cd "$(dirname "$0")" && pwd)/$skill"
[ -f "$src/SKILL.md" ] || { echo "Cannot find $src/SKILL.md" >&2; exit 1; }

[ "$#" -gt 0 ] || set -- agents claude kiro

for t in "$@"; do
  case "$t" in
    agents|claude|kiro|cursor|copilot|gemini) root="$HOME/.$t/skills" ;;
    *) echo "Unknown target: $t" >&2; exit 1 ;;
  esac
  dest="$root/$skill"
  if [ -e "$dest" ]; then
    # Only replace a folder that is this skill from this repository;
    # a same-named skill from another publisher is left alone.
    if ! grep -qE "^name:[[:space:]]*$skill[[:space:]]*$" "$dest/SKILL.md" 2>/dev/null ||
       ! grep -qF "server: $server_url" "$dest/SKILL.md" 2>/dev/null; then
      echo "[$t] $dest exists but is not this repository's $skill skill; skipped." >&2
      continue
    fi
    rm -rf "$dest"
  fi
  mkdir -p "$root"
  cp -R "$src" "$dest"
  echo "[$t] installed -> $dest"
done

echo
echo "Restart the AI tool (or reload skills) so it picks up the change."
echo "The tool also needs the MCP server configured, e.g. http://<sw-host>:8080/mcp."
