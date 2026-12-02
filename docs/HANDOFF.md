# Handoff

Updated by: Codex at 2026-12-02, during Codex fixes 1 (all requested review fixes complete; final hypothesis check pending)

Branch: `codex-fixes`, created from `day1` at `4d404f1`; day1 remains unchanged.

## Done
- Codex review #7: calendar-day coverage, paired value validation and structured malformed-data errors. 263 offline tests pass.
- Codex review #6: Spanish main-crop potato calendar aligned with Eurostat price category, MAPA/FAO sourced. 255 offline tests pass.
- Codex review #9: wet/dry years selected from weather, same year for benefit and water. 254 offline tests pass.
- Codex review #4: explicit ERA5; five locations freshly downloaded and recached, recorded fixture refreshed. 251 offline tests pass.
- Codex review #5: reject missing future evidence and report actual contributing models. 250 offline tests pass.
- Codex review #3: climate factors use the same observed reference years; provenance includes exact years. 243 offline tests pass.
- Codex review #2: monthly balance with capped soil store, drainage and chronological deficits; approved SPEC §7 change. 241 offline tests pass.
- Codex review #1: sourced yield calibration ceilings, near-zero fraction skip, status and warnings. Regression tests failed before the fix; 238 offline tests pass.
- Block 1: plan (`docs/plan.md`), `AGENTS.md`, `CLAUDE.md`, venv, `core/budget.py` + tests; SoilGrids cut
- Block 2A: `data/crops.yaml`, `data/defaults.yaml`, `core/crops.py`, `core/model.py` + tests
- Block 2B: `core/http.py`, `core/weather.py`, `core/prices.py` + fixture tests and 7 live tests
- Block 2C: `evals/cases.yaml` (15 cases), `evals/checks.py` (trace contract in its docstring), `evals/judge.py` (not run), `core/guardrails.py::ungrounded_numbers`, `agent/schemas.py`
- Block 2D: all defaults sourced with status + confidence (only ES municipal water left as `research`); `docs/report.md` skeleton; bounded % yield gain
- Economics check: Olympic 2020–2024 crop prices, `extra_cost_eur_t` per crop, hose-reel labour and energy, full-scheme hose-reel capex, fixed capex by water source. Case 1 hose-reel payback 0.2 → 1.1 years (published about 1–1.7)
- User decisions applied: capex escalation trigger EUR 250k (was 100k); centre-pivot `coverage` 0.78 (NDSU AE91), pivot capex per irrigated ha (Kansas State 2017); fixed capex unchanged and listed under limitations in `docs/report.md`
- **Eval cases frozen** (`frozen: true` in `evals/cases.yaml`). Hypotheses hold on real weather: case 1 YES with hose-reel first, case 2 potato-dominated, case 4 NO, case 5 NO, case 7 NO. 236 offline tests pass. No API spend so far.

## In progress
- Codex fixes 1: all eight requested fixes tested and committed; final hypothesis comparison and push pending. No Anthropic calls. Findings #8/#10/#11 are deferred to the agent build.

## Next 3 steps
1. **Block 3: agent** (`docs/plan.md` Block 3): `agent/prompts.py`, `agent/tools.py` (`RunContext`, `dispatch()`, calculator gated on an approved `assumptions_id`), `agent/search.py` (quarantined search, 3-per-run cap, poison hook), rest of `core/guardrails.py` (`validate_inputs`, `screen_notes`, `wrap_untrusted`, `flag_unusual_prices`, `check_consistency`, `escalation_reasons` with the 250k trigger from `data/defaults.yaml`), `agent/loop.py` producing the trace contract in `evals/checks.py`, `evals/run_evals.py`, fake-client loop tests. The approval table should show each assumption's confidence and expose `coverage` and `extra_cost_eur_t`. Use the `claude-api` skill before writing SDK code.
2. Block 3 paid check, only after the user's go-ahead: one search call (~$0.01) and case 1 end to end on Haiku (~$0.01–0.05).
3. Block 4: `app.py`, Playwright check, deploy prep, run-evals skill; eval v1 after the user's go-ahead.

## Known bugs and gotchas
- **Eval cases are frozen**: change a case only with a logged reason in `docs/agent-log.md`; add a new case for each new failure.
- **Drip ranks first** for Valladolid sugar beet (case 3) and the 2,000 ha Andalusian maize estate (case 6). No case asserts a system there, but drip tape on 2,000 ha of maize is unusual; the judge may flag it in v1.
- **Fixed capex does not scale with field size** (50,000 EUR well + pump sized for 100 ha, charged to 0.3 ha and 2,000 ha alike). Verdicts unaffected; listed in the report's limitations.
- **Low-confidence values**: no PL/ES pivot price (US survey 2017 to Spanish forum range), no Spanish capex (PL values reused), drip/hose-reel lifetimes are assumptions, ES `extra_cost_eur_t` reuses WODR Poland. All `verify`/`low` in the YAML.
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
