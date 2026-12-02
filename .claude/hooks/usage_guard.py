#!/usr/bin/env python3
"""Hook (UserPromptSubmit and PostToolUse): when Claude Code usage crosses a threshold,
inject an instruction telling Claude to write docs/HANDOFF.md and commit.

Fires once per level per usage window:
  warn (default 85%): finish the current step, then hand off
  stop (default 95%): hand off immediately
Reads .claude/state/usage.json, written by .claude/statusline.py.
"""
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path

WARN_AT = float(os.environ.get("RAINCHECK_HANDOFF_AT", "85"))
STOP_AT = float(os.environ.get("RAINCHECK_HANDOFF_STOP_AT", "95"))
STALE_AFTER_S = 30 * 60
NAMES = {"five_hour": "5-hour", "seven_day": "weekly"}


def main():
    event = sys.argv[1] if len(sys.argv) > 1 else "PostToolUse"
    try:
        json.load(sys.stdin)
    except Exception:
        pass

    project = Path(os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd())
    state_dir = project / ".claude" / "state"
    try:
        usage = json.loads((state_dir / "usage.json").read_text())
    except Exception:
        return
    if time.time() - usage.get("updated_at", 0) > STALE_AFTER_S:
        return
    windows = usage.get("windows") or {}
    if not windows:
        return

    name, w = max(windows.items(), key=lambda kv: kv[1].get("used_percentage", 0))
    pct = float(w.get("used_percentage", 0))
    if pct < WARN_AT:
        return
    level = "stop" if pct >= STOP_AT else "warn"

    fired_file = state_dir / "handoff_fired.json"
    try:
        fired = json.loads(fired_file.read_text())
    except Exception:
        fired = {}
    key = f"{name}:{w.get('resets_at')}:{level}"
    if key in fired:
        return
    fired[key] = time.time()
    try:
        fired_file.write_text(json.dumps(fired))
    except OSError:
        pass

    resets = w.get("resets_at")
    when = ""
    if isinstance(resets, (int, float)):
        when = f" (resets {datetime.fromtimestamp(resets).strftime('%a %H:%M')})"
    label = NAMES.get(name, name)

    if level == "warn":
        msg = (
            f"USAGE GUARD: Claude Code {label} usage is at {pct:.0f}%{when}. "
            "Finish only the step you are on, then do the handoff from AGENTS.md: update docs/HANDOFF.md "
            "(done, in progress, next 3 steps, known bugs, commands to run), run pytest, and commit with a "
            "message starting 'handoff:'. Do not start new tasks after that. Tell the user the handoff is "
            "ready so they can continue in Codex."
        )
    else:
        msg = (
            f"USAGE GUARD: Claude Code {label} usage is at {pct:.0f}%{when}. Stop now. "
            "Write a short docs/HANDOFF.md immediately and commit with a message starting 'handoff:'. "
            "No other work."
        )

    print(json.dumps({"hookSpecificOutput": {"hookEventName": event, "additionalContext": msg}}))


if __name__ == "__main__":
    main()
