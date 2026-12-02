# Agent log

Which agent did what, what broke and how it was fixed. Feeds report section 4 (use of coding agents) and the "iteration and fix" criterion. One entry per block; real bugs get symptom / how found / fix.

## Day 1, Block 1: Setup (Claude Code, Opus 5.5)

**Asked**: read SPEC.md, plan Day 1 and Day 2 in plan mode (files, functions, tests), respect the Fixed list, propose improvements to Flexible items; after approval save the plan, write AGENTS.md and CLAUDE.md, build `core/budget.py`, then start Block 2.

**Plan mode**: Claude Code read SPEC.md, the handoff kit and the Claude API reference (pricing, Haiku 5.5 and Sonnet 5.5 behaviour, web search tool versions), asked two questions (who covers the four columns: Claude Code builds all; commits: one branch per day), then proposed 14 changes to Flexible items. All approved. The full list is in `docs/plan.md`; SPEC.md is updated as each one is built.

Design findings during planning that changed the spec:
- Server-side web search returns results inside the same API call, so the app could not wrap them in `<untrusted>` tags, cap them in code or swap one for eval case 12. Fix: a quarantined search sub-call whose structured output reaches the main agent wrapped in `<untrusted>`.
- The calculator would have received numbers from the model. Fix: it takes only an approved `assumptions_id` and reads inputs from server-side run state.
- Streamlit Cloud's `usage_log.csv` is ephemeral and can't see local spend, so a public demo link could spend the shared $10 unseen. Fix: passcode gate and a separate small cap for the deployed app.
- "Unverified default" escalation would have escalated every Spanish case. Fix: price status labels, escalate only on `default_unverified`.

## Day 1, Block 2 column A: core maths (Claude Code, Opus 5.5)

**Asked**: build `core/budget.py` first, then start Block 2 (column A: crop data, calculator, unit tests).

**Done**: `data/crops.yaml`, `data/defaults.yaml`, `core/crops.py`, `core/model.py`, `tests/test_model.py`, `tests/test_crops.py` (84 tests in total, all passing).

**Sources checked, not recalled**: Claude Code fetched FAO-56 Tables 11 and 12 from fao.org before writing `crops.yaml`. The page shows Kc ini for maize and potato as images, so those two use the FAO-56 group values and are marked `verify`. Sugar beet Ky was checked against FAO-33 (1.0); FAO's crop page gives 1.1 for root yield, noted as an eval lever.

**What broke / fixes**:
- SoilGrids did not answer within 15 s during the Block 1 probe. Cut per SPEC; S0 stays 50 mm.
- `test_simulate_shape` first compared a value with itself (`pytest.approx(x) == x`), so it could never fail. Caught on review of the test file before commit and replaced with real checks on the series keys and lengths.
- Design: a FAO-56 season rarely starts on the 1st of a month, so "Kc per month" needed a rule for partial months. Fix: monthly Kc = sum of daily Kc in season / days in month, and Peff scaled by the share of the month in season; a test checks the seasonal Kc total is preserved.

**Agent**: all of the above by Claude Code. Nothing handed to Codex yet; `tests/test_model.py` and Block 2B are marked `(cx)` in the plan.

## Day 1, Block 2 column B: data clients (Claude Code, Opus 5.5)

**Asked**: "Yes, continue 2B": Open-Meteo and Eurostat clients with cache and failure handling.

**Done**: `core/http.py`, `core/weather.py`, `core/prices.py`; `tests/test_http.py`, `tests/test_weather.py`, `tests/test_prices.py` on recorded fixtures (`tests/fixtures/`); `tests/test_live_data.py` (`pytest -m live`, free APIs only). 162 offline + 7 live tests pass.

**MCP use**: the Open-Meteo MCP server (`climate_projection`, `weather_archive`) confirmed before coding that the climate API returns `et0_fao_evapotranspiration_sum` for EC_Earth3P_HR, MRI_AGCM3_2_S and MPI_ESM1_2_XR, and showed the model-suffixed key format (`precipitation_sum_EC_Earth3P_HR`). That made Hargreaves a gap filler, not the main path.

**What broke / fixes** (troubleshooting examples for the report):
- *Spec premise out of date.* Probing Eurostat `apri_ap_crpouta` showed Spain now has 2021–2024 prices for all three crops; the spec (and eval case 3) assumed none. Found by fetching PL and ES together before writing the parser. Fix: client is country-neutral, ES defaults now sourced from Eurostat, case 3 decision raised with the user.
- *Timeout too tight.* Timing the real requests with curl: 30 years of daily ERA5 took 8.5 s against the spec's 10 s timeout. Fix: 30 s for the two heavy endpoints, 10 s elsewhere.
- *Rate limit.* The live test suite failed with `KeyError: 'monthly'`; printing the structured error showed HTTP 429 "Minutely API request limit exceeded" from Open-Meteo after two multi-decade requests. Fixes: 61 s wait and one retry on 429 for weather calls, coordinates snapped to 0.1° (same ERA5 cell, more cache hits), climate request trimmed to precipitation + ET0, live tests share the real disk cache. All 7 live tests pass after the fix.
- *Country check.* A Spain bounding box would accept all of Portugal and SW France. Fix: coarse border polygons, tested on 28 known places incl. Lisbon, Porto, Perpignan, Kaliningrad, Lviv and eval case 8's Atlantic point.
- *Ambiguous names.* A global geocoding search returned only one Spanish "Valencia" in its top 10; per-country search returned two exact matches (city and a Galician village), and "Poznań" also has two. Fix: search per country, flag `ambiguous` on ≥2 exact matches >10 km apart; eval cases other than 9 will pass coordinates.
- *Test bug.* `test_snap(-0.05)` expected -0.1, but Python rounds halves to even; the code was right, the test value was changed to -0.06.

**Agent**: Claude Code. Codex not used yet.
