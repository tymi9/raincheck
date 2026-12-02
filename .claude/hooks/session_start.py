#!/usr/bin/env python3
"""Hook (SessionStart): give Claude the current docs/HANDOFF.md so a new session,
for example after a usage reset, continues where the last agent stopped."""
import os
import sys
from pathlib import Path

MAX_CHARS = 6000


def main():
    try:
        sys.stdin.read()
    except Exception:
        pass
    project = Path(os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd())
    handoff = project / "docs" / "HANDOFF.md"
    if not handoff.exists():
        return
    text = handoff.read_text(errors="replace").strip()
    if not text:
        return
    if len(text) > MAX_CHARS:
        text = text[:MAX_CHARS] + "\n[truncated, read docs/HANDOFF.md for the rest]"
    print(
        "Current handoff from docs/HANDOFF.md, written by the last agent (Claude Code or Codex). "
        "Before new work: read it, run pytest, then continue with 'Next 3 steps' unless the user "
        "asks for something else.\n\n" + text
    )


if __name__ == "__main__":
    main()
