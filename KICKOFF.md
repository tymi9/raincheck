Paste this into Claude Code in plan mode:

Read SPEC.md. We have two days and a $10 API budget, so favour a working, tested MVP over polish.
Use plan mode: produce a plan following the Day 1 and Day 2 blocks in section 12, with files, functions and tests for each. Respect the Fixed list in section 0 and propose improvements to anything Flexible before building it.
The handoff kit (.claude/settings.json, .claude/statusline.py, .claude/hooks/, docs/HANDOFF.md) is already installed: keep it and do not modify it unless asked.
The API key is in .env as RAINCHECK_ANTHROPIC_KEY; load it with python-dotenv and pass it explicitly to the Anthropic client. Never read or print .env.
After I approve the plan: save it to docs/plan.md as a checklist, create AGENTS.md with the shared rules and review guidelines from section 13, and CLAUDE.md that imports it with @AGENTS.md plus the Claude Code specifics. Build core/budget.py first (cap from BUDGET_CAP_USD, log columns as in section 8), then start Day 1 block 2. Update docs/HANDOFF.md after every completed task and docs/agent-log.md after each block: what we asked, which agent, what broke, how we fixed it.
