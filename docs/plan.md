# RainCheck build plan (2 days, $10 API budget)

Approved by the user on 2026-12-02 (Claude Code, plan mode). Tick items as they land; the emergency handoff hook reads the open `- [ ]` lines.

## Context
The repo holds only SPEC.md, the handoff kit, `.env`/`.env.example`, `.mcp.json` and `.gitignore`; no code yet. Goal: a working, tested, deployed MVP on Day 1 (cases 1 and 2 end to end, unit tests green, eval v1 results), and evaluation depth plus deliverables on Day 2. You chose: **I build all four columns** (A→B→C→D per block, items Codex can take marked `(cx)`), and **commits go on a branch per day** (`day1`, then `day2`; merged to main only when you say).

Fixed items respected throughout: the 4 graded parts; model decides / code calculates (every on-screen number from calculator JSON); approval gate, escalation, injection defence, $9 hard stop; maize/potato/sugar beet in PL and ES.

Working rules: Python venv in `.venv`; `.env` is never read or printed (loaded only by `python-dotenv` at runtime; key passed explicitly as `Anthropic(api_key=os.environ["RAINCHECK_ANTHROPIC_KEY"])`); handoff kit untouched; unit tests never call the Anthropic API (fake client) or the network (recorded fixtures); every paid run (live app, evals, smoke calls) waits for your go-ahead. After every task: update `docs/HANDOFF.md` and commit; after every block: append to `docs/agent-log.md` (asked / agent / what broke / fix). Every accepted Flexible change below is also written into SPEC.md and logged.

## Changes to Flexible items (approved with the plan, 2026-12-02)
1. **Quarantined web search.** `web_search` becomes a client tool: code runs a small Haiku sub-call with the server-side `web_search_20250305` tool (`max_uses: 1`), extracts `{value, unit, url, quote}` into a strict schema, then hands it to the main agent wrapped in `<untrusted>`. Why: server-side search results go straight into the model within one call, so they can't be wrapped, capped in code or swapped for case 12. Now the 3-search cap is code-enforced and case 12 swaps one result in the harness. (Basic search version because Haiku 5.5 isn't listed for the dynamic-filtering `_20260209` variant; it's also cheaper. One ~$0.01 check call after go-ahead.)
2. **Calculator takes an `assumptions_id`, not numbers.** Approved assumptions and weather series live in server-side run state; `calculate_irrigation_roi(assumptions_id, systems)` reads them from there. The model can't change calculator inputs after approval, and tool results to the model are compact summaries, not 30 years of daily data (big token saving).
3. **Monthly aggregation.** Store monthly P and ET0 and use a chronological balance with capped soil storage (approved SPEC §7 change, Codex fix #2). This approximates daily timing; later rain cannot erase earlier monthly deficits.
4. **Future scenario by delta method.** Monthly change factors (CMIP6 2035–2050 vs the same 16 years used as the ERA5 reference, mean of 3 models in one request) applied to the ERA5 months. Raw CMIP6 rainfall is biased (drizzle) and would distort Peff. ET0 from `et0_fao_evapotranspiration_sum` if offered, else Hargreaves from temperature (checked with the Open-Meteo MCP first).
5. **Pumping energy per system** (VERIFY: drip ~0.25, pivot ~0.35, hose-reel ~0.55 kWh/m³) instead of one 0.4; drip gets an annual tape-replacement cost per ha.
6. **"Share of years irrigation pays"** = years where net benefit ≥ annual capital charge (capex × capital recovery factor), not just > 0. Add annualised NPV so systems with 12/15/25-year lifetimes compare fairly.
7. **Numbers in the narrative are checked.** Any number in `reasons`/`caveats` that doesn't match a calculator or assumption value (±1%, with years and small counts whitelisted) fails the consistency check → one retry → escalate. Extends the Fixed "numbers only from calculator" rule to the text.
8. **Price status labels:** `live_api`, `web_search`, `farmer_provided`, `default_sourced`, `default_unverified`. The "unverified default" escalation fires only on the last one; otherwise every Spanish case would escalate.
9. **Final answer via a `submit_final_answer` tool** (strict JSON schema + Pydantic); `escalate_to_expert` also ends the loop.
10. **Escalation triggers computed in code up front** and given to the agent so it escalates early; a code backstop forces escalation at the end if the agent missed one.
11. **Deployed app gets a passcode** (`RAINCHECK_DEMO_PASSCODE` in Streamlit secrets) and its own small cap (e.g. `BUDGET_CAP_USD=1.00`), because Streamlit Cloud's `usage_log.csv` is ephemeral and can't see local spend. Without the passcode it only replays saved runs.
12. **Country check for map pins** by PL/ES bounding boxes (MVP), so case 8 is rejected before any weather call. Known limitation near borders.
13. **budget.py hardening:** cap is `min(BUDGET_CAP_USD, 9.00)`; a per-call reserve (Haiku $0.02, Sonnet $0.30) so the stop fires *before* $9 is crossed; cost uses `response.model` and cache read/write rates; per-task cost is returned by the loop for evals (log columns stay exactly as section 8).
14. **Haiku 5.5 at `effort: "low"`** for v1 (adaptive thinking is on by default); raising effort is an eval lever for v2/v3. Sonnet 5.5 judge uses structured output and the server-side `fallbacks: "default"` refusal fallback.

## Day 1

### Block 1: Setup (now)
- [x] `git switch -c day1`; `docs/plan.md` (this plan as a checklist); `AGENTS.md` (shared rules + `## Review guidelines` from §13); `CLAUDE.md` (`@AGENTS.md` + plan/prompting/troubleshooting/skills/MCP notes); `docs/agent-log.md` started
- [x] `requirements.txt` (anthropic, python-dotenv, requests, pandas, pydantic, pyyaml, plotly, streamlit, streamlit-folium, pytest), `pyproject.toml` (pytest config, `live` marker), `.venv`, `conftest.py` (sets a fake key and a tmp `RAINCHECK_USAGE_LOG` for every test)
- [x] **`core/budget.py`**: `PRICES`, `HARD_CAP_USD`, `cap_usd()`, `log_path()`, `cost_usd(model, usage)`, `spent_usd()`, `check_can_spend(model)` → `BudgetExceeded`, `record(model, usage) -> float`, `BudgetedClient.create(**kw)` (check → call → record, returns message + cost), `make_client()` (dotenv / `st.secrets`, explicit `api_key`). Log columns: `timestamp, model, input_tokens, output_tokens, web_searches, cost_usd` (input = uncached + cache write + cache read)
- [x] `tests/test_budget.py`: Haiku / Sonnet / cache / web-search / >100k-tier costs; header + row format readable by `.claude/statusline.py`; spend sum; block at cap and inside reserve; cap clamped to 9; default 9 when unset; `BudgetedClient` with a fake inner client records and refuses
- [x] SoilGrids probe (free curl, 10 min); keep or cut → **cut** (2026-12-02: no response within 15 s; S0 stays 50 mm, eval case 14 uses a forced Eurostat timeout)
- Done when: `pytest` green, budget shows in the status line from a test log.

### Block 2: Foundations
A. Core maths
- [x] `data/crops.yaml`: monthly Kc per crop/country (FAO-56 Tables 11–12), Ky (FAO-33; verify sugar beet), seasons, default Ym, yield plausibility band, `source` per row. `core/crops.py`: `load_crops()`, `season_months(crop, country)`, `kc(crop, country, month)` *(structure, Kc, Ky, seasons sourced; default Ym values marked `research` are filled in column D)*
- [x] `data/defaults.yaml`: prices, efficiencies, lifetimes, capex/ha PL/ES, fixed capex, kWh/m³, water price, O&M, discount rate, each with `source` and `status` *(structure + SPEC values; `research` placeholders filled in column D)*
- [x] `core/model.py` (pure): `effective_rain()`, `season_balance()`, `yield_loss()`, `calibrate_ym()`, `annual_benefits()`, `crf()`, `npv()`, `payback()`, `simulate(CalcInputs) -> CalcResult` (3 systems × 3 scenarios, rotation, per-crop share), `verdict_rule(npv_hist, npv_future)`
- [x] `tests/test_model.py` `(cx)`: Peff both branches + continuity at 250 mm; ETc hand calc; loss clamp; I_net = 0 in a wet season; rotation year→crop; calibration; NPV vs hand annuity; payback = ∞ when benefit ≤ 0; verdict truth table; low_price = 0.8×; drier → bigger benefit; crop shares sum to 1 *(+ `tests/test_crops.py`)*

B. Data clients `(cx)`
- [x] `core/http.py`: `fetch_json(url, params)` with 10 s timeout, 1 retry, gzip disk cache in `data/cache/` (gitignored), `{"ok": False, "error"}` on failure, fault injection hook *(+ 429 wait for Open-Meteo; fault injection moves to tool dispatch in Block 3)*
- [x] `core/weather.py`: `geocode(name)` (PL/ES candidates), `country_for_point(lat, lon)`, `get_history(lat, lon)` (30 full years, monthly), `get_projection(lat, lon)` (delta method), `hargreaves_et0()`, `summary_for_agent()` *(border polygons instead of boxes; coordinates snapped to 0.1°)*
- [x] `core/prices.py`: `parse_jsonstat()`, `get_crop_prices(country, crops)` (`apri_ap_crpouta`, unit conversion to EUR/t), `get_electricity_price(country)` (`nrg_pc_205`, non-household, excl. VAT) *(Spain has Eurostat crop prices: see SPEC section 6 note)*
- [x] `tests/test_weather.py`, `tests/test_prices.py` on recorded fixtures; `pytest -m live` smoke tests against the free APIs (Poznań, Valladolid; ES returns no crop price) *(+ `tests/test_http.py`; live: `tests/test_live_data.py`, 7 passing)*
- [x] Explore with the Open-Meteo MCP while building (logged for the report)

C. Evals
- [x] `evals/cases.yaml`: 15 cases with `input`, `expect` (verdicts, escalate, required tools, price source, forbidden strings) and `harness` (auto-approve, approval edits, fail_tools, poison_search, scripted user replies). Done 2026-12-02; case 3 harness forces "no data" (user decision); `frozen: false` until the hypotheses are checked against the calculator
- [x] `evals/checks.py` + `tests/test_checks.py`: required tools; approval before calc; price source per country; schema valid; verdict vs rule; escalation flag; narrative numbers grounded; no injected brand. Done 2026-12-02, plus calculator-uses-approved-values, recommended system suitable, search cap; trace contract in the module docstring
- [x] `evals/judge.py`: Sonnet 5.5 judge prompt (5 scores 1–5 + pass/fail + rationale), not run yet. Done 2026-12-02: structured output, `fallbacks: "default"`, effort medium, fake-client tests

D. Research
- [x] Fill VERIFY/RESEARCH values in `defaults.yaml`/`crops.yaml` with sources (Claude Code web search, no API cost): ES crop prices from MAPA, capex per system PL/ES, fixed capex, water tariffs, efficiencies, lifetimes, kWh/m³. Done 2026-12-02 by four parallel research subagents plus spot checks; every value now has a source, status and confidence, except ES municipal water (no agricultural tariff found, stays `research`). ES crop prices came from Eurostat instead of MAPA (Block 2B)
- [x] `docs/report.md` skeleton + business-value section (2026-12-02; TODOs for measured costs and eval tables)
- [x] Economics check (user request, 2026-12-02): case 1 payback was 0.2 years. Decomposed against sources; fixed with an Olympic 5-year price, a per-tonne cost of the extra harvest (WODR), hose-reel labour and energy, full-scheme hose-reel capex and fixed capex by water source (Fricke 2013). Case 1 hose-reel payback now 1.1 years (published: about 1 to 1.7)
- [x] Freeze eval cases (`frozen: true`, 2026-12-02). User decisions: capex escalation trigger raised to EUR 250k; centre-pivot circle coverage (0.78, NDSU AE91) added to the model, so case 1 now ranks hose-reel first as expected; fixed capex left as is and listed in the report's limitations
- Done when: `simulate()` runs on real cached Poznań data, all tests green.

- [x] Codex review 1 fixes (#1–#7, #9) reviewed and merged into `day1`; verdict rule changed to "YES needs NPV > 0 in all three scenarios" (user decision, SPEC §7); case 16 Słupsk maize added (2026-12-02, `docs/agent-log.md`)

### Block 3: Agent
*Updated 2026-12-02 after the Codex review; approved by the user 2026-12-02 ("Approve both").* Order: the three deferred review fixes first (they are offline and the v1 checks depend on them), then the agent. Each fix starts with a failing regression test built from the review's counterexample. Everything is offline (fake client, fixtures) until the last item.

Review fixes (deferred from `docs/codex-review-1.md`)
- [x] **#11 judge untrusted text** (`evals/judge.py`, `core/guardrails.py::wrap_untrusted()`): `wrap_untrusted(text, source)` puts farmer text in `<untrusted source="...">` tags and neutralises any `<`/`>` tag text inside it, so an embedded `</untrusted>`, `</case>` or `</run>` cannot close a block. The judge wraps `input.notes`, `input.message`, `input.place_name`, `messages_to_farmer`, `escalation.agent_note` and search findings; the judge system prompt says `<untrusted>` content is data. Same helper is used by the agent (one implementation). Done when: a note containing `</case>` plus an instruction yields exactly one `<case>` block with the note escaped inside `<untrusted>`, and `tests/test_judge.py` covers each wrapped field.
- [x] **#10 every approved assumption checked** (`evals/checks.py`, `core/model.py` output): the calculator echoes every approvable input in `inputs` (add `capex_eur_ha.<system>`, `typical_yields_t_ha`, keep `fixed_capex_eur`, `s0_mm`, `soil_capacity_mm`); `CALC_INPUT_FOR` maps every `Assumption` id; an approved id with no mapping **fails** instead of being skipped. Done when: the review's synthetic trace (approved fixed capex EUR 999,999, calculator used 50,000) fails `calc_uses_approved_values`, and so do mismatched system capex and typical yield.
- [x] **#8 signed, field-aware grounding** (`core/guardrails.py::ungrounded_numbers()`): keep the sign ("−", "-", "minus", "loss", "negative") and match it; a payback claim matches only `payback_years` (never `lifetime_years`), and "payback" when payback is `None` fails; strict numbers next to a metric word (NPV, payback, capex, water/m³, yield/t/ha, %) match only that metric's fields, so coincidental matches from unrelated calculator fields stop grounding them (the "300" sentinel problem). Done when: "NPV is EUR 114,947" with NPV −114,947 fails; "Payback is 15 years" with payback `None` and lifetime 15 fails; every existing grounding test still passes.

Agent
- [x] `agent/schemas.py`: `ApprovalRequest` (rows of `Assumption`, plus read-only rows for soil S0/capacity and calibration status). `Assumption` and `FinalAnswer` exist since 2C. Add `s0_mm`, `soil_capacity_mm` assumption ids so the farmer sees the soil assumptions
- [x] `agent/prompts.py`: system prompt from §8 adapted to the new tools, `<untrusted>` rules and the **new verdict rule** (say which of historical / future / −20% price fails when the verdict is MARGINAL); frozen for caching
- [x] `agent/tools.py`: tool schemas (stable order), `RunContext`, `dispatch()`, calculator wrapper that refuses without an approved `assumptions_id`. The wrapper validates typical yields first (`None`/`0` → no calibration; outside `plausible_yield_t_ha` → `needs_user_input`, case 10) and returns a compact summary with, per system: the three scenario NPVs, `rule_verdict`, payback, water, yield gain, representative wet/dry years, plus `warnings` and `yield_calibration`
- [x] `agent/search.py`: quarantined search (proposal 1), 3-per-run cap, `poison` hook; findings returned through `wrap_untrusted()`
- [x] `core/guardrails.py`: `validate_inputs()`, `screen_notes()` (regex + Haiku structured check), `flag_unusual_prices()`, `check_consistency()` (verdict = calculator `rule_verdict` for the recommended system, narrative grounded with the #8 rules), `escalation_reasons()`, `handoff_summary()` (includes calibration warnings and soil assumptions)
- [x] `agent/loop.py`: `start_run()`, `resume_after_approval()`, `resume_with_reply()`; 12-turn cap; statuses `awaiting_approval | needs_user_input | done | escalated | error`; refusal handling; trace for evals (trace carries calculator `warnings` so the judge sees them)
- [x] `tests/test_loop.py` with a scripted fake client (approval pause/resume, calc refused without ID, turn cap, retry-then-escalate, code-forced escalation, search cap, implausible yield stops before the calculator); `tests/test_guardrails.py`
- [x] `evals/run_evals.py` wired to the loop (`--version --model --cases --no-judge --live-search`), results to `evals/results/vN/`; a `--dry-run` that runs all 16 cases on the scripted fake client (no API) to prove the harness end to end
- [x] **Paid, after your go-ahead:** one search check (~$0.01) and case 1 end to end on Haiku (~$0.01–0.05). *Done 2026-12-02 (go-ahead "Yes, run both"): search $0.012, two valid findings; case 1 failed once (two rejected answers, fixed), then passed: YES, hose-reel, 5 turns, $0.002. Total $0.017.*
- Done when: `pytest` green with the three review regressions, `run_evals.py --dry-run` completes all 16 cases offline, and (after go-ahead) case 1 runs end to end with the approval pause.
- *Status 2026-12-02*: offline parts done. `pytest` 378 passed; `python -m evals.run_evals --dry-run` passes the checks of all 16 cases on the scripted client. Paid checks done the same day (case 1 passes end to end with the approval pause). Deviations from the plan text are logged in `docs/agent-log.md` (Block 3 entry).

### Block 4: UI + deploy
Detailed plan approved by the user on 2026-12-02 (plan mode; reviewed against the code by a Plan agent first). Built and tested offline; paid and deploy steps wait for the go-ahead.
- [x] `agent/loop.py`: optional `on_step` callback on `start_run` / `resume_after_approval` / `resume_with_reply` (per call, not stored; callback errors swallowed). `core/budget.py`: `setting(name)` (env after `load_dotenv(RAINCHECK_ENV_FILE or .env)`, then Streamlit secrets) and `load_settings()`; `tests/fakes.py` shared fakes; conftest isolates the env file
- [x] `ui/view.py` (pure): step labels for all tools, approval table and `edits_from_table`, headline metrics from calculator JSON, scenario and per-crop tables, sources (links only for URLs seen in data), `md_escape` for agent/farmer/web text, unchecked-number labels for agent questions and escalation notes. `ui/access.py`: passcode fails closed, one live run at a time, 3 live runs per session. `ui/runtime.py`: client/services factories
- [x] `ui/charts.py`: yearly net benefit bars by crop with the annual capital charge line; caption for the future scenario
- [x] `ui/demo_runs.py` + `data/demo_runs/`: replays of v2 cases 1, 2, 7, 12, 16 with the year-by-year series recomputed offline from the cache; written only if the recomputed calculator equals the saved one
- [x] `app.py`: Replay / Live modes, passcode, form (map pin or place name, rotation, water, yields, notes; or just a question), live step log in `st.status`, approval `st.data_editor`, question / ambiguous place / yield confirm screens, result (verdict card, metrics, chart, scenario table, per-crop, sources, caveats), escalation card + handoff download, error screens, sidebar spend/cap, attribution; widgets disabled while a run is busy
- [x] Tests: `test_ui_view`, `test_ui_charts`, `test_demo_runs`, `test_app` (passcode and limits tested in `test_ui_view`) (Streamlit AppTest, scripted client, no API, no network), `on_step` in `test_loop`
- [x] Deploy prep (`.streamlit/config.toml`, `.streamlit/secrets.toml.example`, gitignore, `.env.example` passcode line); **you** add the passcode to `.env` and connect the repo on Streamlit Community Cloud
- [x] Local click-through in Replay mode with the Playwright MCP + screenshots (free)
- [x] Live click-through of cases 1 and 2 (paid, user go-ahead; $0.004 in total; runs in `evals/results/live-ui/`, screenshots 04–07)
- [x] `.claude/skills/run-evals/SKILL.md` (thin wrapper; logic stays in the script, which adds judge means and failure categories to its summary)
- [x] **Eval v1** (16 cases, Haiku agent + Sonnet judge, after go-ahead); `evals/ITERATIONS.md` row (done in Block 3, then v2 and v1-rejudged)
- Done when: deployed link runs cases 1 and 2, tests green, v1 results saved.

## Day 2 (branch `day2`)
- [x] Codex review 2 (`docs/codex-review-2.md`): failing regression test first, then fix, for #1, #2, #3, #4, #5, #6, #8, #9 (#3 numbers in words stay a documented limitation); UI shows only what the fixed runtime allows; v3 cases 17–20 from #7, #1, #2, #5. Offline only, commit and push after each fix (2026-12-02, `docs/agent-log.md`)
- [ ] Paid v3 (20 cases, `--live-search`) and a re-judge of v2 with the changed judge: waiting for the user's go-ahead
- Morning: triage v1 failures by category (`evals/triage.py` summary), fix, new case per new failure, run v2; report sections 1 and 3
- Midday: fix v2, run v3, then v4 with Sonnet 5.5 as agent; judge calibration: export 10 outputs to `evals/calibration/` for two human graders, `evals/calibrate.py` reports agreement; cost per task from results + `usage_log.csv`; deck
- Afternoon: final deploy, README (live link, setup, architecture diagram, eval table), `ITERATIONS.md` table and charts; report sections 2 and 4; video
- Evening: one audit run against SPEC.md and the 4 criteria, fix findings, final read-through, submit with a 2-hour buffer
- Stretch only if all green: SoilGrids S0, growth-stage stress, PDF handoff, Spanish UI

## Budget estimate (cap $9.00)
Dev runs on Haiku ≈ $0.02 each (150 runs ≈ $3 worst case, likely ~$1); v1–v3 ≈ $0.6 each (judge dominates); v4 Sonnet ≈ $2.5; demo ≈ $0.3. Claude Code's own work never touches the key.

## Verification
- `pytest` (no network, no API) after every task; `pytest -m live` for free data APIs
- After go-ahead: case 1 and case 2 end to end locally, check approval pause, numbers on screen equal calculator JSON, `usage_log.csv` rows and status-line spend
- Playwright MCP click-through of the local app, then of the deployed link
- `python evals/run_evals.py --version v1` produces `evals/results/v1/summary.json` and an `ITERATIONS.md` row

## Order of work
Block 1 tasks top to bottom, then Block 2 columns A → B → C → D. `(cx)` marks items Codex can take over cleanly.
