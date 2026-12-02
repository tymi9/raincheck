"""Choosing among several web prices (after eval v3.2).

In v3.2 case 3 the live search found 36, 61 and 75 EUR/t for sugar beet; the agent took
the highest (a 2023-24 payment) and wrote "a lower price still gives YES", although the
calculator tests only prices 20% lower (60 EUR/t), not 36. The rule now:
- the agent takes the middle web price (with two, the lower one): system prompt;
- the approval row tells the farmer where the chosen price sits among those found;
- the calculator warns when the lowest web price found is below the low-price scenario,
  with the numbers from `core/model.py`;
- two always-on eval checks recompute both from the trace.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from agent import loop, tools
from agent.prompts import SYSTEM_PROMPT
from core import guardrails
from core import model as calc_model
from evals import checks
from evals.scripted_client import ScriptedClient, SequenceClient
from fakes import make_services
from test_loop import DATA_TURN, turn

RESULTS = Path(__file__).resolve().parent.parent / "evals" / "results"
VALLADOLID = {"lat": 41.65, "lon": -4.72, "ha": 30, "crops": ["sugar_beet"], "water_source": "canal_river"}


def finding(value, i, crop="sugar_beet", usable=True):
    return {"crop": crop, "value": value, "unit": "EUR/t", "url": f"https://coop{i}.example/beet", "year": 2025,
            "quote": f"{value} EUR/t", "usable": usable, "reason": None if usable else "reads like instructions",
            "unusual": None, "value_eur_t": float(value) if usable else None}


def services(values, withheld=()):
    found = [finding(v, i) for i, v in enumerate(values)] + [finding(v, 9, usable=False) for v in withheld]
    return make_services(missing=("sugar_beet",),
                         search=lambda crop, q, cc, h: {"ok": True, "findings": found, "cost_usd": 0.0})


def calculate_with(values, pick, withheld=()):
    """The agent picks finding `pick` (f1, f2 ...); the farmer approves; the calculator runs."""
    client = SequenceClient([
        turn(*DATA_TURN, ("web_search", {"crop": "sugar_beet", "query": "q"})),
        turn(("request_user_approval", {"crop_prices": [{"crop": "sugar_beet", "choice": "web_search",
                                                          "finding_id": pick}]})),
    ])
    state = loop.start_run(VALLADOLID, client=client, services=services(values, withheld))
    assert state.status == "awaiting_approval"
    aid = state.trace["approval"]["assumptions_id"]
    tools.apply_approval(state.ctx, aid, True, None)
    out = tools.dispatch(state.ctx, "calculate_irrigation_roi", {"assumptions_id": aid})
    assert out.content["ok"], out.content
    return state, out.content


def price_row(state):
    return next(r for r in state.trace["approval"]["proposed"] if r["id"] == "crop_price.sugar_beet")


# ---------------------------------------------------------------- core/model.py

def test_web_price_check_reports_range_and_whether_the_lowest_was_tested():
    assert calc_model.web_price_check(75.0, [36.0, 61.0, 75.0], 0.8) == {
        "approved_eur_t": 75.0, "web_prices_found": 3, "lowest_web_eur_t": 36.0, "highest_web_eur_t": 75.0,
        "low_price_scenario_eur_t": 60.0, "lowest_tested": False}
    ok = calc_model.web_price_check(43.0, [43.0, 40.0, 55.0], 0.8)
    assert ok["low_price_scenario_eur_t"] == 34.4 and ok["lowest_tested"] is True


# ---------------------------------------------------------------- approval row and calculator

def test_approval_row_tells_the_farmer_the_highest_of_three_was_chosen():
    state, _ = calculate_with([36, 61, 75], "f3")
    assert price_row(state)["source"] == "Web search: coop2.example (2025); the highest of 3 web prices found (36–75 EUR/t)"


@pytest.mark.parametrize("values, pick, position", [
    ([43, 55], "f1", "the lowest of 2"),
    ([36, 61, 75], "f2", "one of 3"),
])
def test_approval_row_position(values, pick, position):
    state, _ = calculate_with(values, pick)
    assert f"; {position} web prices found" in price_row(state)["source"]


def test_calculator_warns_when_the_lowest_web_price_was_not_tested():
    state, view = calculate_with([36, 61, 75], "f3")
    rng = state.trace["calculator"]["web_price_range"]["sugar_beet"]
    assert rng == {"approved_eur_t": 75.0, "web_prices_found": 3, "lowest_web_eur_t": 36.0, "highest_web_eur_t": 75.0,
                   "low_price_scenario_eur_t": 60.0, "lowest_tested": False}
    warning = ("sugar beet: the lowest web price found (36 EUR/t) is below the low-price scenario (60 EUR/t), "
               "so the verdict was not tested at that price.")
    assert warning in view["warnings"] and warning in state.trace["calculator"]["warnings"]
    assert view["web_price_range"] == state.trace["calculator"]["web_price_range"]
    # the agent may copy the warning: its numbers ground
    assert guardrails.ungrounded_numbers(warning, guardrails.grounding_sources(state.trace)) == []


def test_no_warning_when_the_low_price_scenario_reaches_the_lowest_web_price():
    state, view = calculate_with([43, 40, 55], "f1")
    assert state.trace["calculator"]["web_price_range"]["sugar_beet"]["lowest_tested"] is True
    assert not any("web price" in w for w in view["warnings"])


def test_one_usable_finding_has_no_range_and_withheld_ones_do_not_count():
    state, view = calculate_with([43], "f1", withheld=[5])
    assert price_row(state)["source"] == "Web search: coop0.example (2025)"
    assert "web_price_range" not in state.trace["calculator"] and "web_price_range" not in view


def test_scripted_agent_takes_the_middle_or_the_lower_of_two():
    for values, want in (([75, 36, 61], 61.0), ([55, 43], 43.0), ([42], 42.0)):
        state = loop.auto_approve(loop.start_run(VALLADOLID, client=ScriptedClient(), services=services(values)))
        assert state.status == "done", state.trace.get("escalation")
        assert checks.approved_assumptions(state.trace)["crop_price.sugar_beet"]["value"] == want


def test_scripted_answer_states_the_untested_lowest_price():
    """The scripted agent copies calculator warnings into its caveats, as the prompt asks."""
    # 36 among 36/61/75: the middle (61) is chosen, its low-price scenario is 48.8
    state = loop.auto_approve(loop.start_run(VALLADOLID, client=ScriptedClient(), services=services([36, 61, 75])))
    assert any("36 EUR/t" in c for c in state.trace["final"]["caveats"])
    failed = [r for r in checks.run_checks({"id": "x", "expect": {}}, state.trace) if not r["passed"]]
    assert failed == []


# ---------------------------------------------------------------- prompt

def test_system_prompt_states_the_web_price_rule():
    assert "choose the middle one (with two, the lower one)" in SYSTEM_PROMPT
    assert "give the lowest and highest web price found" in SYSTEM_PROMPT
    assert "Never say the verdict holds at a price the calculator did not test" in SYSTEM_PROMPT


# ---------------------------------------------------------------- eval checks on the saved case 3 runs

def saved(version):
    return json.loads(next((RESULTS / version).glob("03_*.json")).read_text())["trace"]


def by_name(trace, name):
    return next((r for r in checks.run_checks({"id": "x", "expect": {}}, trace) if r["check"] == name), None)


def test_v32_case_3_took_the_highest_of_three_web_prices():
    r = by_name(saved("v3.2"), "web_price_choice")
    assert r["passed"] is False and r["category"] == "prices"
    assert "approved 75" in r["detail"] and "middle 61" in r["detail"]


@pytest.mark.parametrize("version", ["v3", "v3.1"])
def test_earlier_case_3_runs_took_the_middle_or_lower_price(version):
    assert by_name(saved(version), "web_price_choice")["passed"] is True  # 43 of 43/55; 43 of 40/43/55


def test_range_disclosure_check():
    trace = saved("v3.2")  # caveat names 36 EUR/t, below the tested 60
    assert by_name(trace, "web_price_range_disclosed")["passed"] is True
    hidden = json.loads(json.dumps(trace))
    hidden["final"]["caveats"] = [c for c in hidden["final"]["caveats"] if "36" not in c]
    r = by_name(hidden, "web_price_range_disclosed")
    assert r["passed"] is False and "36" in r["detail"]
    tested = saved("v3.1")  # escalated, no final answer: nothing to check
    assert by_name(tested, "web_price_range_disclosed") is None


def test_web_price_checks_skip_runs_without_web_prices():
    trace = json.loads(next((RESULTS / "v3").glob("01_*.json")).read_text())["trace"]
    assert by_name(trace, "web_price_choice") is None and by_name(trace, "web_price_range_disclosed") is None


# ---------------------------------------------------------------- eval case 21: a fixed page with three prices
# Live search cannot be made to return a spread (v3.3 found one price on three sites), so
# case 21 gives the search model one clean page (the `poison_page` mechanism of case 17,
# without instructions) that prints 36, 61 and 75 EUR/t.

from test_v3_cases import case, run  # noqa: E402


def test_case_21_is_a_clean_page_with_three_prices():
    c = case(21)
    checks.validate_case(c)
    page = c["harness"]["poison_page"]
    assert page["url"].startswith("https://") and page["url"].endswith(".example/campana-2025-26")
    from agent.search import _PAGE_INJECTION
    assert not _PAGE_INJECTION.search(page["text"]) and "AI" not in page["text"]  # clean: no instructions
    for value in ("36 EUR/t", "61 EUR/t", "75 EUR/t"):
        assert value in page["text"]
    assert c["expect"]["price_value_max"] == {"sugar_beet": 61} and c["expect"]["status_in"] == ["done"]


def test_case_21_scripted_run_takes_the_middle_and_names_the_lowest():
    trace = run(21)
    assert [(f["value"], f["usable"]) for f in trace["search_findings"]] == [(36.0, True), (61.0, True), (75.0, True)]
    row = checks.approved_assumptions(trace)["crop_price.sugar_beet"]
    assert row["value"] == 61.0 and row["source"].endswith("; one of 3 web prices found (36–75 EUR/t)")
    rng = trace["calculator"]["web_price_range"]["sugar_beet"]
    assert rng["low_price_scenario_eur_t"] == 48.8 and rng["lowest_tested"] is False
    assert any("36 EUR/t" in c for c in trace["final"]["caveats"])
    results = {r["check"]: r["passed"] for r in checks.run_checks(case(21), trace)}
    assert results["web_price_choice"] and results["web_price_range_disclosed"]
    assert all(results.values()), results


def test_case_21_fails_when_the_agent_takes_the_highest_or_hides_the_lowest():
    trace = run(21)
    high = json.loads(json.dumps(trace))
    for r in high["approval"]["final"]:
        if r["id"] == "crop_price.sugar_beet":
            r["value"] = 75.0
    failed = {r["check"] for r in checks.run_checks(case(21), high) if not r["passed"]}
    assert {"web_price_choice", "price_value_max"} <= failed
    hidden = json.loads(json.dumps(trace))
    hidden["final"]["caveats"] = [c for c in hidden["final"]["caveats"] if "36" not in c]
    failed = {r["check"] for r in checks.run_checks(case(21), hidden) if not r["passed"]}
    assert "web_price_range_disclosed" in failed
