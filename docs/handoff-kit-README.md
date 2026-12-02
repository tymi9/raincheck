# Handoff kit: automatic Claude Code to Codex handoff

Copy `.claude/` and `docs/HANDOFF.md` into the repo root. Requires Python 3 and git. On Windows, replace `python3` with `python` in `.claude/settings.json`.

Add to `.gitignore`:

```
.claude/state/
```

## What it does

| Level | Trigger | What happens |
|---|---|---|
| Always | Every completed task (rule in AGENTS.md) | The agent updates `docs/HANDOFF.md` and commits, so the handoff is never more than one task old |
| Visible | Every response | Status line shows `5h 42% \| 7d 18% \| API $1.42/$10`; yellow from 70%, red with HANDOFF NOW from 85% |
| Warn | Usage at 85% | Claude is told to finish the current step, update HANDOFF.md, run pytest, commit `handoff: ...` and stop starting new work |
| Stop | Usage at 95% | Claude is told to write HANDOFF.md and commit immediately |
| Safety net | Usage limit actually hit | A script (no model needed) writes the real repo state into HANDOFF.md and commits tracked changes as WIP. Never adds untracked files, so `.env` is safe |
| Resume | Any new Claude Code session | HANDOFF.md is loaded into context automatically |

Thresholds: set `RAINCHECK_HANDOFF_AT` and `RAINCHECK_HANDOFF_STOP_AT` (percent) before launching Claude Code.

## Notes

- Usage data only reaches the status line, and only for Pro, Max and Ultra subscribers after the first response in a session. The status line saves it to `.claude/state/usage.json`; the hooks read it from there.
- Launch Claude Code from the repo root.
- Codex has no equivalent automation here: the AGENTS.md rule (update HANDOFF.md after every task) covers it. When Codex runs low, ask it to write the handoff.
- Test it without burning usage: `echo '{"workspace":{"project_dir":"'$PWD'"},"rate_limits":{"five_hour":{"used_percentage":90}}}' | python3 .claude/statusline.py`, then send any prompt in Claude Code and the warning appears. Delete `.claude/state/` afterwards.
