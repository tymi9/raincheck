# Handoff

Updated by: Claude Code (Opus 5.5) at 2026-12-02, after the economics check (Day 1, between Block 2 and Block 3)

Branch: `day1` (merge to main only when the user says)

## Done
- Block 1: plan (`docs/plan.md`), `AGENTS.md`, `CLAUDE.md`, venv, `core/budget.py` + tests; SoilGrids cut
- Block 2A: `data/crops.yaml`, `data/defaults.yaml`, `core/crops.py`, `core/model.py` + tests
- Block 2B: `core/http.py`, `core/weather.py`, `core/prices.py` + fixture tests and 7 live tests
- Block 2C: `evals/cases.yaml` (15 cases, `frozen: false`), `evals/checks.py` (trace contract in its docstring), `evals/judge.py` (not run), `core/guardrails.py::ungrounded_numbers`, `agent/schemas.py`
- Block 2D: all defaults sourced with status + confidence (only ES municipal water left as `research`); `docs/report.md` skeleton; bounded % yield gain
- Economics check (user request): case 1 payback was 0.2 years; decomposed against WODR 2024 and Fricke (2013). Now: Olympic 2020–2024 price, `extra_cost_eur_t` per crop (costs of the extra harvest), hose-reel labour 0.02 EUR/m³ and 0.60 kWh/m³, hose-reel capex 1,340 EUR/ha (full scheme), fixed capex by water source (well 50,000; canal/municipal 30,000). Case 1 hose-reel payback 1.1 years (published about 1–1.7). Before/after table in `docs/agent-log.md`. 234 offline tests pass. No API spend so far.

## In progress
- Nothing half-done. Waiting on user decisions (below) before freezing the eval cases.

## Next 3 steps
1. **User decisions, then freeze cases** (`frozen: true` in `evals/cases.yaml`): (a) the EUR 100k capex escalation trigger (SPEC section 8): every Poznań case now passes it; (b) case 1 expects hose-reel but center pivot ranks first: add pivot corner loss (a circle covers 78.5% of a square field), change the case expectation, or leave it.
2. Block 3: `agent/` (tools with `RunContext`, calculator gated on `assumptions_id`, quarantined search, prompts, loop) producing the trace contract in `evals/checks.py`; `evals/run_evals.py`; fake-client loop tests.
3. Block 4: `app.py`, Playwright check, deploy prep, run-evals skill; eval v1 after the user's go-ahead.

## Known bugs and gotchas
- **Hypotheses vs calculator** (after the economics check): case 1 YES but center pivot beats hose-reel on annualised NPV (95.7k vs 85.7k EUR/year; case expects hose_reel). Case 4 Oviedo now NO (matches). Cases 5, 7 and 10 NO.
- **Fixed capex does not scale with field size**: 50,000 EUR (well + pump sized for 100 ha) for 0.3 ha and 2,000 ha alike. Verdicts unaffected; numbers at the extremes are rough.
- **Low-confidence capex**: no PL/ES pivot price (US survey 2017), no Spanish capex (PL values reused), drip/hose-reel lifetimes are assumptions; ES `extra_cost_eur_t` reuses the Polish WODR values. All marked `verify`/`low` in the YAML; the approval table should show confidence.
- **S0 = 50 mm assumes light soil**: yield gains are high for heavier soils. Candidate approval-table assumption in Block 3.
- **Open-Meteo free tier rate limit**: weather calls wait 61 s and retry once on 429; the cache (`data/cache/`, gitignored) is warm for all eval locations. Streamlit Cloud needs a seeded cache (Block 4).
- **Grounding check** (`ungrounded_numbers`) is a net, not proof; payback claims are checked only against payback/lifetime values.
- **YAML**: quote YES/NO everywhere (unquoted they parse as booleans); `load_cases()` rejects them.
- `evals/judge.py` never called live yet. Every Anthropic call must go through `core.budget.make_client()`; unit tests never hit the network or the API.

## Commands
- `.venv/bin/pytest`
- `.venv/bin/pytest -m live` (free data APIs only; warms `data/cache/`)
- `streamlit run app.py` (spends API budget: ask the user first)
- `python evals/run_evals.py` (spends API budget: ask the user first)

<!-- AUTO-SNAPSHOT: everything below is written by .claude/hooks/emergency_handoff.py -->
