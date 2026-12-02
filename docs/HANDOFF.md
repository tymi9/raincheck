# Handoff

Updated by: Claude Code (Opus 5.5) at 2026-12-02, after Day 1 Block 2 column A

Branch: `day1` (merge to main only when the user says)

## Done
- Block 1: approved plan in `docs/plan.md`; `AGENTS.md`, `CLAUDE.md`, `docs/agent-log.md`; `.venv` (Python 3.14), `requirements.txt`, `pyproject.toml`; `core/budget.py` + 29 tests; SoilGrids probed and cut (S0 = 50 mm)
- Block 2A: `data/crops.yaml` (FAO-56 stages and Kc, FAO-33 Ky, planting dates, sources), `data/defaults.yaml` (SPEC values + `research` placeholders), `core/crops.py` (monthly Kc from the FAO-56 curve, loaders, `crop_params`, `system_params`, `default_economics`), `core/model.py` (`simulate()` 3 systems x 3 scenarios, rotation, per-crop shares, `verdict_rule`), tests: 84 passing
- SPEC.md sections 6, 7 and 8 updated for the changes built so far

## In progress
- Nothing half-done. Next is Block 2 column B (data clients).

## Next 3 steps
1. Block 2B `(cx)`: `core/http.py` (10 s timeout, 1 retry, gzip disk cache in `data/cache/`, `{"ok": False, "error"}`, fault injection), `core/weather.py` (geocode, PL/ES bounding boxes, ERA5 monthly history, CMIP6 delta-method projection, Hargreaves fallback), `core/prices.py` (Eurostat JSON-stat: `apri_ap_crpouta`, `nrg_pc_205`), fixture tests + `pytest -m live` smoke tests. Use the Open-Meteo MCP to check climate API variables first.
2. Block 2C: `evals/cases.yaml` (15 cases), `evals/checks.py` + tests, `evals/judge.py` (not run)
3. Block 2D: research and source every `status: research` value in `data/*.yaml` (ES crop prices from MAPA, Ym defaults, capex per system PL/ES, fixed capex, water tariffs, electricity defaults); report skeleton

## Known bugs and gotchas
- Every Anthropic call must go through `core.budget.make_client()`; never construct `anthropic.Anthropic` directly.
- Unit tests must not hit the network or the API; `tests/conftest.py` points the usage log at a tmp file.
- `data/*.yaml` values with `status: research` are placeholders. At runtime a price still on `research` must be labelled `default_unverified` (it triggers escalation), so finish column D before eval v1.
- `core/model.py` weather format: `{year: {month: (precip_mm, et0_mm)}}`; seasons must not cross the year end.
- Installed SDK is `anthropic` 2.16.

## Commands
- `.venv/bin/pytest`
- `.venv/bin/pytest -m live` (free data APIs only)
- `streamlit run app.py` (spends API budget: ask the user first)
- `python evals/run_evals.py` (spends API budget: ask the user first)

<!-- AUTO-SNAPSHOT: everything below is written by .claude/hooks/emergency_handoff.py -->
