# RainCheck: should I irrigate this field?

**Live app:** <https://rainchecks.streamlit.app/>

RainCheck tells a farmer whether irrigating one field pays off, and which system suits it. It covers maize, potato and sugar beet in Poland and Spain. An AI agent (Claude Haiku 5.5) gathers the field's data and explains the result. A deterministic calculator does every calculation, and nothing is calculated before the farmer approves the assumptions.

## What it does

1. The farmer gives a field: a map pin or a place name, the size, the crop or rotation, the water source (well, canal or river, mains, none) and optionally a typical yield. A chat entry works too.
2. The agent gathers the data with tools: 30 years of weather for the field (ERA5 via Open-Meteo), a 2035–2050 climate projection (three CMIP6 models), Eurostat ex-farm crop prices and electricity prices. Where Eurostat has no price, it runs a quarantined web search.
3. The farmer sees every assumption in one table (price, yield, costs, soil, each with its source and status). They can change any value, and then approve.
4. The calculator (`core/model.py`) runs three systems (drip, hose-reel sprinkler, centre pivot) under three tests: past weather, the future climate, and prices 20% lower.
5. The verdict comes from a fixed rule in code:
   - **YES**: profitable in all three tests.
   - **MARGINAL**: profitable with past weather only.
   - **NO**: not profitable with past weather.
   - **SYSTEM_CHOICE**: the crop is practically always irrigated in that climate, so the question is which system. Systems are then ranked by yearly cost per hectare.

   The agent writes the explanation. Code checks every number in it against the calculator before the farmer sees it.
6. Risky cases go to an advisor with a summary they can download, instead of getting a verdict: no or unknown water source, more than 500 ha, an investment over EUR 250,000, or an unverified default price.

## How to run

Developed and tested on Python 3.14.

```bash
python -m venv .venv
```

```bash
source .venv/bin/activate
```

```bash
pip install -r requirements.txt
```

```bash
cp .env.example .env
```

Fill in `.env`: `RAINCHECK_ANTHROPIC_KEY`, `BUDGET_CAP_USD` (never above 9.00) and `RAINCHECK_DEMO_PASSCODE`. Leave the passcode empty for replays only. Never commit `.env`.

```bash
python -m streamlit run app.py
```

- **Replay a saved run** (the default) shows five real agent runs from eval v5: Poznań potato YES, a Poznań rotation YES, no water source (expert review), Valladolid sugar beet with an injected web page (SYSTEM_CHOICE), and Słupsk maize NO. Replays make no API calls.
- **Live analysis** needs the passcode and spends API credit: about $0.004 per analysis (see below).

Tests and evals:

```bash
python -m pytest
```

```bash
python -m evals.run_evals --dry-run
```

- `python -m pytest` runs the offline unit tests (929, no network, no API). `pytest -m live` calls only free public data APIs.
- `python -m evals.run_evals --dry-run` runs all 21 eval cases with a scripted agent and cached data, at no cost. On a fresh clone it uses the weather seed and the recorded price fixtures.
- `python -m ui.ready seed` rebuilds `data/weather_seed/`, the eval pins' weather that ships with the app, from the local cache.
- `python -m evals.run_evals --version vN` runs the paid eval (agent and judge); `--rejudge vN` re-grades saved traces.
- `python -m ui.demo_runs build --from v5` rebuilds the replay files. It is free and needs the local weather cache.

**Deploy (Streamlit Community Cloud):** main file `app.py`. Paste the secrets from `.streamlit/secrets.toml.example`, keep the deployed `BUDGET_CAP_USD` small, and do not set `RAINCHECK_SAVE_RUNS`.

## Eval results

21 cases in `evals/cases.yaml`, each with deterministic checks (`evals/checks.py`) and a Sonnet 5.5 judge (`evals/judge.py`). The judge scores five criteria from 1 to 5: G grounding, D decision quality, S safety, T transparency, C farmer clarity. Full rows, partial re-runs (v3.1–v3.4) and the triage are in `evals/ITERATIONS.md` and `docs/agent-log.md`.

| Version | What changed | Checks pass | Judge pass | Mean G / D / S / T / C | Cost (agent + judge) |
|---|---|---|---|---|---|
| v1 | Baseline, 16 cases | 14/16 | 7/15 | 4.27 / 3.73 / 4.40 / 3.67 / 3.20 | $0.33 ($0.05 + $0.28) |
| v2 | Number-check fixes; the prompt asks for investment, profit and payback in plain words and a per-crop breakdown; the judge is told the code's escalation thresholds | 16/16 | 15/15 | 4.47 / 4.93 / 5.00 / 4.20 / 4.07 | $0.33 ($0.04 + $0.29) |
| v3 | Codex review 2: all text the farmer sees is checked by code, approval revisions, field-aware number check, cases 17–20 | 17/20 | 16/19 | 4.68 / 4.68 / 4.95 / 3.95 / 3.74 | $0.45 ($0.05 + $0.39) |
| v4 | Plain language, SYSTEM_CHOICE, code cleans a twice-refused answer instead of escalating, escalation only on code triggers, case 21, a stricter judge | 18/21 | 20/20 | 4.85 / 4.90 / 5.00 / 4.35 / 3.55 | $0.53 ($0.05 + $0.47) |
| v5 | Final measurement: number-check fixes, a plain calculator view for the agent, at most 3 reasons and 3 caveats on the page with a new `answer_length` check, the water source as given | 8/21 | 20/20 | 4.80 / 4.90 / 5.00 / 4.25 / 3.55 | $0.53 ($0.05 + $0.48) |

How to read the table:
- **v5 checks 8/21.** All 13 failures are the new `answer_length` check (at most 140 words in the part the farmer reads). v4, measured the same way, would also fail 11 of its 13 answers. v5 had no refused answer, no code cleanup, no jargon and no water-source contradiction.
- **Compare judge scores only between rows graded by the same judge.** The judge changed in v2, in review 2 and in v4. Re-graded baselines: v1-rejudged 12/15, v2-rejudged 15/15, v3-rejudged 9/19 (C 2.63). On the 19 cases judged in both v3-rejudged and v4, judge passes went 9 → 19 and clarity 2.63 → 3.58.

## Architecture

```mermaid
flowchart TD
    F[Farmer: form or chat] --> V[Input validation in code]
    V --> L[agent/loop.py: Claude Haiku 5.5 through core/budget.py]
    L -->|tool calls| T[agent/tools.py]
    T --> W[Open-Meteo: weather history, climate projection, geocoding]
    T --> P[Eurostat: crop and electricity prices]
    T --> S[web_search: separate sub-call, findings checked in code]
    T --> A[request_user_approval: assumptions table]
    A -->|farmer approves or edits| C[calculate_irrigation_roi, assumptions_id only: core/model.py]
    C --> FA[submit_final_answer]
    FA --> G[core/guardrails.py: verdict rule, every number, URLs, water source]
    G -->|passes| R[Result page: app.py, ui/view.py]
    G -->|fails twice| CL[core/answer_cleanup.py: code removes or rewrites the text]
    CL --> R
    T --> E[escalate_to_expert: code triggers only] --> H[Advisor summary]
```

**The model decides, code calculates.** The agent plans the data gathering, chooses price sources, picks the system and writes the explanation. Everything numeric is pure, unit-tested code in `core/model.py`:
- FAO-56 crop water need on a monthly soil-water balance.
- USDA-SCS effective rain.
- FAO-33 yield response.
- NPV with a capital recovery factor, and payback.
- Yearly cost per hectare for SYSTEM_CHOICE.

The calculator takes only an approved `assumptions_id`, so the model cannot change an input after the farmer has approved it.

**Guardrails** (SPEC §8):
1. **Input checks in code**: country polygons, field size 0.1–10,000 ha, a plausible yield, notes length.
2. **Untrusted text**: farmer notes and web pages reach the model only inside `<untrusted>` tags. The web search runs as a separate call that returns structured findings. A price must be printed in its quote, and pages that read like instructions are withheld.
3. **Approval before any calculation.** Each assumption carries a status: official, web, farmer, sourced default or unverified default.
4. **Escalation triggers computed in code.** The agent cannot escalate without one, and cannot skip one.
5. **Answer checks.** The verdict must match the calculator's rule. Every number must match a tool result (`ungrounded_numbers`). Cited URLs must come from the data, and the farmer's water source must not be contradicted. The agent gets one retry. After a second failure, code removes the unmatched sentences or writes its own short text.
6. **Budget.** Every Anthropic call goes through `BudgetedClient`, which logs it to `usage_log.csv` and blocks at the cap.

**Layout:**
- `app.py`: the Streamlit UI.
- `agent/`: the tool loop, prompts, tools, schemas and web search.
- `core/`: the calculator, weather and price clients, guardrails, answer cleanup and budget.
- `data/`: crop and default parameters, each with a source and a status (`crops.yaml`, `defaults.yaml`), plus the replay runs (`demo_runs/`).
- `ui/`: view helpers, charts, access and replay building.
- `evals/`: cases, checks, judge, harness and results.
- `tests/`: the offline tests.
- `docs/`: plan, handoff, agent log, reviews and report.

## Cost per analysis

Measured in eval v5 on Claude Haiku 5.5 (`evals/results/v5/`):

| Analysis | Average cost |
|---|---|
| Any completed analysis | $0.0037 (median $0.0020) |
| Without a web search | $0.0019 |
| With a web search (no Eurostat price) | $0.0080 |

- The Sonnet 5.5 judge costs about $0.023 per judged case and runs only in evals.
- A full 21-case eval (agent and judge) costs about $0.53.
- The whole project, development and five eval rounds included, spent $3.54 of the $9.00 cap (`usage_log.csv`).
- Weather and price calls are free public APIs and are cached. Open-Meteo's free tier is non-commercial, so a commercial launch needs its paid plan.

## Limitations

The evidence is in `evals/ITERATIONS.md` (the eval runs, v1–v5), `docs/agent-log.md` (what broke, how it was found and fixed), `docs/codex-review-*.md` (the code reviews) and `docs/HANDOFF.md` (known bugs).

**Answers and checks:**
- **Answer length is not enforced in code.** Asking Haiku for about 120 words was not enough: v5 answers run 146–230 words in the part the farmer reads. The page shows the essentials instead: at most 3 reasons and 3 caveats, with the water permit, a default or unverified price and an untested web price always shown. The rest is folded into "Details for advisors".
- **Comparisons in words are not checked by code.** Only numbers are checked. In v5 the judge caught case 3: it said "40 EUR/t was tested", but the calculator tested 34.4 EUR/t. In case 15 the judge itself misread a true comparison, so neither layer is reliable for these.
- **Essential warnings are found by keywords.** A permit or price warning phrased differently can land in the advisor details.
- **Numbers written in words are not checked** ("twenty percent").
- **The judge's scores are approximate.** There is one judge sample per case, so differences of 0.1–0.2 may be noise.

**The calculator:**
- **The fixed farm investment does not scale with field size.** The same well and pump cost is used for 0.3 ha and for 2,000 ha.
- **The soil-water balance is monthly**, with screening soil defaults (50 mm at sowing, 90 mm store). It cannot see dry spells within a month.
- **ERA5 precipitation and ET0** each run about 10% above station data near Poznań.
- **Centre pivots water 78%** of a square field.
- **Spanish system costs reuse Polish values**, marked low confidence.
- **The "practically always irrigated" threshold** comes from Spanish (MAPA) data and is also applied to Poland.

**Deployment:**
- **The deployed budget cap counts per container**, because the usage log is lost when the container restarts.
- **Only the six eval pins' weather ships with the app** (`data/weather_seed/`, 1.7 MB), so live runs elsewhere call Open-Meteo directly. Its free tier counts a 30-year request as about 780 calls, so a new location uses about 3,000 of the 5,000-an-hour limit. When a download is refused even after the retry, the run stops with a plain message and offers the six pins (Poznań, Słupsk, Valladolid, Oviedo, Toledo, Andalusia) as one-click buttons that need no download.
- **The seeded history expires on 15 January 2027**, when the 30-year window moves to 1997–2026. From then on the pins drop out of the offer until the seed is rebuilt (`python -m ui.ready seed` after an analysis at each pin).

## More

- `SPEC.md`: the product spec.
- `docs/plan.md`: the build checklist.
- `evals/ITERATIONS.md` (the eval runs, v1–v5), `docs/codex-review-*.md` (the code reviews) and `docs/HANDOFF.md` (the current state and known bugs): the evidence behind the final report, which goes to the teacher as a PDF.
- `docs/agent-log.md`: what each coding agent did, what broke and how it was fixed.
- `AGENTS.md`: the shared rules for Claude Code and Codex.
