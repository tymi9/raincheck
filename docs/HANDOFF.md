# Handoff

Updated by: Claude Code at 2026-12-02, Block 3 offline parts done (review fixes #8/#10/#11, agent loop, tools, search, guardrails, eval harness with dry run). Paid checks waiting for the user's go-ahead.

Branch: `day1` (pushed after this commit). `codex-fixes` is fully merged and can be deleted when the user says.

## Done
- **Block 3, offline** (approved by the user, "Approve both"; case 16 confirmed and frozen with v1):
  - Review fixes #11 (judge wraps farmer and web text in `<untrusted>`), #10 (every approved assumption checked against calculator inputs, unmapped ids fail), #8 (signed, field-aware number grounding).
  - Agent: `agent/loop.py` (`start_run`, `resume_after_approval`, `resume_with_reply`, `auto_approve`), `agent/tools.py` (10 tools, injected `Services`, approval-gated calculator, yield lock, consistency retry then escalation, code triggers override a final answer), `agent/search.py` (quarantined Haiku web search; URL, unit and injection checks; poison hook), `agent/prompts.py` (frozen system prompt; per-run facts in the first message), `ApprovalRequest` in `agent/schemas.py`.
  - Guardrails in `core/guardrails.py`: `validate_inputs`, `screen_notes` (regex, then Haiku; fails closed), `flag_unusual_prices`, `check_consistency`, `escalation_reasons`, `handoff_summary`, `grounding_sources` (shared with `evals/checks.py`).
  - Eval harness: `evals/run_evals.py` (`--version --model --cases --no-judge --live-search --dry-run --overwrite`), `evals/scripted_client.py` (rule-based stand-in for Claude, replaying client for tests).
  - SPEC §6 and §8 record the as-built tool and prompt design; design decisions and bugs in `docs/agent-log.md` (Block 3 entry).
- Offline suite: **378 passed, 7 live deselected**. Dry run: **16/16 cases pass their checks** on the scripted client. No Anthropic calls, no network.
- Earlier: codex-fixes review and merge, three-scenario verdict rule (SPEC §7), case 16, Codex fixes 1, Blocks 1 and 2A–2D (see `docs/agent-log.md`).

## In progress
- Nothing running. **Waiting for the user's go-ahead** for the two paid checks below.

## Next 3 steps
1. **Paid, after the user's go-ahead**: one live search check (~$0.01): `search_prices("sugar_beet", "precio remolacha azucarera agricultor", "ES", client=make_client())` and look at the findings and URLs. Then case 1 end to end on Haiku with the approval pause: `python -m evals.run_evals --version smoke --cases 1 --no-judge` (~$0.01–0.05). Fix what breaks (tool schema errors, prompt misunderstandings), log it.
2. **Eval v1** (after go-ahead, ~$0.5–1 with the judge): `python -m evals.run_evals --version v1 --live-search`, then triage failures by category, append a row to `evals/ITERATIONS.md` and write the run-evals skill (`.claude/skills/run-evals/SKILL.md`, logic stays in the script).
3. **Block 4**: Streamlit UI on top of `agent/loop.py` (form, live step log from `trace["tool_calls"]`, approval table with `flags` and `notes`, result card, escalation card with `trace["escalation"]["handoff"]`, 30-year chart from `state.ctx.calc_full["series"]`), seeded cache and passcode for deployment.

## Known bugs and gotchas
- **The dry run proves the harness, not the model**: `ScriptedClient` follows fixed rules and a fake search page (`https://dry-run.example/...`). It needs the gitignored `data/cache/` (weather) and falls back to `tests/fixtures/` for Eurostat and geocoding; on a machine without the cache, weather calls fail and cases escalate.
- **Never run against Claude yet**: tool schemas (`["string","null"]` types, nullable enum in `submit_final_answer`), top-level `cache_control` and `output_config` are accepted by SDK 2.16.0 signatures but untested on the API. Haiku 5.5 may also call `request_user_approval` before all data tools; the tool refuses until weather and projection are in.
- **Strict tool schemas are not used**; the final answer and search findings are validated in code with one retry (plan change 9 said strict + Pydantic).
- **Grounding is a net, not proof**: on a synthetic field "payback is 1 year" was genuinely grounded. Search prices ground claims only once approved.
- **Case 16 does not discriminate climate at verdict level** (Poznań maize 40 ha well is also NO; Słupsk potato is YES). Only the judge sees the yield-gain contrast.
- **Oviedo and case 10 are price-sensitive**: their best systems pay in historical and future climate but not at −20% prices, hence MARGINAL.
- **Monthly bucket** draws the whole 90 mm store at full ET (no FAO-56 p × TAW): rainfed ETa overstated, irrigation benefit understated. S0 50 mm and capacity 90 mm are screening defaults.
- **Eval cases are frozen**: change a case only with a logged reason in `docs/agent-log.md`; add a new case for each new failure.
- **Drip ranks first** for Valladolid sugar beet (case 3) and the 2,000 ha Andalusian estate (case 6); the judge may flag drip tape on 2,000 ha of maize.
- **Fixed capex does not scale with field size**; verdicts unaffected; listed in the report's limitations.
- **Low-confidence values**: PL/ES pivot price, Spanish capex (PL reused), drip/hose-reel lifetimes, ES `extra_cost_eur_t`, maize calibration ceiling from a Spanish trial used for Poland. All `verify`/`low` in the YAML.
- **Open-Meteo free tier rate limit**: weather calls wait 61 s and retry once on 429; the cache is warm for all six eval locations. Streamlit Cloud needs a seeded cache (Block 4).
- **YAML**: quote YES/NO everywhere (unquoted they parse as booleans); `load_cases()` rejects them.
- Every Anthropic call must go through `core.budget.make_client()` (`BudgetedClient`); unit tests never hit the network or the API.

## Commands
- `.venv/bin/python -m pytest` (offline, free)
- `.venv/bin/python -m pytest -m live` (free data APIs only; warms `data/cache/`)
- `PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m evals.run_evals --dry-run` (offline, free; results in `evals/results/dry-run/`, gitignored)
- `PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m evals.hypothesis_check --output /tmp/raincheck-hypotheses.json` (cache only)
- `.venv/bin/python -m evals.run_evals --version v1 [--cases 1] [--no-judge] [--live-search]` (spends API budget: ask the user first)
- `streamlit run app.py` (spends API budget: ask the user first; not built yet)

<!-- AUTO-SNAPSHOT: everything below is written by .claude/hooks/emergency_handoff.py -->
