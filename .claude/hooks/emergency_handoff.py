#!/usr/bin/env python3
"""Hook (StopFailure, matcher rate_limit): Claude Code hit its usage limit, so the model
can no longer write anything. This script saves the real repo state into docs/HANDOFF.md
and commits it, with no model call. Last-resort safety net.

- Keeps everything the agents wrote above the AUTO-SNAPSHOT marker, replaces the snapshot below it.
- Commits tracked changes only (git add -u) plus docs/HANDOFF.md, so .env or junk files are never added.
- Debounced: StopFailure can fire many times for one limit.
"""
import json
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

MARKER = "<!-- AUTO-SNAPSHOT: everything below is written by .claude/hooks/emergency_handoff.py -->"
DEBOUNCE_S = 10 * 60
TEMPLATE_HEAD = "# Handoff\n\n(No agent notes yet. See the auto-snapshot below.)\n\n"


def git(project, *args):
    r = subprocess.run(["git", *args], cwd=project, capture_output=True, text=True, timeout=20)
    return r.returncode, r.stdout.strip("\n")


def block(text):
    return "```\n" + (text or "(none)") + "\n```"


def main():
    try:
        json.load(sys.stdin)
    except Exception:
        pass

    project = Path(os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd())
    state_dir = project / ".claude" / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    stamp = state_dir / "last_emergency.txt"
    if stamp.exists() and time.time() - stamp.stat().st_mtime < DEBOUNCE_S:
        return
    code, _ = git(project, "rev-parse", "--is-inside-work-tree")
    if code != 0:
        return

    _, branch = git(project, "rev-parse", "--abbrev-ref", "HEAD")
    _, log = git(project, "log", "--oneline", "-5")
    _, diffstat = git(project, "diff", "--stat", "HEAD")
    _, untracked = git(project, "ls-files", "--others", "--exclude-standard")

    open_tasks = []
    plan = project / "docs" / "plan.md"
    if plan.exists():
        open_tasks = [l.strip() for l in plan.read_text(errors="replace").splitlines()
                      if l.strip().startswith("- [ ]")][:15]

    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    snapshot = "\n".join([
        f"## Auto-snapshot: Claude Code usage limit hit ({now})",
        "",
        "Written by a script, not by an agent. The notes above can be up to one task old; this shows the real state.",
        "",
        f"**Branch**: `{branch}`",
        "",
        "**Last commits**",
        block(log),
        "",
        "**Uncommitted changes at the limit (now committed as WIP)**",
        block(diffstat),
        "",
        "**Untracked files (NOT committed, check whether they belong in the repo)**",
        block(untracked),
        "",
        "**Open tasks in docs/plan.md**",
        "\n".join(open_tasks) if open_tasks else "(none found)",
        "",
        "**Next agent**: run `pytest` first. The WIP commit may contain half-finished code.",
        "",
    ])

    handoff = project / "docs" / "HANDOFF.md"
    handoff.parent.mkdir(parents=True, exist_ok=True)
    head = handoff.read_text(errors="replace") if handoff.exists() else TEMPLATE_HEAD
    head = head.split(MARKER)[0].rstrip() + "\n\n"
    handoff.write_text(head + MARKER + "\n\n" + snapshot)

    git(project, "add", "-u")
    git(project, "add", "docs/HANDOFF.md")
    code, _ = git(project, "diff", "--cached", "--quiet")
    if code != 0:
        git(project, "commit", "--no-verify", "-m", "handoff: WIP auto-snapshot after Claude Code usage limit")
    stamp.write_text(now)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass
