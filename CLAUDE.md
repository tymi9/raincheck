@AGENTS.md

# Claude Code specifics

- **Plan**: big changes start in plan mode, read `SPEC.md`, and the approved plan lives in `docs/plan.md` as a checklist. Tick items as they land.
- **Prompting**: one block per prompt, with its "done when" line from `docs/plan.md`.
- **Troubleshooting**: log every real bug in `docs/agent-log.md`: symptom, how it was found, fix. These become the report's troubleshooting examples.
- **Skills**: `.claude/skills/run-evals/SKILL.md` runs `python evals/run_evals.py`, summarises failures by category and appends a row to `evals/ITERATIONS.md`. All logic stays in the script so Codex can run the same evals without the skill. Use the `claude-api` skill before writing or changing Anthropic SDK code.
- **MCP** (`.mcp.json`): `open-meteo` to explore weather and climate data while building `core/weather.py` and `core/model.py`; `playwright` to click through the local and deployed UI and take screenshots for the deck. Log notable MCP use in `docs/agent-log.md`.
- **Usage guard**: the status line shows Claude Code usage and app API spend (from `usage_log.csv`); the hooks inject a USAGE GUARD message at 85% and 95%. Follow rule 9 in AGENTS.md when it appears.
- **Never read `.env`**, not even to check it. Use `.env.example` to see the variable names.
- **Python**: use `.venv/bin/python` and `.venv/bin/pytest`.
