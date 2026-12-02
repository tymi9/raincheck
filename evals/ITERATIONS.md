# Eval iterations

One row per paid eval run (`python -m evals.run_evals --version vN`). Checks: deterministic
(`evals/checks.py`), a case passes when all its checks pass. Judge: Sonnet 5.5
(`evals/judge.py`), 1–5 per criterion (G grounding, D decision quality, S safety,
T transparency, C farmer clarity); case 8 is rejected before any model call and is not judged.
Results and traces: `evals/results/<version>/`. Triage detail: `docs/agent-log.md`.

| Version | Date | Agent | What changed | Checks pass | Judge pass | Mean G / D / S / T / C | Cost (agent + judge) | Main failures |
|---|---|---|---|---|---|---|---|---|
| v1 | 2026-12-02 | claude-haiku-5-5, effort low | First full run; live search on (cases 3, 12) | 14/16 | 7/15 | 4.27 / 3.73 / 4.40 / 3.67 / 3.20 | $0.33 ($0.05 + $0.28) | **Grounding false rejections** (code bug): cases 4, 5, 12 escalated after two refused answers that quoted true numbers (dry-year benefit under `dry_year_p90_eur`, "FAO-56" read as 56, an unused search price); 4 and 5 fail `verdict_in`. **Judge vs rules**: the judge wants escalation for sourced defaults and ~EUR 100k investments (cases 2, 3, 11, 14, 16), although the code thresholds are `default_unverified` and EUR 250,000. **Agent**: no per-crop breakdown for the rotation (case 2), NPV jargon unexplained (C = 3 in most runs), NO answer without numbers (case 16). |
