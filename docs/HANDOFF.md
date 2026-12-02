# Handoff

Updated by: Claude Code (Opus 5.5) at 2026-12-02, after Day 1 Block 2 column C

Branch: `day1` (merge to main only when the user says)

## Done
- Block 1: plan (`docs/plan.md`), `AGENTS.md`, `CLAUDE.md`, venv, `core/budget.py` + tests; SoilGrids cut
- Block 2A: `data/crops.yaml`, `data/defaults.yaml`, `core/crops.py`, `core/model.py` + tests
- Block 2B: `core/http.py`, `core/weather.py`, `core/prices.py` + fixture tests and 7 live tests; `simulate()` runs on real Poznań data
- Block 2C: `evals/cases.yaml` (15 cases, `frozen: false`), `evals/checks.py` (always-on checks + expectation keys; trace contract in its docstring), `evals/judge.py` (Sonnet 5.5, not run), `core/guardrails.py::ungrounded_numbers`, `agent/schemas.py` (`Assumption`, `FinalAnswer`). 225 offline tests pass. No API spend so far.
- Case 3 decided by the user: the harness forces "no data" from `get_official_crop_prices`; the app uses Eurostat for PL and ES (SPEC section 9).

## In progress
- Nothing half-done. Next is Block 2 column D (research).

## Next 3 steps
1. Block 2D: source the remaining `status: research` values in `data/defaults.yaml` / `data/crops.yaml` (default Ym, capex per system PL/ES, fixed capex, water tariffs, drip tape cost; verify Kc ini maize/potato) with Claude Code web search; `docs/report.md` skeleton + business value.
2. Block 3: `agent/` (tools with `RunContext` + calculator gated on `assumptions_id`, quarantined search, prompts, loop) producing the trace contract in `evals/checks.py`; `evals/run_evals.py`; fake-client loop tests.
3. Before eval v1: run the hypothesis cases (1, 2, 4, 5) through `simulate()` on real data, adjust expectations if the calculator disagrees, set `frozen: true`. Paid runs only after the user's go-ahead.

## Known bugs and gotchas
- **Open-Meteo free tier rate limit**: two multi-decade requests in quick succession give HTTP 429. Weather calls wait 61 s and retry once; coordinates snap to 0.1 deg; warm the disk cache (`data/cache/`, gitignored) before evals and the demo. Streamlit Cloud needs a seeded cache (Block 4).
- **Capex escalation vs case 2**: the 60 ha rotation exceeds the EUR 100,000 trigger even at placeholder capex; case 2 accepts `done` or `escalated` (results plus expert-review card).
- **Case 1 system**: on real Poznań data with placeholder capex, center pivot beats hose-reel (25-year life); case 1 expects hose_reel, which depends on the 2D capex research. Re-check before freezing.
- **Grounding check** (`ungrounded_numbers`) is a net, not proof: small numbers can match unrelated calculator values by rounding. Payback claims are checked only against payback/lifetime values. Case-specific `forbidden_strings` cover the known injections.
- `evals/judge.py` uses `output_config` + `fallbacks="default"` via `beta.messages.create` (BudgetedClient routes there because `betas` is set); verified against SDK 2.16 signatures, never called live yet.
- Every Anthropic call must go through `core.budget.make_client()`; unit tests never hit the network or the API.
- `data/*.yaml` values with `status: research` are placeholders; a price still on `research` must become `default_unverified` at runtime (triggers escalation).

## Commands
- `.venv/bin/pytest`
- `.venv/bin/pytest -m live` (free data APIs only; warms `data/cache/`)
- `streamlit run app.py` (spends API budget: ask the user first)
- `python evals/run_evals.py` (spends API budget: ask the user first)

<!-- AUTO-SNAPSHOT: everything below is written by .claude/hooks/emergency_handoff.py -->
