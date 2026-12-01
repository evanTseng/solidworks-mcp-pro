# AGENTS.md

This repository is a SolidWorks MCP server (Python 3.10+, FastMCP over Streamable HTTP,
pywin32 COM). Read these before changing anything:

1. `HANDOFF.md` — current state, known issues, next steps, handoff protocol.
2. `CLAUDE.md` — architecture, commands, and the authoritative COM/late-binding pitfall list.

Non-negotiables:

- Every SolidWorks COM call must run inside `sw.execute(...)` on the single STA worker
  thread. Never touch COM objects from the main thread.
- Many insert-style COM APIs return `None` on success. Judge success by
  `feature_count()` deltas or `Get*Count`, never by the return value alone.
- Never call `IConfiguration::DeleteExplodeStep`; it hangs SolidWorks for minutes.
- During real-machine verification, open / operate / inspect only. Never save the
  user's files.
- After any change run `python -m pytest tests/ -q`. Tests mock COM, so SolidWorks is
  not required (Tier 3 tests skip without pywin32).
- Keep changes small and scoped. Do not rewrite the architecture or the tool
  registration pattern.
- Do not edit `_t/` (throwaway probe scripts) and never commit `.env`.
- When you finish a work slice, update the status / known-issues / next-steps sections
  of `HANDOFF.md`.