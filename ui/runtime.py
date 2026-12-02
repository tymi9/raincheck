"""Factories the app uses for the paid client and the data services. Tests replace
them with the scripted client and fake services (no API, no network).

`save_run` keeps a live run on disk when `RAINCHECK_SAVE_RUNS` names a folder (local
checks only; off by default and on the deployed app): the trace and the year-by-year
series, so the numbers on screen can be compared with the calculator JSON.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from agent.tools import Services, live_services
from core import budget

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def make_client() -> Any:
    return budget.make_client()


def make_services(client: Any) -> Services:
    return live_services(search_client=client)


def save_run(state: Any, run_id: str) -> Path | None:
    """Write `<RAINCHECK_SAVE_RUNS>/live_<run_id>.json` (overwritten at every step of the
    same run). Never raises: a failed save must not stop the analysis."""
    folder = budget.setting("RAINCHECK_SAVE_RUNS")
    if not folder or state is None:
        return None
    try:
        out = Path(folder) if Path(folder).is_absolute() else PROJECT_ROOT / folder
        out.mkdir(parents=True, exist_ok=True)
        calc_full = getattr(getattr(state, "ctx", None), "calc_full", None) or {}
        path = out / f"live_{run_id}.json"
        path.write_text(json.dumps({"run_id": run_id, "trace": state.trace, "series": calc_full.get("series")},
                                   ensure_ascii=False, indent=1, default=str) + "\n")
        return path
    except Exception as e:  # pragma: no cover - disk errors only
        print(f"save_run failed: {type(e).__name__}: {e}", file=sys.stderr)
        return None
