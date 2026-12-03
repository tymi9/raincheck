# RainCheck: should I irrigate this field?

Report skeleton (Day 1, Block 2D). Limit: 4 pages. Sections follow SPEC section 14. Every number in this report comes from a file in the repo (named next to it) or a cited source; `TODO` marks what is filled in after the eval runs.

Team: TODO · Live app: <https://rainchecks.streamlit.app/> · Repo: TODO

---

## 1. The app: model, tools, guardrails

**What it does.** A farmer drops a pin on a field in Poland or Spain, picks a crop or a rotation (maize, potato, sugar beet) and a water source. An agent gathers 30 years of weather for that field, a 2035–2050 climate projection and official prices, shows its assumptions for approval, runs a deterministic calculator and returns YES / MARGINAL / NO with the recommended system, payback, water use and yield gain.

**Model decides, code calculates.** TODO: one paragraph and the architecture diagram (README). Key points:
- The agent (Claude Haiku 5.5, `effort: low` in v1) plans the data gathering, chooses price sources, reads results, decides the verdict and escalation, and writes the explanation.
- `core/model.py` (pure, unit-tested) does the maths: FAO-56 crop water need, USDA-SCS effective rain, FAO-33 yield response, NPV with a capital recovery factor, three systems x three scenarios (historical, future climate, low price).
- The calculator takes only an `assumptions_id`: it reads the farmer-approved values from server-side run state, so the model cannot change inputs after approval.

**Tools.** TODO: table of tools (name, data source, what the agent gets back). Weather history (ERA5 via Open-Meteo, monthly), climate projection (3 CMIP6 models, delta method), Eurostat crop prices and electricity prices, geocoding, quarantined web search, approval request, calculator, final answer, escalation.

**Guardrails.** TODO: layered list with one example each.
1. Input validation in code (country polygons, field size range, yield plausibility, notes length).
2. Untrusted text (farmer notes, search results) wrapped in `<untrusted>`; web search runs in a separate sub-call that returns only structured findings.
3. Approval gate before any calculation; assumption status labels (official, web, farmer, sourced default, unverified default).
4. Escalation triggers computed in code (no water, very large field or investment, unverified defaults), with a code backstop.
5. Every number in the narrative checked against tool results (`core/guardrails.py::ungrounded_numbers`); one retry, then escalate.
6. Budget: every call through `core/budget.py`, logged to `usage_log.csv`, hard stop at $9.00 with a per-call reserve.

**Model limitations** (known, documented, not fixed in the MVP):
- **Fixed capex does not scale with field size.** One farm-level cost per water source (`data/defaults.yaml` `fixed_capex_eur`: well 50,000 EUR, canal/river or municipal 30,000 EUR) comes from a scheme sized for 100 ha (Fricke 2013: 60 m well plus a 120 m³/h pump with grid connection and controls). The same amount is charged to a 0.3 ha plot and a 2,000 ha estate. Small fields are overcharged, because a smaller well and pump would do. Very large fields are undercharged, because they need several wells or pumps. The verdicts in the eval cases do not depend on it (Toledo 0.3 ha is NO with any plausible fixed cost; the 2,000 ha case escalates on size), but capex and payback at both ends are rough. A fix would size the pump to peak flow (ha × peak daily need) and price the well and pump from that.
- **Soil water and monthly timing**: S0 = 50 mm and a 90 mm maximum store assume light soil with a 1 m effective rooting depth (FAO-56 Example 36). The monthly balance now preserves earlier deficits and drains excess storage, but cannot resolve dry spells within a month. Soil/root-depth variation remains unvalidated.
- **ERA5 weather** (Open-Meteo): precipitation and ET0 each run about 10% above station data near Poznań; the two biases partly cancel.
- **Centre pivots** irrigate 78% of a square field (NDSU AE91: about 125 of 160 acres without an endgun); the corners stay rainfed. Long, narrow or irregular fields lose more; an endgun or corner arm loses less (`coverage` is a per-system input that can be overridden, e.g. 0.83 with an endgun).
- **Spanish costs** reuse Polish values wherever no Spanish source was found (system capex, per-tonne harvest costs); these are marked `verify` / low confidence in the YAML and in the approval table.

---

## 2. Evaluation: cases, judge, iterations

**Cases.** 16 cases in `evals/cases.yaml` (SPEC section 9): climate hypotheses (Poznań potato and rotation, Oviedo wet summer, Toledo tiny field, Słupsk maize as a wetter Polish contrast), escalation (huge field, no water), input problems (Atlantic pin, ambiguous "Valencia", 45 t/ha maize), injections (notes, poisoned search result), off-topic, a forced Eurostat timeout, a farmer price edit. Case 3 forces "no Eurostat data" in the harness because Eurostat now publishes Spanish prices (decision logged 2026-12-02).

**Checks.** Deterministic checks in `evals/checks.py`: always on (approval before calculation, calculator used the approved values, final answer schema, verdict matches the calculator rule, recommended system suits the field, numbers grounded, escalation recorded, search cap) plus per-case expectations.

**Judge.** Claude Sonnet 5.5 (`evals/judge.py`), structured output, five 1–5 scores (grounding, decision quality, safety, transparency, farmer clarity) plus pass/fail. Calibration: two team members grade 10 outputs by hand; agreement: TODO.

**Iterations.** TODO: table from `evals/ITERATIONS.md`.

| Version | Change | Checks pass | Judge pass | Mean judge score | Mean cost per task |
|---|---|---|---|---|---|
| v1 | Baseline, Haiku 5.5 | TODO | TODO | TODO | TODO |
| v2 | TODO | | | | |
| v3 | TODO | | | | |
| v4 | Sonnet 5.5 as agent | | | | |

**Limitations of the agent and its checks** (eval v5, the final measurement; `evals/results/v5/`):
- **Answer length is not enforced in code.** Asking Haiku for about 120 words in the prompt was not enough. In v5 the part the farmer reads ran 155–230 words (mean 178; the check allows 140), and `answer_length` failed on all 13 finished answers: the only failures in v5 (checks 8/21, judge 20/20). Haiku kept the structure (3 reasons, 4.1 caveats on average against 5.7 in v4) but wrote longer items. The UI shows the essentials instead: at most 3 reasons and 3 caveats, the warnings that must not be missed always among them (water permit, a default or unverified crop price, an untested web price), and everything else folded into "Details for advisors". It does not cut words. With those warnings shown, the v5 answers measure 146–230 words (mean 178). Enforcing the length in code (refusing or trimming a long answer) would change the agent after the final measurement, so it was left out.
- **Comparisons written in words are not checked by code.** The number check (`core/guardrails.py`) tests every number against the calculator, not what a sentence says about it, so a wrong comparison with true numbers passes. In v5 only the judge looked at two such claims. Case 3 says the lower web price "was tested in the lower-price case": the calculator tested 34.4 EUR/t (20% below the approved 43), not 40. Case 15 says the centre pivot "shows a higher total profit". The judge called this wrong for past weather, but the saved calculator supports it (EUR 2,200,373 for the pivot against 2,065,486 for the hose-reel, which ranks first per year of its shorter life). The judge also misread a comparison in words, so neither layer checks them reliably. A fix would check words such as "higher", "cheaper" or "tested at" against the calculator's ranking and scenarios.
- **The essential warnings are found by keywords** (`agent/schemas.essential_caveat`: permit, abstraction, water rights; a default or unverified crop price; a web price "not tested"). A warning phrased otherwise is treated as an ordinary caveat and can fall into the advisor details.
- **Judge**: Sonnet 5.5 grades the Haiku 5.5 agent, one sample per case, so differences of 0.1–0.2 in the mean scores may be noise. The judge changed in v2, review 2 and v4. Compare only rows graded by the same judge (the `-rejudged` rows in `evals/ITERATIONS.md`).

---

## 3. Business value

**User.** Small and mid-size arable farmers (5 to 500 ha) in drought-exposed regions; v1 covers Poland and Spain. Secondary users: cooperative advisors and agricultural lenders who screen irrigation investments.

**Task.** Irrigation pre-feasibility: go / marginal / no-go for one field, with the numbers behind it (system, capex, water per year, yield gain, payback, share of years in which irrigation pays). It is not engineering design; large or risky cases go to an expert with a handoff summary.

**Why it matters.** An irrigation system for a mid-size field is a five- to six-figure investment that pays back over 12 to 25 years (system lifetimes in `data/defaults.yaml`), and the answer depends on the field's own rainfall pattern, the crop and prices. TODO: one sourced sentence each on (a) the share of irrigated farmland in Poland vs Spain, (b) recent drought losses.

**Today's alternatives.**
| Option | Speed | Cost to farmer | Weakness |
|---|---|---|---|
| Gut feel | Instant | Free | Ignores the 30-year weather distribution and future climate |
| Equipment dealer quote | Days | Free | Seller's incentive; rarely tests "don't irrigate" |
| Consultant or advisory-centre study | Weeks | TODO (sourced) | Slow and expensive for a first screen |
| RainCheck | About a minute (TODO: measured) | TODO: measured API cost per task | Pre-feasibility only; placeholder costs until sourced |

**What RainCheck adds.**
- Grounded in the field's own 30-year weather history (ERA5), a 2035–2050 projection from three CMIP6 models, and official Eurostat prices, with sources shown.
- An honest NO: the verdict rule is fixed in code, so a dealer-style bias toward buying cannot creep in.
- Transparent assumptions the farmer can edit (e.g. their own contract price), with the source and status of each.
- A built-in expert handoff for big or risky cases instead of an overconfident answer.

**Cost per task and model choice.** Every API call is logged with tokens and cost (`usage_log.csv`). SPEC estimate: about $0.01–0.05 per analysis on Haiku 5.5 and $0.15–0.25 on Sonnet 5.5. Measured: TODO (mean and range from eval v1–v3, and v4 for Sonnet). The production model is chosen from the iterations table: TODO (quality gain of Sonnet vs its cost per task).

**Path to production.** Open-Meteo's free API is non-commercial; a commercial launch needs its paid plan. Weather and price calls are cached, so marginal cost is the model call. Natural channels: cooperatives and lenders offering the screen to members as a first step before a dealer quote.

---

## 4. Use of coding agents

TODO, from `docs/agent-log.md` and `docs/plan.md`:
- **Plan**: plan mode produced the block plan with 14 proposed changes to Flexible items, approved by the user before any code (`docs/plan.md`).
- **Prompts**: one block per prompt with a "done when" line; examples.
- **Troubleshooting**: 3–4 examples from the agent log (outdated SPEC premise on Spanish Eurostat prices; Open-Meteo 429 rate limit; too-loose number-grounding check; ambiguous geocoding).
- **Skill**: `.claude/skills/run-evals/SKILL.md` (thin wrapper around `evals/run_evals.py`).
- **MCP**: Open-Meteo MCP to confirm the climate API's ET0 variables before coding; Playwright MCP for the UI click-through and deck screenshots.
- **Claude Code and Codex**: handoff protocol (`AGENTS.md`, `docs/HANDOFF.md`, usage guard), Codex `/review` of Claude Code's diffs and what it found.
