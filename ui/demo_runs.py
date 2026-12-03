"""Saved runs for the app's Replay mode (plan Block 4): no API call, free for anyone.

    python -m ui.demo_runs build --from v5 --cases 1,2,7,12,16

Takes real agent runs from `evals/results/<version>/`. The traces hold the calculator
summary but not the year-by-year series the chart needs, so the builder recomputes
it offline: it replays the run's own weather tool calls on the local cache
(`data/cache/`, filled when the run was made), feeds the approved assumptions to the
calculator (with the run's saved web findings, never a new search) and writes the file
**only if the recomputed calculator summary equals the saved one**. The chart then shows exactly the run the trace describes.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from agent import loop, tools
from agent.tools import RunContext, Services
from core import guardrails

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEMO_DIR = PROJECT_ROOT / "data" / "demo_runs"
RESULTS_DIR = PROJECT_ROOT / "evals" / "results"
DEFAULT_CASES = "1,2,7,12,16"
WEATHER_TOOLS = ("geocode_location", "get_weather_history", "get_climate_projection")


def _roundtrip(obj: Any) -> Any:
    return json.loads(json.dumps(obj, default=str))


def rebuild_series(trace: dict, services: Services | None = None) -> dict | None:
    """The year-by-year series behind `trace["calculator"]`, or None when the run did
    not calculate. Raises ValueError when the recomputed result is not the saved one."""
    saved_calc = trace.get("calculator")
    if not saved_calc:
        return None
    if services is None:
        from evals.run_evals import DRY_RUN_TODAY, offline_fetch
        services = tools.live_services(fetch=offline_fetch, today=DRY_RUN_TODAY)
    v = guardrails.validate_inputs(trace["input"])
    if not v["ok"]:
        raise ValueError(f"{trace.get('case_id')}: saved input no longer validates: {v['message']}")
    clean = v["clean"]
    fresh = loop.new_trace(trace["input"], case_id=trace.get("case_id"))
    ctx = RunContext(form=clean, services=services, trace=fresh, country=v["country"], lat=clean.get("lat"),
                     lon=clean.get("lon"))
    for call in trace["tool_calls"]:
        if call["name"] in WEATHER_TOOLS and call.get("ok"):
            out = tools.dispatch(ctx, call["name"], call.get("input") or {})
            if out.is_error:
                raise ValueError(f"{trace.get('case_id')}: replaying {call['name']} failed: {out.content}")
    saved_hist = [c["result_summary"] for c in trace["tool_calls"] if c["name"] == "get_weather_history" and c.get("ok")]
    new_hist = [c["result_summary"] for c in fresh["tool_calls"] if c["name"] == "get_weather_history"]
    for a, b in zip(saved_hist, new_hist):
        if (a.get("first_year"), a.get("last_year")) != (b.get("first_year"), b.get("last_year")):
            raise ValueError(f"{trace.get('case_id')}: weather years differ from the saved run")
    calc_calls = [c for c in trace["tool_calls"] if c["name"] == "calculate_irrigation_roi" and c.get("ok")]
    approval = trace.get("approval") or {}
    aid = (calc_calls[-1].get("input") or {}).get("assumptions_id") if calc_calls else None
    if not aid or aid != approval.get("assumptions_id") or not approval.get("approved") or not approval.get("final"):
        raise ValueError(f"{trace.get('case_id')}: no approved assumptions behind the saved calculator result")
    ctx.approved[aid] = approval["final"]
    # the run's web findings, as the trace saved them (no search is repeated): the calculator's web price
    # range is built from them (v5 case 12 was refused without them)
    for f in trace.get("search_findings") or []:
        ctx.findings[f["id"]] = {**f, "value_eur_t": f.get("value") if f.get("usable") else None}
    out = tools.dispatch(ctx, "calculate_irrigation_roi", {"assumptions_id": aid})
    if out.is_error:
        raise ValueError(f"{trace.get('case_id')}: calculator failed on replay: {out.content}")
    if _roundtrip(fresh["calculator"]) != _roundtrip(saved_calc):
        raise ValueError(f"{trace.get('case_id')}: the recomputed calculator result differs from the saved one")
    return _roundtrip(ctx.calc_full["series"])


def label(case: dict, trace: dict) -> str:
    form = trace.get("input") or {}
    crops = " → ".join(c.replace("_", " ") for c in form.get("crops") or [])
    water = str(form.get("water_source") or "").replace("_", " or ")
    outcome = (trace.get("final") or {}).get("verdict") or ("expert review" if trace["status"] == "escalated"
                                                            else trace["status"])
    return f"{case.get('title', case['id'])}: {form.get('ha', 0):g} ha {crops}, water: {water} ({outcome})"


def build(source: str, cases_spec: str, out_dir: Path = DEMO_DIR) -> list[Path]:
    from evals import checks
    from evals.run_evals import select_cases
    src_dir = RESULTS_DIR / source
    summary = json.loads((src_dir / "summary.json").read_text())
    out_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for case in select_cases(checks.load_cases()["cases"], cases_spec):
        trace = json.loads((src_dir / f"{case['id']}.json").read_text())["trace"]
        series = rebuild_series(trace)
        path = out_dir / f"{case['id']}.json"
        path.write_text(json.dumps({"case_id": case["id"], "label": label(case, trace),
                                    "source": f"evals/results/{source}", "model": summary.get("model"),
                                    "trace": trace, "series": series}, ensure_ascii=False) + "\n")
        written.append(path)
        print(f"{case['id']}: {'series rebuilt and checked' if series else 'no calculator result'} -> {path.name}")
    return written


def load_demo_runs(demo_dir: Path = DEMO_DIR) -> list[dict]:
    return [json.loads(p.read_text()) for p in sorted(demo_dir.glob("*.json"))]


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("command", choices=["build"])
    p.add_argument("--from", dest="source", default="v5", help="eval results folder, e.g. v5")
    p.add_argument("--cases", default=DEFAULT_CASES)
    args = p.parse_args(argv)
    try:
        build(args.source, args.cases)
    except (ValueError, FileNotFoundError) as e:
        print(f"refused: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
