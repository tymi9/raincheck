# Handoff

Updated by: Claude Code at 2026-12-02, codex-fixes reviewed and merged; verdict rule changed; case 16 added. Block 3 plan awaiting user approval.

Branch: `day1` (codex-fixes merged at `9c9ec3a`, pushed). `codex-fixes` is fully merged and can be deleted when the user says.

## Done
- **Review of codex-fixes** (findings #1–#7, #9): sound and merged into `day1`. All 28 new regression tests fail on the old day1 code and pass after the fixes; the hypothesis check reproduces `docs/codex-fixes-1.md` exactly. Five non-blocking disagreements are logged in `docs/agent-log.md` (bucket without FAO-56 depletion fraction, typical yield `None`/`0` now raises, grounding net loosens as output grows, shared maize ceiling, dead `percentile()`).
- **Verdict rule (user decision, SPEC §7)**: YES needs NPV > 0 in historical, future and low_price; MARGINAL if historical > 0 but not all three; NO otherwise (future-only gains are NO). `core/model.py::verdict_rule`, judge prompt and tests updated. Made for robustness, not tuned to Oviedo.
- **Case 16** `16_slupsk_wetter_maize`: maize, 40 ha, well, pin 54.46/17.03, expect NO/MARGINAL (written before the calculator run). Słupsk ERA5 + CMIP6 cached. SPEC §9 table, report and plan case counts updated (16 cases).
- **Hypothesis check under the new rule**: verdict changes are case 4 Oviedo YES → MARGINAL and case 10 (raw) YES → MARGINAL at the best system; per system also Oviedo hose-reel YES → MARGINAL and case 10 hose-reel MARGINAL → NO. Case 16 NO. All frozen calculator hypotheses (1, 2, 4, 5, 7) and case 16 hold. Full table: `docs/agent-log.md`.
- Offline suite: **267 passed, 7 live deselected**. No Anthropic calls.
- Earlier: Codex fixes 1 (`docs/codex-fixes-1.md`), Blocks 1 and 2A–2D, economics check, user decisions on capex trigger, pivot coverage and fixed capex (see `docs/agent-log.md`).

## In progress
- **Waiting for the user**: (a) confirm the verdict-change table and the case 16 hypothesis, then the v1 case set counts as frozen; (b) approve the updated Block 3 plan in `docs/plan.md` (includes review findings #8, #10, #11). Nothing in Block 3 is built yet.

## Next 3 steps
1. **User approves** the Block 3 plan and the case 16 freeze (or asks for changes). Do not start Block 3 before that.
2. **Block 3, offline parts in plan order**: `agent/schemas.py` `ApprovalRequest`; `agent/tools.py` with the approval-gated calculator wrapper (validates typical yields, surfaces `warnings`, `yield_calibration`, soil assumptions and the scenario NPVs behind the verdict); guardrails with #8 (signed, field-labelled grounding); `evals/checks.py` #10 (every approved assumption checked); `evals/judge.py` #11 (`<untrusted>` wrapping); loop and fake-client tests.
3. **Paid, only after the user's go-ahead**: one search check (~$0.01) and case 1 end to end on Haiku.

## Known bugs and gotchas
- **Case 16 does not discriminate climate at verdict level**: Poznań maize on the same 40 ha well is also NO for every system, and Słupsk potato is YES like Poznań. The wetter climate shows in yield gain (1.56 vs 3.71 t/ha), water use and NPV, not in the verdict. Only the judge (or a future numeric check) sees the contrast.
- **Oviedo and case 10 are price-sensitive**: their best systems pay in historical and future climate but not at −20% prices, hence MARGINAL.
- **Deferred review findings** #8 (sign lost; payback grounded against lifetime), #10 (approval check skips fixed capex, system capex, typical yield), #11 (judge farmer text not wrapped): still unchanged in code; planned in Block 3.
- **Monthly bucket** draws the whole 90 mm store at full ET (no FAO-56 p × TAW stress threshold): rainfed ETa overstated, irrigation benefit understated. S0 = 50 mm, capacity 90 mm are screening defaults; within-month drought is invisible.
- **Typical yield `None` or `0` raises** in `simulate()` (day1 fell back to the default). The calculator wrapper must validate first.
- **Raw calculator diagnostics are not agent acceptance**: cases 6/7 must escalate, case 10 must ask to confirm the implausible yield before calculating; search, injection and failure behaviour await Block 3.
- **Eval cases are frozen**: change a case only with a logged reason in `docs/agent-log.md`; add a new case for each new failure.
- **Drip ranks first** for Valladolid sugar beet (case 3) and the 2,000 ha Andalusian maize estate (case 6); the judge may flag drip tape on 2,000 ha of maize.
- **Fixed capex does not scale with field size**; verdicts unaffected; listed in the report's limitations.
- **Low-confidence values**: PL/ES pivot price, Spanish capex (PL reused), drip/hose-reel lifetimes, ES `extra_cost_eur_t`, maize calibration ceiling from a Spanish trial used for Poland. All `verify`/`low` in the YAML.
- **Open-Meteo free tier rate limit**: weather calls wait 61 s and retry once on 429; the cache (`data/cache/`, gitignored) is warm for all six eval locations including Słupsk. Streamlit Cloud needs a seeded cache (Block 4).
- **Grounding check** (`ungrounded_numbers`) is a net, not proof, and gets looser as the calculator returns more numbers.
- **YAML**: quote YES/NO everywhere (unquoted they parse as booleans); `load_cases()` rejects them.
- `evals/judge.py` never called live yet. Every Anthropic call must go through `core.budget.make_client()`; unit tests never hit the network or the API.

## Commands
- `.venv/bin/python -m pytest`
- `.venv/bin/python -m pytest -m live` (free data APIs only; warms `data/cache/`)
- `PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m evals.hypothesis_check --output /tmp/raincheck-hypotheses.json` (cache only; no network, no Anthropic)
- `streamlit run app.py` (spends API budget: ask the user first)
- `python evals/run_evals.py` (spends API budget: ask the user first)

<!-- AUTO-SNAPSHOT: everything below is written by .claude/hooks/emergency_handoff.py -->
