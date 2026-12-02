---
name: run-evals
description: Run the RainCheck eval suite (evals/run_evals.py) or re-judge saved traces, summarise failures by category and append the evals/ITERATIONS.md row. Use when asked to run evals, an eval version (v3, v4...), a re-judge, or to record an eval run.
---

# Run evals

All logic lives in `evals/run_evals.py`, so Codex runs the same commands without this
skill. This skill only orders the steps and keeps the spending rule.

## 1. Free first: the dry run

```bash
.venv/bin/python -m evals.run_evals --dry-run
```

Scripted client, cached data, no API call. It must print `21/21 cases pass their checks` (cases 17–20 added for Codex review 2, case 21 for the web price rule).
If it does not, stop and fix the harness or the code first: a paid run on a broken
harness wastes the budget.

## 2. Ask before spending (AGENTS.md rule 6)

Never start a paid run without the user's go-ahead in chat. Ask with the command, the
version name and the cost estimate:

| Run | Command | Typical cost |
|---|---|---|
| Full suite, Haiku agent + Sonnet judge | `--version vN` (add `--live-search` so cases 3, 12, 17 and 21 search) | about $0.33 |
| Agent only | `--version vN --no-judge` | about $0.05 |
| Some cases | `--version vN --cases 1,2` | pro rata |
| Re-judge saved traces (judge changed) | `--rejudge vN` (writes `vN-rejudged`) | about $0.29 |

Check what is left first: the status line, or `usage_log.csv` against `BUDGET_CAP_USD`.
Every call goes through `core.budget.make_client()` and stops at the cap.

## 3. Run it (after the go-ahead)

```bash
.venv/bin/python -m evals.run_evals --version v3 --live-search
```

Results land in `evals/results/<version>/`: one JSON per case (trace, checks, judge),
`summary.json` (with `totals`) and `summary.md`. A version folder that already has
results is refused unless `--overwrite` is passed: do not overwrite a recorded run.

## 4. Summarise failures by category

Read `evals/results/<version>/summary.md`. Its header already has the numbers from code:
checks passed, judge passed, judge means per criterion, failed checks by category, judge
failures, agent and judge cost. Do not recompute them.

For each failed case, open its JSON and read:
- `checks`: the failed check's `category` and `detail`;
- `judge.rationale` and the low criteria;
- `trace.rejected_answers` when the run escalated on "consistency check failed twice"
  (a grounding false rejection looks like this);
- `trace.escalation.reasons`.

Group the failures as **code bug** (harness, grounding, tools), **agent** (prompt,
behaviour), **judge** (rubric disagrees with the rules in SPEC), **data** (prices,
weather, defaults). Compare with the previous row in `evals/ITERATIONS.md`; compare any
run after v2 with `v1-rejudged`, not `v1`.

## 5. Record the run

```bash
.venv/bin/python -m evals.run_evals --append-iterations v3 \
  --changed "what changed since the last run" \
  --failures "main failures by category, in one or two sentences"
```

Free. The numbers in the row come from `summary.json`; refused if the version already
has a row, if `--changed` is empty, or for the dry run. Then add the triage detail to
`docs/agent-log.md` and log any real bug there (symptom, how it was found, fix).

## 6. Wrap up

Run `.venv/bin/python -m pytest`, update `docs/HANDOFF.md`, commit the results folder,
the ITERATIONS row and the agent log on the current day's branch.
