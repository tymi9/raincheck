# Agent log

Which agent did what, what broke and how it was fixed. Feeds report section 4 (use of coding agents) and the "iteration and fix" criterion. One entry per block; real bugs get symptom / how found / fix.

## Day 1, Block 1: Setup (Claude Code, Opus 5.5)

**Asked**: read SPEC.md, plan Day 1 and Day 2 in plan mode (files, functions, tests), respect the Fixed list, propose improvements to Flexible items; after approval save the plan, write AGENTS.md and CLAUDE.md, build `core/budget.py`, then start Block 2.

**Plan mode**: Claude Code read SPEC.md, the handoff kit and the Claude API reference (pricing, Haiku 5.5 and Sonnet 5.5 behaviour, web search tool versions), asked two questions (who covers the four columns: Claude Code builds all; commits: one branch per day), then proposed 14 changes to Flexible items. All approved. The full list is in `docs/plan.md`; SPEC.md is updated as each one is built.

Design findings during planning that changed the spec:
- Server-side web search returns results inside the same API call, so the app could not wrap them in `<untrusted>` tags, cap them in code or swap one for eval case 12. Fix: a quarantined search sub-call whose structured output reaches the main agent wrapped in `<untrusted>`.
- The calculator would have received numbers from the model. Fix: it takes only an approved `assumptions_id` and reads inputs from server-side run state.
- Streamlit Cloud's `usage_log.csv` is ephemeral and can't see local spend, so a public demo link could spend the shared $10 unseen. Fix: passcode gate and a separate small cap for the deployed app.
- "Unverified default" escalation would have escalated every Spanish case. Fix: price status labels, escalate only on `default_unverified`.
