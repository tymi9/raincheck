# AGENTS.md: shared rules for Claude Code and Codex

RainCheck: a Streamlit app where an AI agent tells a farmer whether irrigation pays off on one field (maize, potato, sugar beet; Poland and Spain). Read `SPEC.md` for the product, `docs/plan.md` for the build checklist and `docs/HANDOFF.md` for the current state before starting work.

## Shared rules

1. **No arithmetic in prompts.** Every number shown to the user comes from `core/model.py` (via the calculator tool). The model writes the narrative only.
2. **Every default needs a source.** Each value in `data/crops.yaml` and `data/defaults.yaml` has a `source` (and a `status`). No unsourced numbers.
3. **Run `pytest` before calling anything done.** Unit tests never call the Anthropic API or the network: use the fake client and recorded fixtures. Network smoke tests are marked `live` and run only with `pytest -m live`.
4. **Default model is `claude-haiku-5-5`.** Sonnet (`claude-sonnet-5-5`) only for the eval judge and the v4 comparison.
5. **Nothing may bypass `core/budget.py`.** Every Anthropic call goes through `BudgetedClient` from `core.budget.make_client()`, which logs to `usage_log.csv` and blocks at the cap (`BUDGET_CAP_USD`, never above $9.00).
6. **Ask before spending.** Never run the eval suite, the live app or any other paid API call without the user's go-ahead: it spends the shared $10.
7. **Secrets.** The key is `RAINCHECK_ANTHROPIC_KEY` in `.env`, loaded with `python-dotenv` and passed explicitly to `Anthropic(api_key=...)`. Never read, print or commit `.env`. Never put a key in code.
8. **After every completed task**: update `docs/HANDOFF.md` (done, in progress, next 3 steps, known bugs, commands) and commit.
9. **USAGE GUARD**: when a "USAGE GUARD" message appears, finish only the current step, update `docs/HANDOFF.md`, run `pytest`, commit with a message starting `handoff:` and start nothing new.
10. **After each block**: update `docs/agent-log.md` (what was asked, which agent did the work, what broke, how it was fixed).
11. **Branches**: Day 1 work on `day1`, Day 2 on `day2`; merge to `main` only when the user says. Only one agent edits a branch at a time. Commit after every working step.
12. **Spec changes**: changing anything Flexible in `SPEC.md` means updating `SPEC.md` and logging what changed and why in `docs/agent-log.md`. The Fixed list in SPEC section 0 changes only if the whole team agrees.
13. **Handoff kit**: `.claude/settings.json`, `.claude/statusline.py`, `.claude/hooks/` and the template parts of `docs/HANDOFF.md` are not modified unless the user asks.

## Handoff

"Do the handoff" means: update `docs/HANDOFF.md`, run `pytest`, commit with a message starting `handoff:`. The next agent starts with: read `AGENTS.md`, `SPEC.md` and `docs/HANDOFF.md`, run `pytest`, continue with the next step.

## Commands

- `source .venv/bin/activate` then `pip install -r requirements.txt`
- `pytest` (free, offline)
- `pytest -m live` (free public data APIs, no Anthropic calls)
- `streamlit run app.py` (spends API budget: ask the user first)
- `python evals/run_evals.py` (spends API budget: ask the user first)

## Layout

`app.py` UI · `agent/` tool loop, prompts, tools · `core/` maths, data clients, guardrails, budget · `data/` crop and default parameters with sources · `evals/` cases, harness, judge, results · `tests/` unit tests · `docs/` plan, handoff, agent log.

## Review guidelines

When reviewing a diff, flag:
- Any number shown to the user that does not come from the calculator (`core/model.py` output via the calculator tool), including numbers in the agent's narrative.
- Any code path that skips the approval step (calculator running without an approved `assumptions_id`) or skips `core/budget.py` (a direct `Anthropic(...)` client or `messages.create` outside `BudgetedClient`).
- Any secret in code, config, logs, tests or fixtures.
- Any untrusted text (farmer notes, web search results, fetched pages) passed to the model without `<untrusted>` tags.
