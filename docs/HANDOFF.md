# Handoff

Updated by: Claude Code (Opus 5.5) at 2026-12-02, after Day 1 Block 1

Branch: `day1` (merge to main only when the user says)

## Done
- Plan approved and saved as `docs/plan.md` (checklist, incl. 14 approved changes to Flexible items)
- `AGENTS.md` (shared rules + review guidelines), `CLAUDE.md` (`@AGENTS.md` + Claude Code notes), `docs/agent-log.md`
- `.venv` (Python 3.14), `requirements.txt`, `pyproject.toml` (pytest, `live` marker excluded by default), `tests/conftest.py` (tmp usage log, fake key)
- `core/budget.py` + `tests/test_budget.py` (29 tests): pricing incl. cache and Haiku long-prompt rates, `usage_log.csv` with SPEC columns, cap = min(BUDGET_CAP_USD, 9.00) with per-call reserve, `BudgetedClient`, `make_client()` with explicit key
- SoilGrids probed: no response in 15 s, cut (S0 = 50 mm)

## In progress
- Day 1 Block 2, column A: `data/crops.yaml`, `data/defaults.yaml`, `core/crops.py`, `core/model.py`

## Next 3 steps
1. Block 2A: `crops.yaml` + `defaults.yaml` (with sources), `core/crops.py`, `core/model.py` (pure functions, `simulate()`, `verdict_rule()`)
2. Block 2A: `tests/test_model.py` (Codex can take this)
3. Block 2B: `core/http.py`, `core/weather.py`, `core/prices.py` with fixtures and `live` smoke tests (Codex can take this)

## Known bugs and gotchas
- Every Anthropic call must go through `core.budget.make_client()`; never construct `anthropic.Anthropic` directly.
- Unit tests must not hit the network or the API; `tests/conftest.py` points the usage log at a tmp file.
- Installed SDK is `anthropic` 2.16; `Usage` has `cache_creation.ephemeral_1h_input_tokens` and `server_tool_use.web_search_requests`.
- SoilGrids is cut; do not add it back before Day 1 is done.

## Commands
- `.venv/bin/pytest`
- `.venv/bin/pytest -m live` (free data APIs only)
- `streamlit run app.py` (spends API budget: ask the user first)
- `python evals/run_evals.py` (spends API budget: ask the user first)

<!-- AUTO-SNAPSHOT: everything below is written by .claude/hooks/emergency_handoff.py -->
