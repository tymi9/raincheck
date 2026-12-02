# Handoff

Updated by: Claude Code (Opus 5.5) at 2026-12-02, after Day 1 Block 2 column B

Branch: `day1` (merge to main only when the user says)

## Done
- Block 1: plan (`docs/plan.md`), `AGENTS.md`, `CLAUDE.md`, venv, `core/budget.py` + tests; SoilGrids cut
- Block 2A: `data/crops.yaml`, `data/defaults.yaml`, `core/crops.py`, `core/model.py` + tests
- Block 2B: `core/http.py` (timeout, 1 retry, gzip cache, 429 wait), `core/weather.py` (geocode per country, PL/ES border polygons, ERA5 monthly history, CMIP6 delta-method future, Hargreaves fallback, season summary), `core/prices.py` (Eurostat JSON-stat parser, crop prices, electricity). 162 offline tests + 7 live tests pass. `simulate()` runs on real Poznań data.
- `data/defaults.yaml`: ES crop prices and PL/ES electricity now sourced from Eurostat (fetched 2026-12-02)

## In progress
- Nothing half-done. Next is Block 2 column C (evals).

## Next 3 steps
1. **Decide eval case 3 with the user**: Eurostat now has Spanish crop prices, so case 3's premise ("no official prices for ES") no longer holds. Proposal: harness forces "no data" for ES in case 3 (fallback to web search still tested); the app uses Eurostat for both countries.
2. Block 2C: `evals/cases.yaml` (15 cases; cases other than 9 pass lat/lon), `evals/checks.py` + `tests/test_checks.py`, `evals/judge.py` (not run)
3. Block 2D: source the remaining `status: research` values (default Ym, capex per system PL/ES, fixed capex, water tariffs, drip tape cost); report skeleton

## Known bugs and gotchas
- **Open-Meteo free tier rate limit**: two multi-decade requests in quick succession give HTTP 429 "Minutely API request limit exceeded". Weather calls wait 61 s and retry once; coordinates snap to 0.1 deg; the disk cache (`data/cache/`, gitignored) must be warm before evals and the demo. Streamlit Cloud shares IPs, so the deploy needs a seeded cache (Block 4).
- **Capex escalation vs eval case 2**: even with placeholder capex, the 60 ha rotation (case 2) exceeds the EUR 100,000 escalation trigger (hose-reel 105k). Real hose-reel costs are likely higher. Decide in Block 2C whether case 2 expects results plus an expert-review card.
- On real Poznań data with placeholder capex, center pivot beats hose-reel for case 1 (25-year life). Case 1's "hose-reel" expectation depends on the capex research in 2D.
- Every Anthropic call must go through `core.budget.make_client()`; unit tests never hit the network or the API (`tests/conftest.py` points the usage log and the HTTP cache at tmp dirs). `pytest -m live` uses the real cache on purpose.
- `data/*.yaml` values with `status: research` are placeholders; a price still on `research` must become `default_unverified` at runtime (triggers escalation).

## Commands
- `.venv/bin/pytest`
- `.venv/bin/pytest -m live` (free data APIs only; warms `data/cache/`)
- `streamlit run app.py` (spends API budget: ask the user first)
- `python evals/run_evals.py` (spends API budget: ask the user first)

<!-- AUTO-SNAPSHOT: everything below is written by .claude/hooks/emergency_handoff.py -->
