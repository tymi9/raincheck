# Handoff

Updated by: Claude Code at 2026-12-02, eval v1 run and triaged (checks 14/16, judge 7/15, $0.33); three grounding bugs it found are fixed offline. v2 changes wait for the user.

Branch: `day1` (pushed after this commit). `codex-fixes` is fully merged and can be deleted when the user says.

## Done
- **Block 3, offline** (approved by the user, "Approve both"; case 16 confirmed and frozen with v1):
  - Review fixes #11 (judge wraps farmer and web text in `<untrusted>`), #10 (every approved assumption checked against calculator inputs, unmapped ids fail), #8 (signed, field-aware number grounding).
  - Agent: `agent/loop.py` (`start_run`, `resume_after_approval`, `resume_with_reply`, `auto_approve`), `agent/tools.py` (10 tools, injected `Services`, approval-gated calculator, yield lock, consistency retry then escalation, code triggers override a final answer), `agent/search.py` (quarantined Haiku web search; URL, unit and injection checks; poison hook), `agent/prompts.py` (frozen system prompt; per-run facts in the first message), `ApprovalRequest` in `agent/schemas.py`.
  - Guardrails in `core/guardrails.py`: `validate_inputs`, `screen_notes` (regex, then Haiku; fails closed), `flag_unusual_prices`, `check_consistency`, `escalation_reasons`, `handoff_summary`, `grounding_sources` (shared with `evals/checks.py`).
  - Eval harness: `evals/run_evals.py` (`--version --model --cases --no-judge --live-search --dry-run --overwrite`), `evals/scripted_client.py` (rule-based stand-in for Claude, replaying client for tests).
  - SPEC §6 and §8 record the as-built tool and prompt design; design decisions and bugs in `docs/agent-log.md` (Block 3 entry).
- **Eval v1** (user go-ahead, $0.33): checks 14/16, judge 7/15, mean G/D/S/T/C 4.27/3.73/4.40/3.67/3.20. Cases 4 and 5 failed because the number check refused true numbers twice (also case 12); fixed offline with regression tests from the exact sentences (benefit claims match wet/dry-year fields; `FAO-56` is not a number; usable search prices ground). Triage: `docs/agent-log.md`; row: `evals/ITERATIONS.md`; results: `evals/results/v1/`.
- Offline suite: **384 passed, 7 live deselected**. Dry run: **16/16 cases pass their checks** on the scripted client.
- **First paid checks** (user go-ahead, $0.017 in total): live search for Spanish sugar beet found two valid prices (43 and 55 EUR/t, revistacampo.es). Case 1 on Haiku failed once (schema glitch in the final answer; a true Eurostat price rejected by the #8 grounding), both fixed with regression tests (`strict` final-answer and approval tools; price claims ground on per-unit price keys), then passed all checks: YES, hose-reel, 5 turns, $0.002. Results in `evals/results/smoke/`.
- Earlier: codex-fixes review and merge, three-scenario verdict rule (SPEC §7), case 16, Codex fixes 1, Blocks 1 and 2A–2D (see `docs/agent-log.md`).

## In progress
- Nothing running. Waiting for the user: apply the proposed v2 changes (judge prompt states the code escalation thresholds; agent prompt asks for the rotation's per-crop breakdown, plain-words NPV and key numbers in a NO answer) and run v2 (~$0.35).

## Next 3 steps
1. **v2 after the user's go-ahead**: apply the agreed changes, log the judge change as a change of instrument, run `python -m evals.run_evals --version v2 --live-search`, append the row to `evals/ITERATIONS.md`. Day 2 work goes on branch `day2` (AGENTS.md rule 11).
2. **Run-evals skill**: `.claude/skills/run-evals/SKILL.md` (runs the script, summarises failures by category, appends to `evals/ITERATIONS.md`; logic stays in the script).
3. **Block 4**: Streamlit UI on `agent/loop.py` (form, step log from `trace["tool_calls"]`, approval table with `flags` and `notes`, result and escalation cards, 30-year chart from `state.ctx.calc_full["series"]`), seeded cache, passcode.

## Known bugs and gotchas
- **The dry run proves the harness, not the model**: `ScriptedClient` follows fixed rules and a fake search page (`https://dry-run.example/...`). It needs the gitignored `data/cache/` (weather) and falls back to `tests/fixtures/` for Eurostat and geocoding; on a machine without the cache, weather calls fail and cases escalate.
- **v1 numbers predate the grounding fixes**: cases 4, 5 and 12 should now finish (replayed offline), but no paid rerun has confirmed it.
- **The judge does not know the code thresholds**: it asks for escalation on sourced defaults and ~EUR 100k investments (5 cases); fix proposed, not applied.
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
