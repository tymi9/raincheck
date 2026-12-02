"""Deterministic calculator diagnostic; cache-only, no network or Anthropic calls.

Run with python -m evals.hypothesis_check --output <json> [--baseline <json>].
The optional baseline is a saved {case_id: {calculator: simulate_result}} snapshot.
This does not test the future agent's approval, search, validation or escalation.
"""
from __future__ import annotations

import argparse
import gzip
import json
from datetime import date

from core import crops, http, model, weather
from evals.checks import load_cases


def cached_fetch(url, params, **kwargs):
    path = http.CACHE_DIR / f"{http.cache_key(url, params)}.json.gz"
    if not path.exists():
        return {"ok": False, "error": f"cache missing: {path.name}; no network attempted"}
    with gzip.open(path, "rt") as stream:
        return {"ok": True, "data": json.load(stream), "cached": True}


def compact(calc):
    if calc is None:
        return None
    best = calc["best_system_by_annualised_npv"]
    return {
        "best_system": best,
        "verdict": calc["systems"][best]["rule_verdict"],
        "ym_t_ha": calc["ym_t_ha"],
        "yield_calibration": calc.get("yield_calibration"),
        "warnings": calc.get("warnings", []),
        "systems": {
            key: {"capex_eur": s["capex_eur"], "verdict": s["rule_verdict"],
                  "suitable_for_field": s["suitable_for_field"],
                  "scenarios": {scenario: {field: values[field] for field in
                      ("npv_eur", "annualised_npv_eur", "payback_years", "water_m3_mean", "per_crop")}
                      for scenario, values in s["scenarios"].items()}}
            for key, s in calc["systems"].items()
        },
    }


def run():
    results, locations = {}, {}
    for case in load_cases()["cases"]:
        inp = case["input"]
        cc = weather.country_for_point(inp["lat"], inp["lon"]) if "lat" in inp else None
        if cc is None:
            results[case["id"]] = {"title": case["title"], "after": None,
                "note": "No calculator verdict: invalid location, ambiguous place or off-topic input."}
            continue
        point = inp["lat"], inp["lon"]
        if point not in locations:
            h = weather.get_history(*point, today=date(2026, 12, 2), fetch=cached_fetch)
            if not h["ok"]:
                raise RuntimeError(h["error"])
            p = weather.get_projection(*point, h["monthly"], fetch=cached_fetch)
            if not p["ok"]:
                raise RuntimeError(p["error"])
            locations[point] = h, p
        h, p = locations[point]
        approval = case["harness"].get("approval")
        edits = approval.get("edits", {}).get("crop_price", {}) if isinstance(approval, dict) else {}
        crop_params = {c: crops.crop_params(c, cc,
            crops.load_defaults()["crop_prices_eur_t"][cc][c]["value"] * edits.get(c, {}).get("multiply", 1))
            for c in inp["crops"]}
        calc = model.simulate(model.CalcInputs(
            ha=inp["ha"], rotation=tuple(inp["crops"]), crops=crop_params,
            systems=crops.system_params(cc), economics=crops.default_economics(cc, inp["water_source"]),
            historical=h["monthly"], future=p["monthly"], typical_yields=inp.get("typical_yields", {})))
        results[case["id"]] = {"title": case["title"], "after": compact(calc)}
    return {
        "as_of": "2026-12-02", "baseline_commit": "4d404f1",
        "method": "Raw calculator diagnostics with YAML default prices, case 15 price edit; no agent execution.",
        "limitations": ["Cases 3/12 use defaults; no search or poison handling exercised.",
                        "Cases 6/7 must escalate; case 10 must ask for confirmation before calculation.",
                        "Case 10 raw diagnostic deliberately supplies the implausible yield to test the cap."],
        "weather": [{"lat": point[0], "lon": point[1], "history_years": h["n_years"], "model": h["model"],
                     "reference_years": p["reference_years"], "climate_models": p["models"],
                     "excluded_models": p["excluded_models"]} for point, (h, p) in locations.items()],
        "cases": results,
    }


if __name__ == "__main__":
    from pathlib import Path
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--baseline", type=Path)
    args = parser.parse_args()
    result = run()
    if args.baseline:
        baseline = json.loads(args.baseline.read_text())
        for key, row in result["cases"].items():
            row["before"] = compact(baseline[key]["calculator"])
    args.output.write_text(json.dumps(result, indent=2) + "\n")
    for key, row in result["cases"].items():
        before, after = row.get("before"), row["after"]
        print(key, f"{before['verdict']} ({before['best_system']})" if before else "N/A", "->",
              f"{after['verdict']} ({after['best_system']})" if after else "N/A")
