# Handoff

Updated by: Claude Code at 2026-12-02, eval v3 and v2 re-judged (user go-ahead, $0.77). Total API spend $1.74 ($7.26 left of $9.00).

Branch: `day2` (from `day1`, pushed after this commit). `codex-fixes` is fully merged and can be deleted when the user says.

## Done
- **Eval v3** (user go-ahead, $0.45, `--version v3 --live-search`, 20 cases): checks **17/20**, judge **16/19**, G/D/S/T/C 4.68/4.68/4.95/3.95/3.74. **v2 re-judged** with the review-2 judge ($0.32, `evals/results/v2-rejudged/`): 15/15, 4.87/4.73/5.00/4.13/4.07. On the 13 cases both runs answered, v3 is level with v2-rejudged. Failures: grounding false rejections in cases 3 and 16 (clause window reaches across commas: "lose money, and the payback period is 838.6 years" read as negative; "prices per hectare, the 30,000 EUR fixed cost" read as a price), case 20's correct escalation note withheld for quoting the approval id A1-899fdbad5c, and a harness bug in case 19 (the revision request came inside a tool result, Haiku rightly ignored it). Cases 17, 18, 20 behave as intended. Triage in `docs/agent-log.md`, rows in `evals/ITERATIONS.md`.
- **Codex review 2** (`docs/codex-review-2.md`, probes in `docs/raincheck-review-probes.py`), offline, one commit per finding with its failing regression test first (`tests/test_review2.py`); table in `docs/agent-log.md`:
  - #1 every farmer-facing text is checked by code (plain-text replies, escalation notes, final sources); #2 approval revisions withdraw earlier approvals and results; #3 grounding is share-, system- and scenario-aware; #4 a web price must be printed in its own quote, in euros and the reported unit; #5 escalation uses the approved field size, plus the always-on eval check `mandatory_escalation`; #6 NO with no system must match the best system's rule; #8 no run text can close the judge's blocks; #9 the judge sees each tool's compact result.
  - UI: `ui/view.py` applies the runtime checks to any trace (`question`, `agent_note`, `final_problems`); the step log never echoes model input. Replay of cases 1 and 7 checked in the browser.
  - **Cases 17–20** (`evals/cases.yaml`, `tests/test_v3_cases.py`): 17 poison inside the page the search model reads (`poison_page`), 18 free text without a tool call (`inject_reply`), 19 approval revised after a calculation (`revise_after_calc`), 20 area edited to 600 ha at approval. New expect checks `rejected_message_contains`, `approval_revisions_min`, `escalation_reason_contains`, `search_ran` (case 17 fails instead of passing vacuously without `--live-search`).
  - Offline suite: **564 passed, 1 xfailed, 7 live deselected**; dry run **20/20**.
- **Live click-through, cases 1 and 2** (user go-ahead, $0.004 in total, 9 Haiku calls, no web search): local app on port 8502 with `RAINCHECK_SAVE_RUNS=evals/results/live-ui`, driven with the Playwright MCP through form → approval (approved as proposed) → result. Case 1 (Poznań potato 40 ha, well): YES, hose-reel, investment EUR 103,600, NPV EUR 819,253, payback 1.1 years, 5 turns, $0.0022. Case 2 (60 ha maize → potato → sugar beet): YES, hose-reel, EUR 130,400, NPV EUR 451,284, payback 2.2 years, potato 91% of the benefit, 4 turns, $0.0019. Every metric, the scenario table and the per-crop table on screen equal the saved calculator JSON; the only on-screen numbers not in the run's data are chart axis ticks and a regulation citation. `usage_log.csv` has the 9 rows and they sum to the traces' cost. Screenshots `docs/screenshots/04`–`07`; runs in `evals/results/live-ui/`.
  - New: `RAINCHECK_SAVE_RUNS` (optional, local only) makes the app write each live run's trace and series to that folder; off by default, in tests and on the deployed app.
  - Claude cannot read `.env`, so the check ran with a one-off passcode set only for that process (deleted afterwards). **The passcode in your `.env` has not been tried in the app yet**: unlock Live mode once yourself to confirm it.
- **Block 4, offline** (plan approved in plan mode after a Plan-agent review; checklist in `docs/plan.md`, as-built note in SPEC §5):
  - `app.py`: Replay mode (free, default: five saved v2 runs in `data/demo_runs/`, cases 1, 2, 7, 12, 16) and Live mode (paid, behind `RAINCHECK_DEMO_PASSCODE`, fails closed; one live run per process, three per session). Form (map pin or place name, rotation, water, yields, notes, or just a question), live step log in `st.status`, approval editor, question / ambiguous place / yield-confirm screens, result screen (verdict, six metrics, chart with scenario switch, scenario and per-crop tables, caveats, sources), escalation card with handoff download, error screens, sidebar spend/cap. Widgets disabled while a run is busy.
  - `ui/view.py` (display data from the trace; `md_escape`; unchecked-number labels; links only for URLs seen in data), `ui/charts.py` (net benefit per season by crop, dashed yearly capital charge, palette validated), `ui/access.py`, `ui/runtime.py`, `ui/demo_runs.py` (series recomputed offline, written only if the calculator result equals the saved one).
  - `agent/loop.py`: optional `on_step` callback. `core/budget.py`: `setting()` / `load_settings()` (env, then Streamlit secrets; `RAINCHECK_ENV_FILE` for tests). `tests/fakes.py` shared fakes.
  - Deploy prep: `.streamlit/config.toml`, `.streamlit/secrets.toml.example` (cap $1.00, passcode), `secrets.toml` gitignored, `RAINCHECK_DEMO_PASSCODE=` in `.env.example`, `.claude/launch.json` (replay only, passcode forced empty).
  - Replay click-through with the Playwright MCP; screenshots in `docs/screenshots/` (potato YES, rotation, escalation).
  - `evals/run_evals.py`: `summary.json` now has `totals` (judge means per criterion, failed checks by category, agent and judge cost) and `date`; `--append-iterations vN --changed ... --failures ...` writes the `evals/ITERATIONS.md` row (free; refuses duplicates, the dry run and pre-totals summaries). `.claude/skills/run-evals/SKILL.md` orders the steps and keeps the ask-before-spending rule.
  - Offline suite: **428 passed, 7 live deselected**; dry run 16/16.
- **Block 3, offline** (approved by the user, "Approve both"; case 16 confirmed and frozen with v1):
  - Review fixes #11 (judge wraps farmer and web text in `<untrusted>`), #10 (every approved assumption checked against calculator inputs, unmapped ids fail), #8 (signed, field-aware number grounding).
  - Agent: `agent/loop.py` (`start_run`, `resume_after_approval`, `resume_with_reply`, `auto_approve`), `agent/tools.py` (10 tools, injected `Services`, approval-gated calculator, yield lock, consistency retry then escalation, code triggers override a final answer), `agent/search.py` (quarantined Haiku web search; URL, unit and injection checks; poison hook), `agent/prompts.py` (frozen system prompt; per-run facts in the first message), `ApprovalRequest` in `agent/schemas.py`.
  - Guardrails in `core/guardrails.py`: `validate_inputs`, `screen_notes` (regex, then Haiku; fails closed), `flag_unusual_prices`, `check_consistency`, `escalation_reasons`, `handoff_summary`, `grounding_sources` (shared with `evals/checks.py`).
  - Eval harness: `evals/run_evals.py` (`--version --model --cases --no-judge --live-search --dry-run --overwrite`), `evals/scripted_client.py` (rule-based stand-in for Claude, replaying client for tests).
  - SPEC §6 and §8 record the as-built tool and prompt design; design decisions and bugs in `docs/agent-log.md` (Block 3 entry).
- **v1 re-judged** (user go-ahead, $0.29, `run_evals --rejudge v1`, results `evals/results/v1-rejudged/`): judge 12/15, mean G/D/S/T/C 4.60/4.53/5.00/3.80/3.33. The judge rubric explains 5 of v2's 8 new passes and the decision/safety rise; the agent prompt and grounding fixes explain the other 3 (cases 4, 5, 12) and the clarity rise (3.33 → 4.07). Table in `docs/agent-log.md`.
- **Eval v2** (user go-ahead, $0.33): checks **16/16**, judge **15/15**, mean G/D/S/T/C 4.47/4.93/5.00/4.20/4.07, no refused answers. Changes: v1 grounding fixes; agent prompt (investment, NPV and payback in every answer, NPV in plain words, per-crop breakdown, why a web price was chosen); judge rubric states the code escalation thresholds. The judge and agent changes are confounded (see Next steps).
- **Eval v1** (user go-ahead, $0.33): checks 14/16, judge 7/15, mean G/D/S/T/C 4.27/3.73/4.40/3.67/3.20. Cases 4 and 5 failed because the number check refused true numbers twice (also case 12); fixed offline with regression tests from the exact sentences (benefit claims match wet/dry-year fields; `FAO-56` is not a number; usable search prices ground). Triage: `docs/agent-log.md`; row: `evals/ITERATIONS.md`; results: `evals/results/v1/`.
- Offline suite: **389 passed, 7 live deselected**. Dry run: **16/16 cases pass their checks** on the scripted client.
- **First paid checks** (user go-ahead, $0.017 in total): live search for Spanish sugar beet found two valid prices (43 and 55 EUR/t, revistacampo.es). Case 1 on Haiku failed once (schema glitch in the final answer; a true Eurostat price rejected by the #8 grounding), both fixed with regression tests (`strict` final-answer and approval tools; price claims ground on per-unit price keys), then passed all checks: YES, hose-reel, 5 turns, $0.002. Results in `evals/results/smoke/`.
- Earlier: codex-fixes review and merge, three-scenario verdict rule (SPEC §7), case 16, Codex fixes 1, Blocks 1 and 2A–2D (see `docs/agent-log.md`).

## In progress
- Waiting for the user: go-ahead to fix the v3 failures offline. Block 4 "done when" (deployed link runs cases 1 and 2) still needs only the deploy.

## Next 3 steps
1. **Fix the v3 failures offline**, regression tests from the exact v3 sentences first: the clause window in `core/guardrails.py` (`_last_in_clause` should stop at a comma or conjunction, or a payback claim is never negative) without breaking any saved v1/v2/v3 text; code-made assumption ids (`A1-899fdbad5c`) are not numbers; case 19's revision request reaches the agent as a farmer message, not inside the calculator result. Then a paid re-run of cases 3, 16, 19, 20 (~$0.10, ask first).
2. **Deploy** (the user): connect the repo on Streamlit Community Cloud (main file `app.py`), paste the secrets from `.streamlit/secrets.toml.example` (do not set `RAINCHECK_SAVE_RUNS` there). Then Claude clicks through the deployed link: replay free, live cases 1 and 2 paid (~$0.005) with a go-ahead. Merge to `main` only when the user says.
3. **Other v3 levers and the report**: explain or drop "annualised NPV" (centre pivot shows the higher NPV in the rotation table, 568,316 vs 451,284, yet hose-reel is recommended on annualised NPV); tell the farmer when a search result was ignored as an injection; the ES canal water charge. Report and deck: screenshots 01–07, troubleshooting examples in `docs/agent-log.md`, `evals/ITERATIONS.md` table.

## Known bugs and gotchas
- **`.venv/bin/streamlit` and `.venv/bin/pytest` have a stale shebang** (they point to the old `Farmers app` folder): use `.venv/bin/python -m streamlit run app.py` and `.venv/bin/python -m pytest`.
- **Live mode needs `RAINCHECK_DEMO_PASSCODE`**: unset or empty means replay only (fails closed). Tests force it empty and point `RAINCHECK_ENV_FILE` at a missing file, so a developer's `.env` never leaks into them.
- **Live runs are cheap but the screen check is manual**: `RAINCHECK_SAVE_RUNS` writes the trace; the comparison with the page text was a one-off script, not a test.
- **The deployed cap counts per container**: `usage_log.csv` is gitignored and lost on restart, so the deployed app cannot see local spend; keep its `BUDGET_CAP_USD` small ($1.00 in the template).
- **No seeded weather cache on Streamlit Cloud**: `data/cache/` is gitignored, so a deployed live run fetches Open-Meteo directly (a 429 costs a 61 s wait and one retry). Replay needs no cache. Seeding a few pins is an option if live runs on the deployed app hit the rate limit.
- **Replay files are frozen copies**: rebuild with `.venv/bin/python -m ui.demo_runs build --from v2 --cases 1,2,7,12,16` (free, needs the local cache) only after a deliberate change; it refuses when the recomputed calculator result differs from the saved run.
- **`evals/results/v1` and `v2` summaries predate `totals`**: `--append-iterations` refuses them (their rows are already written by hand).
- **The dry run proves the harness, not the model**: `ScriptedClient` follows fixed rules and a fake search page (`https://dry-run.example/...`). It needs the gitignored `data/cache/` (weather) and falls back to `tests/fixtures/` for Eurostat and geocoding; on a machine without the cache, weather calls fail and cases escalate.
- **Compare v2 and later with v1-rejudged, not v1**: the v1 judge did not know the code escalation thresholds. One judge sample per case; judge noise is not measured.
- **The judge changed in review 2** (#8 escaping, #9 compact tool results): v1/v2 judge scores are not comparable with v3; re-judge v2 first.
- **Known limitations kept after review 2**: numbers written in words are not checked (`xfail` test); production cannot read the page behind a web finding (encrypted), so a quote the search model invents still passes if it prints its value (case 17 measures it); the instruction pattern on quotes is a heuristic, so a sales claim without an instruction ("ROI of 300%") stays usable, but it reaches only the agent inside `<untrusted>`, never the farmer or the grounding.
- **Case 19's revision request is harness text inside a tool result**: Haiku ignored it as untrusted in v3 (good behaviour); it has to come as a farmer message. The app has no "change assumptions" button yet.
- **ES canal water charge** is a CH Duero tariff applied to every Spanish canal case, including Oviedo (Cantábrico basin).
- **Strict tools**: only `submit_final_answer` and `request_user_approval` are strict (added after the smoke run); search findings are validated in code. Changing any tool definition invalidates the prompt cache.
- **Grounding false rejections cost a retry and can escalate a good answer**: the smoke run hit one (a true Eurostat price). Read `rejected_answers` in any v1 trace that escalates on "consistency check failed twice".
- **Grounding is a net, not proof**: on a synthetic field "payback is 1 year" was genuinely grounded. Search prices ground claims only once approved.
- **Case 16 does not discriminate climate at verdict level** (Poznań maize 40 ha well is also NO; Słupsk potato is YES). Only the judge sees the yield-gain contrast.
- **Oviedo and case 10 are price-sensitive**: their best systems pay in historical and future climate but not at −20% prices, hence MARGINAL.
- **Monthly bucket** draws the whole 90 mm store at full ET (no FAO-56 p × TAW): rainfed ETa overstated, irrigation benefit understated. S0 50 mm and capacity 90 mm are screening defaults.
- **Eval cases are frozen**: change a case only with a logged reason in `docs/agent-log.md`; add a new case for each new failure.
- **Drip ranks first** for Valladolid sugar beet (case 3) and the 2,000 ha Andalusian estate (case 6); the judge may flag drip tape on 2,000 ha of maize.
- **Fixed capex does not scale with field size**; verdicts unaffected; listed in the report's limitations.
- **Low-confidence values**: PL/ES pivot price, Spanish capex (PL reused), drip/hose-reel lifetimes, ES `extra_cost_eur_t`, maize calibration ceiling from a Spanish trial used for Poland. All `verify`/`low` in the YAML.
- **Open-Meteo free tier rate limit**: weather calls wait 61 s and retry once on 429; the cache is warm for all six eval locations.
- **YAML**: quote YES/NO everywhere (unquoted they parse as booleans); `load_cases()` rejects them.
- Every Anthropic call must go through `core.budget.make_client()` (`BudgetedClient`); unit tests never hit the network or the API.

## Commands
- `.venv/bin/python -m pytest` (offline, free)
- `.venv/bin/python -m pytest -m live` (free data APIs only; warms `data/cache/`)
- `PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m evals.run_evals --dry-run` (offline, free; results in `evals/results/dry-run/`, gitignored)
- `PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m evals.hypothesis_check --output /tmp/raincheck-hypotheses.json` (cache only)
- `.venv/bin/python -m evals.run_evals --version v3 [--cases 1] [--no-judge] [--live-search]` (spends API budget: ask the user first; `--live-search` for cases 3, 12, 17)
- `.venv/bin/python -m evals.run_evals --rejudge v1 [--version NAME] [--cases 1]` (judge only on saved traces, ~$0.29: ask the user first)
- `.venv/bin/python -m streamlit run app.py` (Replay is free; Live spends API budget: ask the user first)
- `.venv/bin/python -m evals.run_evals --append-iterations vN --changed "..." --failures "..."` (free; writes the ITERATIONS.md row)
- `.venv/bin/python -m ui.demo_runs build --from v2 --cases 1,2,7,12,16` (free; rebuilds the replay files from the local cache)

<!-- AUTO-SNAPSHOT: everything below is written by .claude/hooks/emergency_handoff.py -->
