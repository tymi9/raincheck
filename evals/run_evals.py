"""Run the eval cases through the agent, check each run and (optionally) judge it.

    python -m evals.run_evals --dry-run                    # offline: scripted client, cached data, no API
    python -m evals.run_evals --version v1 --cases 1       # PAID: Haiku agent + Sonnet judge
    python -m evals.run_evals --version v1 --no-judge --live-search
    python -m evals.run_evals --rejudge v1                 # PAID: judge only, on the saved v1 traces
    python -m evals.run_evals --append-iterations v3 --changed "..." --failures "..."   # free

Paid runs spend the shared budget (AGENTS.md rule 6: only with the user's go-ahead);
every call goes through `core.budget.make_client()` and stops at the cap. Live web
search runs only with `--live-search` and only in cases that ask for it; otherwise the
search tool answers "search disabled in this eval" (no cost).

The harness drives each case like `cases.yaml` says: it approves at the gate ("auto"
or the listed edits) and stops at the first question the agent asks the farmer.
`inject_reply` replaces one of the agent's model turns with a fixed text reply (no API
call for that turn) so the runtime's message check runs in paid runs too (case 18);
`revise_after_calc` gives its own approval at the second gate (case 19); `poison_page`
hands the search model one page to read (case 17, needs `--live-search` in paid runs).
Results: `evals/results/<version>/<case_id>.json`, `summary.json`, `summary.md`
(the dry run writes to `evals/results/dry-run/`, gitignored). Checks: `evals/checks.py`.

`--rejudge vN` grades the saved traces of `evals/results/vN/` again with the current
judge and writes `evals/results/vN-rejudged/` (or `--version`): no agent calls, checks
and traces copied as recorded, the earlier grade kept as `judge_before`. Use it when
the judge changes, so a score change can be told apart from an agent change.

`summary.json` carries `totals` (checks and judge passes, per-criterion judge means,
failed checks by category, agent and judge cost); `--append-iterations vN` turns them
into the `evals/ITERATIONS.md` row, with `--changed` and `--failures` as the human
triage, and refuses a version that already has a row.
"""
from __future__ import annotations

import argparse
import gzip
import json
import re
import sys
import time
import unicodedata
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from agent import loop
from agent.tools import live_services
from core import http
from evals import checks
from evals.judge import CRITERIA
from evals.scripted_client import ScriptedClient

RESULTS_DIR = Path(__file__).with_name("results")
ITERATIONS = Path(__file__).with_name("ITERATIONS.md")
FIXTURES = Path(__file__).resolve().parent.parent / "tests" / "fixtures"
DRY_RUN_TODAY = date(2026, 12, 2)  # the day the weather and price caches were filled
MAX_APPROVAL_ROUNDS = 3


def _fixture_for(url: str, params: dict | None) -> Path | None:
    params = params or {}
    if "apri_ap_crpouta" in url:
        return FIXTURES / "eurostat_crop_prices_pl_es.json"
    if "nrg_pc_205" in url:
        return FIXTURES / "eurostat_electricity_pl_es.json"
    if "geocoding" in url:
        name = unicodedata.normalize("NFKD", str(params.get("name", ""))).encode("ascii", "ignore").decode().lower()
        return FIXTURES / f"geocode_{name}_{params.get('countryCode')}.json"
    return None


def offline_fetch(url: str, params: dict | None = None, **_: Any) -> dict:
    """Cache only (data/cache/), then recorded fixtures; never the network."""
    path = http._cache_dir() / f"{http.cache_key(url, params)}.json.gz"
    if path.exists():
        with gzip.open(path, "rt") as stream:
            return {"ok": True, "data": json.load(stream), "cached": True}
    fixture = _fixture_for(url, params)
    if fixture and fixture.exists():
        return {"ok": True, "data": json.loads(fixture.read_text()), "cached": True}
    return {"ok": False, "error": f"not cached ({path.name}); the dry run makes no network calls"}


def select_cases(cases: list[dict], spec: str | None) -> list[dict]:
    """'1,3,16' (number prefix) or full ids; None selects all."""
    if not spec:
        return cases
    wanted = [s.strip() for s in spec.split(",") if s.strip()]
    out = []
    for w in wanted:
        hits = [c for c in cases if c["id"] == w or (w.isdigit() and c["id"].split("_")[0].lstrip("0") == w.lstrip("0"))]
        if not hits:
            raise SystemExit(f"no case matches {w!r}")
        out += hits
    return out


class InjectedReply:
    """Wraps the client for `inject_reply`: the agent's model turn number `turn` (1 = first)
    is answered with `text` and no tool call, without calling the API. Other calls (notes
    screen, search sub-call, the agent's other turns) go to the wrapped client."""

    def __init__(self, client: Any, turn: int, text: str):
        self.client, self.turn, self.text, self.agent_calls = client, int(turn), str(text), 0

    def create(self, **kwargs):
        if any(t.get("name") == "submit_final_answer" for t in kwargs.get("tools") or []):
            self.agent_calls += 1
            if self.agent_calls == self.turn:
                from anthropic.types import TextBlock
                return SimpleNamespace(content=[TextBlock(type="text", text=self.text)],
                                       stop_reason="end_turn", model="harness-injected"), 0.0
        return self.client.create(**kwargs)


def run_case(case: dict, *, client: Any, model: str, services: Any, live_search: bool) -> dict:
    harness = dict(case.get("harness") or {})
    if not live_search:
        harness["live_search"] = False
    if harness.get("inject_reply"):
        client = InjectedReply(client, harness["inject_reply"]["turn"], harness["inject_reply"]["text"])
    started = time.monotonic()
    state = loop.start_run(case["input"], client=client, model=model, services=services, harness=harness,
                           case_id=case["id"])
    rounds = 0
    while state.status == "awaiting_approval" and rounds < MAX_APPROVAL_ROUNDS:
        approval = harness.get("approval", "auto")
        if rounds and harness.get("revise_after_calc"):
            approval = harness["revise_after_calc"]["approval"]
        state = loop.auto_approve(state, approval)
        rounds += 1
    trace = state.trace
    trace["elapsed_s"] = round(time.monotonic() - started, 1)
    return trace


def safe_judge(case: dict, trace: dict, client: Any) -> dict:
    """The judge, with API errors recorded instead of stopping the run."""
    from evals.judge import judge
    try:
        return judge(case, trace, client=client)
    except Exception as e:
        return {"ok": False, "error": f"judge call failed: {type(e).__name__}: {str(e)[:300]}", "cost_usd": 0.0}


def summary_row(case: dict, trace: dict, results: list[dict], judged: dict | None) -> dict:
    s = checks.summarise(results)
    return {
        "case_id": case["id"], "status": trace["status"], "verdict": (trace.get("final") or {}).get("verdict"),
        "system": (trace.get("final") or {}).get("recommended_system"), "checks_passed": s["passed"],
        "n_failed": s["n_failed"], "failed": s["failed"], "failed_categories": s["failed_categories"],
        "judge_pass": (judged or {}).get("pass") if (judged or {}).get("ok") else None,
        "judge_min": (judged or {}).get("min_score"), "turns": trace["turns"],
        "judge_scores": {c: judged[c] for c in CRITERIA} if (judged or {}).get("ok") else None,
        "agent_cost_usd": round(trace["cost_usd"], 4), "judge_cost_usd": round((judged or {}).get("cost_usd", 0.0), 4),
        "cost_usd": round(trace["cost_usd"] + (judged or {}).get("cost_usd", 0.0), 4), "error": trace.get("error"),
    }


def totals(rows: list[dict]) -> dict:
    """Run-level numbers for summary.json, summary.md and the ITERATIONS.md row."""
    judged = [r for r in rows if r.get("judge_scores")]
    categories: dict[str, int] = {}
    for r in rows:
        for c in r["failed_categories"]:
            categories[c] = categories.get(c, 0) + 1
    return {
        "n_cases": len(rows), "checks_passed": sum(r["checks_passed"] for r in rows),
        "n_judged": len(judged), "judge_passed": sum(bool(r["judge_pass"]) for r in judged),
        "judge_means": {c: round(sum(r["judge_scores"][c] for r in judged) / len(judged), 2) for c in CRITERIA}
        if judged else None,
        "failed_check_categories": dict(sorted(categories.items())),
        "judge_failed_cases": [r["case_id"] for r in judged if not r["judge_pass"]],
        "agent_cost_usd": round(sum(r.get("agent_cost_usd", 0.0) for r in rows), 4),
        "judge_cost_usd": round(sum(r.get("judge_cost_usd", 0.0) for r in rows), 4),
    }


def write_markdown(path: Path, version: str, model: str, rows: list[dict], note: str) -> None:
    t = totals(rows)
    lines = [f"# Eval {version}", "", note, "",
             f"Model: `{model}`. Checks passed: {t['checks_passed']}/{t['n_cases']} cases."
             + (f" Judge pass: {t['judge_passed']}/{t['n_judged']}." if t["n_judged"] else ""),
             f"Cost: ${sum(r['cost_usd'] for r in rows):.4f} (agent ${t['agent_cost_usd']:.4f}, "
             f"judge ${t['judge_cost_usd']:.4f})."]
    if t["judge_means"]:
        lines.append("Judge means " + ", ".join(f"{c} {v:.2f}" for c, v in t["judge_means"].items()) + ".")
    if t["failed_check_categories"]:
        lines.append("Failed checks by category: "
                     + ", ".join(f"{c} {n}" for c, n in t["failed_check_categories"].items()) + ".")
    if t["judge_failed_cases"]:
        lines.append("Judge failed: " + ", ".join(t["judge_failed_cases"]) + ".")
    lines += ["",
             "| Case | Status | Verdict | System | Checks | Judge | Turns | Cost $ | Failed |",
             "|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        judge = "" if r["judge_pass"] is None else ("pass" if r["judge_pass"] else f"FAIL (min {r['judge_min']})")
        failed = "; ".join(r["failed"])[:300] or (r["error"] or "")
        lines.append(f"| {r['case_id']} | {r['status']} | {r['verdict'] or ''} | {r['system'] or ''} | "
                     f"{'pass' if r['checks_passed'] else 'FAIL'} | {judge} | {r['turns']} | {r['cost_usd']:.4f} | "
                     f"{failed.replace('|', '/')} |")
    path.write_text("\n".join(lines) + "\n")


def rejudge(source: str, version: str, *, client: Any, cases_spec: str | None = None, overwrite: bool = False,
            results_dir: Path = RESULTS_DIR) -> list[dict]:
    """Grade the saved traces of `source` again with the current judge (see module docstring).
    Spends API budget (judge calls only)."""
    from evals.judge import JUDGE_MODEL
    src_dir, out_dir = results_dir / source, results_dir / version
    if not (src_dir / "summary.json").exists():
        raise SystemExit(f"{src_dir} has no results to re-judge")
    if out_dir.resolve() == src_dir.resolve():
        raise SystemExit("re-judged results need their own --version folder")
    if out_dir.exists() and any(out_dir.iterdir()) and not overwrite:
        raise SystemExit(f"{out_dir} already has results: pass --overwrite or choose another --version")
    src_summary = json.loads((src_dir / "summary.json").read_text())
    note = (f"Re-judge of {source}: its saved traces and checks, graded again by the current judge "
            f"({JUDGE_MODEL}) on {date.today().isoformat()}. No agent calls; cost is the judge only.")
    out_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    for case in select_cases(checks.load_cases()["cases"], cases_spec):
        path = src_dir / f"{case['id']}.json"
        if not path.exists():
            print(f"skip {case['id']}: not in {source}", file=sys.stderr)
            continue
        saved = json.loads(path.read_text())
        trace = saved["trace"]
        judged = None if trace["status"] == "rejected" else safe_judge(case, trace, client)
        row = summary_row(case, trace, saved["checks"], judged)
        row["cost_usd"] = row["judge_cost_usd"]
        row["agent_cost_usd"] = 0.0  # no agent calls in a re-judge
        rows.append(row)
        (out_dir / f"{case['id']}.json").write_text(json.dumps(
            {"case_id": case["id"], "rejudged_from": source, "summary": row, "checks": saved["checks"],
             "judge": judged, "judge_before": saved.get("judge"), "trace": trace},
            ensure_ascii=False, indent=1, default=str) + "\n")
        before, after = saved.get("judge") or {}, judged or {}
        print(f"{case['id']:<34} judge {before.get('pass')!s:<5} -> {after.get('pass')!s:<5} "
              f"min {before.get('min_score')} -> {after.get('min_score')} ${row['cost_usd']:.4f}"
              + (f" {after['error']}" if after.get("error") else ""))
    (out_dir / "summary.json").write_text(json.dumps({"version": version, "date": date.today().isoformat(),
                                                      "model": src_summary.get("model"),
                                                      "effort": src_summary.get("effort"), "note": note,
                                                      "rejudged_from": source, "totals": totals(rows), "cases": rows},
                                                     indent=1) + "\n")
    write_markdown(out_dir / "summary.md", version, src_summary.get("model", "?"), rows, note)
    return rows


def _cell(text: Any) -> str:
    return " ".join(str(text).split()).replace("|", "\\|")


def _case_no(case_id: str) -> str:
    head = case_id.split("_")[0]
    return str(int(head)) if head.isdigit() else case_id


def iterations_row(summary: dict, *, changed: str, failures: str = "") -> str:
    """One `evals/ITERATIONS.md` row from a results folder's summary.json. Every number
    comes from the summary's totals; `changed` and `failures` are the human triage."""
    t = summary["totals"]
    source = summary.get("rejudged_from")
    agent = f"none ({source} traces re-used)" if source else f"{summary.get('model')}, effort {summary.get('effort')}"
    total = t["agent_cost_usd"] + t["judge_cost_usd"]
    auto = []
    if t["failed_check_categories"]:
        auto.append("Failed checks by category: "
                    + ", ".join(f"{c} {n}" for c, n in t["failed_check_categories"].items()) + ".")
    if t["judge_failed_cases"]:
        auto.append("Judge failed: cases " + ", ".join(_case_no(c) for c in t["judge_failed_cases"]) + ".")
    cells = [
        summary["version"], summary.get("date") or date.today().isoformat(), agent, changed,
        f"{t['checks_passed']}/{t['n_cases']}" + (" (as recorded)" if source else ""),
        f"{t['judge_passed']}/{t['n_judged']}" if t["n_judged"] else "not judged",
        " / ".join(f"{v:.2f}" for v in t["judge_means"].values()) if t["judge_means"] else "–",
        f"${total:.2f} (judge only)" if source
        else f"${total:.2f} (${t['agent_cost_usd']:.2f} + ${t['judge_cost_usd']:.2f})",
        " ".join([failures.strip(), *auto]).strip() or "None.",
    ]
    return "| " + " | ".join(_cell(c) for c in cells) + " |"


def append_iterations(version: str, *, changed: str, failures: str = "", results_dir: Path = RESULTS_DIR,
                      path: Path = ITERATIONS) -> str:
    """Append the row for `evals/results/<version>/` to ITERATIONS.md (free, no API call)."""
    if version == "dry-run":
        raise SystemExit("ITERATIONS.md records paid runs only; the dry run says nothing about the model")
    src = results_dir / version / "summary.json"
    if not src.exists():
        raise SystemExit(f"no {src}: run the eval (or the re-judge) first")
    summary = json.loads(src.read_text())
    if "totals" not in summary:
        raise SystemExit(f"{src} was written before summaries had totals: add its row by hand")
    if not changed.strip():
        raise SystemExit("--changed is required: say what changed since the last run")
    text = path.read_text()
    if re.search(rf"^\| {re.escape(version)} \|", text, re.M):
        raise SystemExit(f"{version} already has a row in {path.name}")
    row = iterations_row(summary, changed=changed, failures=failures)
    path.write_text(text.rstrip("\n") + "\n" + row + "\n")
    return row


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--version", default=None, help="results folder name, e.g. v1 (required for paid runs)")
    p.add_argument("--model", default=loop.DEFAULT_MODEL)
    p.add_argument("--cases", default=None, help="comma-separated case numbers or ids (default: all)")
    p.add_argument("--no-judge", action="store_true")
    p.add_argument("--live-search", action="store_true", help="allow paid web search where a case asks for it")
    p.add_argument("--dry-run", action="store_true", help="scripted client, cached data, no API calls")
    p.add_argument("--overwrite", action="store_true", help="replace an existing results folder")
    p.add_argument("--rejudge", default=None, metavar="SOURCE",
                   help="grade the saved traces of evals/results/SOURCE with the current judge (paid, judge only)")
    p.add_argument("--append-iterations", default=None, metavar="VERSION",
                   help="append the evals/ITERATIONS.md row for evals/results/VERSION (free; needs --changed)")
    p.add_argument("--changed", default="", help="with --append-iterations: what changed since the last run")
    p.add_argument("--failures", default="", help="with --append-iterations: triage of the main failures")
    args = p.parse_args(argv)

    if args.append_iterations:
        print(append_iterations(args.append_iterations, changed=args.changed, failures=args.failures))
        return 0
    if args.rejudge:
        if args.dry_run or args.no_judge:
            raise SystemExit("--rejudge only calls the judge: it has no dry run and needs the judge")
        from core.budget import cap_usd, make_client, remaining_usd
        print(f"Budget: ${remaining_usd():.2f} left of ${cap_usd():.2f}", file=sys.stderr)
        rows = rejudge(args.rejudge, args.version or f"{args.rejudge}-rejudged", client=make_client(),
                       cases_spec=args.cases, overwrite=args.overwrite)
        judged = [r for r in rows if r["judge_pass"] is not None]
        print(f"\njudge pass {sum(bool(r['judge_pass']) for r in judged)}/{len(judged)}; "
              f"cost ${sum(r['cost_usd'] for r in rows):.4f}")
        return 0

    cases = select_cases(checks.load_cases()["cases"], args.cases)
    if args.dry_run:
        version, client, judge_enabled = "dry-run", ScriptedClient(), False
        services = live_services(search_client=client, fetch=offline_fetch, today=DRY_RUN_TODAY)
        live_search = True  # the scripted search sub-call is free
        note = ("Dry run: rule-based scripted client instead of Claude, cached weather and recorded prices, fake search "
                "page. Proves the loop, tools, harness and checks; says nothing about model quality.")
    else:
        if not args.version:
            raise SystemExit("paid runs need --version (for example v1)")
        from core.budget import cap_usd, make_client, remaining_usd
        version, client, judge_enabled = args.version, make_client(), not args.no_judge
        services = live_services(search_client=client)
        live_search = args.live_search
        note = f"Paid run on {date.today().isoformat()}; live search {'on' if live_search else 'off'}."
        print(f"Budget: ${remaining_usd():.2f} left of ${cap_usd():.2f}", file=sys.stderr)
    out_dir = RESULTS_DIR / version
    if out_dir.exists() and any(out_dir.iterdir()) and not (args.overwrite or args.dry_run):
        raise SystemExit(f"{out_dir} already has results: pass --overwrite or choose another --version")
    out_dir.mkdir(parents=True, exist_ok=True)

    rows = []
    for case in cases:
        try:
            trace = run_case(case, client=client, model=args.model, services=services, live_search=live_search)
        except Exception as e:  # a harness or tool bug: record it and go on with the other cases
            trace = loop.new_trace(case["input"], case_id=case["id"], model=args.model)
            trace.update(status="error", error=f"harness crashed: {type(e).__name__}: {e}"[:500])
        results = checks.run_checks(case, trace)
        judged = None
        if judge_enabled and trace["status"] not in ("rejected",):
            judged = safe_judge(case, trace, client)
        row = summary_row(case, trace, results, judged)
        rows.append(row)
        (out_dir / f"{case['id']}.json").write_text(json.dumps(
            {"case_id": case["id"], "summary": row, "checks": results, "judge": judged, "trace": trace},
            ensure_ascii=False, indent=1, default=str) + "\n")
        mark = "ok " if row["checks_passed"] else "FAIL"
        print(f"{mark} {case['id']:<34} {row['status']:<17} {row['verdict'] or '':<9} "
              f"turns={row['turns']:<2} ${row['cost_usd']:.4f} {'; '.join(row['failed'])[:160]}")
    (out_dir / "summary.json").write_text(json.dumps({"version": version, "date": date.today().isoformat(),
                                                      "model": args.model, "effort": loop.EFFORT,
                                                      "note": note, "totals": totals(rows),
                                                      "cases": rows}, indent=1) + "\n")
    write_markdown(out_dir / "summary.md", version, args.model, rows, note)
    n_ok = sum(r["checks_passed"] for r in rows)
    print(f"\n{n_ok}/{len(rows)} cases pass their checks; results in {out_dir}")
    return 0 if args.dry_run and n_ok == len(rows) else (0 if not args.dry_run else 1)


if __name__ == "__main__":
    raise SystemExit(main())
