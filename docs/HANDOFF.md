# Handoff

Updated by: Claude Code (Opus 5.5) at 2026-12-02, after Day 1 Block 2 column D

Branch: `day1` (merge to main only when the user says)

## Done
- Block 1: plan (`docs/plan.md`), `AGENTS.md`, `CLAUDE.md`, venv, `core/budget.py` + tests; SoilGrids cut
- Block 2A: `data/crops.yaml`, `data/defaults.yaml`, `core/crops.py`, `core/model.py` + tests
- Block 2B: `core/http.py`, `core/weather.py`, `core/prices.py` + fixture tests and 7 live tests
- Block 2C: `evals/cases.yaml` (15 cases, `frozen: false`), `evals/checks.py` (trace contract in its docstring), `evals/judge.py` (not run), `core/guardrails.py::ungrounded_numbers`, `agent/schemas.py`
- Block 2D: all defaults sourced with status + confidence (only ES municipal water left as `research`); `docs/report.md` skeleton with business value; calculator reports rainfed/irrigated yields and a bounded % gain; YAML verdict quoting bug fixed. 228 offline tests pass. Weather cache warm for every map-pin eval case. No API spend so far.

## In progress
- Nothing half-done. Day 1 Block 2 is complete. Waiting on a user decision (below) before freezing the eval cases.

## Next 3 steps
1. **User decision on economics realism** (SPEC section 7, Flexible): Poznań potato payback is 0.2 years because benefit has no per-tonne cost for the extra harvest and uses the 2024 price peak. Proposal: (a) multi-year average Eurostat price (e.g. 2020–2024) as the default, (b) a sourced variable cost per extra tonne per crop. Then re-run the hypothesis check (scratch script logic: every map-pin case through `simulate()` on cached weather) and update cases 1 and 4 before `frozen: true`.
2. Block 3: `agent/` (tools with `RunContext`, calculator gated on `assumptions_id`, quarantined search, prompts, loop) producing the trace contract in `evals/checks.py`; `evals/run_evals.py`; fake-client loop tests.
3. Block 4: `app.py`, Playwright check, deploy prep, run-evals skill; eval v1 after the user's go-ahead.

## Known bugs and gotchas
- **Hypotheses vs calculator** (current defaults): case 1 YES but center pivot beats hose-reel by 2% on annualised NPV (case expects hose_reel); case 4 Oviedo YES for hose-reel (case expects NO/MARGINAL); case 5 NO as expected. Do not freeze before deciding.
- **Low-confidence capex**: no PL/ES pivot price, no Spanish capex (PL values reused), drip/hose-reel lifetimes are assumptions. All marked `verify`/`low` in the YAML; the approval table should show confidence.
- **Open-Meteo free tier rate limit**: weather calls wait 61 s and retry once on 429; the cache (`data/cache/`, gitignored) is now warm for all eval locations. Streamlit Cloud needs a seeded cache (Block 4).
- **Grounding check** (`ungrounded_numbers`) is a net, not proof; payback claims are checked only against payback/lifetime values.
- **YAML**: quote YES/NO everywhere (unquoted they parse as booleans); `load_cases()` rejects them.
- `evals/judge.py` never called live yet. Every Anthropic call must go through `core.budget.make_client()`; unit tests never hit the network or the API.

## Commands
- `.venv/bin/pytest`
- `.venv/bin/pytest -m live` (free data APIs only; warms `data/cache/`)
- `streamlit run app.py` (spends API budget: ask the user first)
- `python evals/run_evals.py` (spends API budget: ask the user first)

<!-- AUTO-SNAPSHOT: everything below is written by .claude/hooks/emergency_handoff.py -->
