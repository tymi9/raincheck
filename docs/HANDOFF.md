# Handoff

Updated by: Codex at 2026-12-02, Codex fixes 1 complete; ready for Claude Code review

Branch: `codex-fixes`, created from `day1` at `4d404f1`; day1 remains unchanged.

## Done
- **Codex fixes 1**: findings #1, #2, #3, #5, #4, #9, #6, #7 fixed in the requested order; failing regressions first, full offline suite and commit per fix. Final suite: **263 passed, 7 live deselected**. No Anthropic calls.
- Sourced calibration ceilings and near-zero skip/warnings; approved monthly soil-water balance in SPEC §7; matched climate reference; fail-closed climate coverage; explicit ERA5 with five refreshed caches; weather-defined wet/dry years; Spanish main-crop potato calendar/price consistency; calendar-day weather validation.
- Full results and case-by-case verdict comparison: `docs/codex-fixes-1.md`; numeric snapshot: `docs/codex-fixes-1-hypotheses.json`; offline cache-only reproduction: `python -m evals.hypothesis_check --output /tmp/raincheck-hypotheses.json`.
- Block 1: plan (`docs/plan.md`), `AGENTS.md`, `CLAUDE.md`, venv, `core/budget.py` + tests; SoilGrids cut
- Block 2A: `data/crops.yaml`, `data/defaults.yaml`, `core/crops.py`, `core/model.py` + tests
- Block 2B: `core/http.py`, `core/weather.py`, `core/prices.py` + fixture tests and 7 live tests
- Block 2C: `evals/cases.yaml` (15 cases), `evals/checks.py` (trace contract in its docstring), `evals/judge.py` (not run), `core/guardrails.py::ungrounded_numbers`, `agent/schemas.py`
- Block 2D: all defaults sourced with status + confidence (only ES municipal water left as `research`); `docs/report.md` skeleton; bounded % yield gain
- Economics check: Olympic 2020–2024 crop prices, `extra_cost_eur_t` per crop, hose-reel labour and energy, full-scheme hose-reel capex, fixed capex by water source. Case 1 hose-reel payback 0.2 → 1.1 years (published about 1–1.7)
- User decisions applied: capex escalation trigger EUR 250k (was 100k); centre-pivot `coverage` 0.78 (NDSU AE91), pivot capex per irrigated ha (Kansas State 2017); fixed capex unchanged and listed under limitations in `docs/report.md`
- **Eval cases remain frozen and unchanged**. After Codex fixes, case 1 remains YES/hose-reel, case 2 remains potato-dominated, case 5 remains NO. Case 4 Oviedo changes NO → YES and now fails its frozen NO/MARGINAL hypothesis; see Known bugs. Case 7 remains NO and still requires escalation.

## In progress
- Awaiting Claude Code review of `codex-fixes`. Findings #8/#10/#11 are deliberately deferred to Block 3; their implementation files match day1.

## Next 3 steps
1. **Claude Code reviews `codex-fixes`**, especially `docs/codex-fixes-1.md`, monthly storage assumptions, the Oviedo hypothesis failure, and calculator output additions (`yield_calibration`, `warnings`, `weather_years`, representative year IDs, `soil_capacity_mm`).
2. **Claude Code merges `codex-fixes` into `day1`** after review. Do not silently rewrite the frozen Oviedo expectation; record the review decision.
3. **Then start Block 3** (`docs/plan.md`): approval-gated tools, prompts/search, guardrails, loop, harness and fake-client tests. Include deferred review #8 number grounding, #10 cost-assumption approval checks, and #11 judge untrusted-text wrapping. Surface calibration warnings and soil assumptions in approval/results. Any paid check still needs the user's go-ahead.

## Known bugs and gotchas
- **Oviedo frozen hypothesis fails**: calculator centre-pivot verdict NO → YES. Replaying commits isolates the flip to monthly storage (later rain no longer erases earlier deficit). Final historical/future NPV 32,676 / 60,969 EUR, but low-price NPV −2,570 EUR. Not an agent evaluation result; needs review before freezing v1.
- **Deferred review findings**: #8 loses numeric sign and can ground payback against lifetime; #10 does not check all approved cost assumptions; #11 judge farmer text lacks untrusted wrapping. Intentionally unchanged.
- **Raw calculator diagnostics are not agent acceptance**: cases 6/7 must escalate, case 10 must ask to confirm the implausible yield before calculating, and search/injection/failure behaviour awaits Block 3.
- **Eval cases are frozen**: change a case only with a logged reason in `docs/agent-log.md`; add a new case for each new failure.
- **Drip ranks first** for Valladolid sugar beet (case 3) and the 2,000 ha Andalusian maize estate (case 6). No case asserts a system there, but drip tape on 2,000 ha of maize is unusual; the judge may flag it in v1.
- **Fixed capex does not scale with field size** (50,000 EUR well + pump sized for 100 ha, charged to 0.3 ha and 2,000 ha alike). Verdicts unaffected; listed in the report's limitations.
- **Low-confidence values**: no PL/ES pivot price (US survey 2017 to Spanish forum range), no Spanish capex (PL values reused), drip/hose-reel lifetimes are assumptions, ES `extra_cost_eur_t` reuses WODR Poland. All `verify`/`low` in the YAML.
- **Soil assumptions**: S0 = 50 mm, capped storage = 90 mm (FAO loamy sand at an assumed 1 m root depth). These are screening defaults; monthly aggregation misses within-month drought and actual root zones/soils differ.
- **Open-Meteo free tier rate limit**: weather calls wait 61 s and retry once on 429; the cache (`data/cache/`, gitignored) is warm for all eval locations. Streamlit Cloud needs a seeded cache (Block 4).
- **Grounding check** (`ungrounded_numbers`) is a net, not proof; payback claims are checked only against payback/lifetime values.
- **YAML**: quote YES/NO everywhere (unquoted they parse as booleans); `load_cases()` rejects them.
- `evals/judge.py` never called live yet. Every Anthropic call must go through `core.budget.make_client()`; unit tests never hit the network or the API.

## Commands
- `.venv/bin/python -m pytest`
- `.venv/bin/python -m pytest -m live` (free data APIs only; warms `data/cache/`)
- `streamlit run app.py` (spends API budget: ask the user first)
- `python evals/run_evals.py` (spends API budget: ask the user first)

<!-- AUTO-SNAPSHOT: everything below is written by .claude/hooks/emergency_handoff.py -->
