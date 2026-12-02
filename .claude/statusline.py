#!/usr/bin/env python3
"""Status line: shows Claude Code usage and the app's API spend, and saves usage
to .claude/state/usage.json so the usage guard hook can read it.

Hooks do not receive rate-limit data; only the status line does. That is why this
script is the sensor and .claude/hooks/usage_guard.py is the alarm.
"""
import csv
import json
import os
import sys
import time
from pathlib import Path

WARN_AT = float(os.environ.get("RAINCHECK_HANDOFF_AT", "85"))
API_BUDGET = float(os.environ.get("RAINCHECK_API_BUDGET", "10"))
LABELS = {"five_hour": "5h", "seven_day": "7d"}


def api_spend(project: Path):
    """Sum cost_usd from usage_log.csv written by core/budget.py (this machine only)."""
    log = project / "usage_log.csv"
    if not log.exists():
        return None
    total = 0.0
    try:
        with log.open(newline="") as f:
            for row in csv.DictReader(f):
                try:
                    total += float(row.get("cost_usd") or 0)
                except ValueError:
                    pass
    except OSError:
        return None
    return total


def main():
    try:
        data = json.load(sys.stdin)
    except Exception:
        print("RainCheck")
        return

    ws = data.get("workspace") or {}
    project = Path(ws.get("project_dir") or ws.get("current_dir") or data.get("cwd") or os.getcwd())

    windows = {}
    for name in LABELS:
        w = (data.get("rate_limits") or {}).get(name) or {}
        pct = w.get("used_percentage")
        if isinstance(pct, (int, float)):
            windows[name] = {"used_percentage": float(pct), "resets_at": w.get("resets_at")}

    if windows:
        try:
            state_dir = project / ".claude" / "state"
            state_dir.mkdir(parents=True, exist_ok=True)
            tmp = state_dir / "usage.json.tmp"
            tmp.write_text(json.dumps({"updated_at": time.time(), "windows": windows}))
            os.replace(tmp, state_dir / "usage.json")
        except OSError:
            pass

    parts = ["RainCheck"]
    model = (data.get("model") or {}).get("display_name")
    if model:
        parts.append(model)
    worst = 0.0
    for name, w in windows.items():
        worst = max(worst, w["used_percentage"])
        parts.append(f"{LABELS[name]} {w['used_percentage']:.0f}%")
    ctx = (data.get("context_window") or {}).get("used_percentage")
    if isinstance(ctx, (int, float)):
        parts.append(f"ctx {ctx:.0f}%")
    spent = api_spend(project)
    if spent is not None:
        parts.append(f"API ${spent:.2f}/${API_BUDGET:.0f}")

    line = " | ".join(parts)
    if worst >= WARN_AT:
        line = f"\033[1;31m{line} | HANDOFF NOW\033[0m"
    elif worst >= WARN_AT - 15:
        line = f"\033[33m{line}\033[0m"
    print(line)


if __name__ == "__main__":
    main()
