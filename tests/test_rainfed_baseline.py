"""Accuracy fix (2026-12-03): where the crop is practically always irrigated, "irrigated vs
rainfed" inflates the profit (Tarragona potato: rainfed 12.2 vs 40 t/ha, NPV EUR 6.4M,
payback 0.2 years). When the modelled rainfed yield is below a sourced share of the
irrigated yield (MAPA secano vs regadío, threshold 0.40) for every crop on the field, and
the profit still passes the YES rule as an upper estimate, the verdict is SYSTEM_CHOICE:
the answer compares the systems by investment, water and running cost, ranked by the
yearly cost per hectare of the whole field (lost harvest on unwatered pivot corners
included), and the profit appears only as an upper estimate in the advisor details.
No network, no API."""
import json
from dataclasses import replace
from pathlib import Path

import pytest

from agent import loop, prompts, tools
from agent.schemas import FinalAnswer
from core import crops as crop_data
from core import guardrails, model
from evals import checks, run_evals
from evals.scripted_client import ScriptedClient
from fakes import make_services, monthly
from test_model import crop, economics, inputs, system, weather

REPO = Path(__file__).resolve().parent.parent
HEADLINE = "In this climate this crop is practically always irrigated: the question is which system, not whether."


# ---------------------------------------------------------------- the threshold and its source

def test_threshold_is_a_sourced_default_from_mapa():
    row = crop_data.load_defaults()["economics"]["practical_rainfed_share"]
    assert row["value"] == 0.40
    assert row["status"] in ("sourced", "verify")
    assert "MAPA" in row["source"] and "7.3.2.3" in row["source"] and "7.1.8.3" in row["source"]
    assert "7.4.5.2" in row["source"] and "secano" in row["source"]
    assert crop_data.default_economics("ES", "well").practical_rainfed_share == 0.40


# ---------------------------------------------------------------- calculator

def _one_dry_year(**kw):
    """One season without rain: loss = 1 - 50/300, rainfed share 1/6 (below 0.40)."""
    return inputs(hist=weather([2000], 0, 150), **kw)


def test_rainfed_share_per_crop_flags_a_crop_that_is_practically_always_irrigated():
    r = model.simulate(_one_dry_year())
    assert r["rainfed_share"] == {"test": pytest.approx(1 / 6, abs=0.005)}
    assert r["inputs"]["practical_rainfed_share"] == 0.40
    assert r["irrigation_practically_required"] is True
    wet = model.simulate(inputs(hist=weather([2000], 200, 150)))
    assert wet["rainfed_share"]["test"] >= 0.40 and wet["irrigation_practically_required"] is False
    lower = model.simulate(_one_dry_year(eco=economics(practical_rainfed_share=0.10)))
    assert lower["irrigation_practically_required"] is False


def test_a_rotation_is_flagged_only_when_every_crop_is_below_the_threshold():
    hist = weather(range(2000, 2010), 0, 150)
    crops = {"thirsty": crop("thirsty", ky=1.0), "hardy": crop("hardy", ky=0.2)}
    both = model.simulate(inputs(hist=hist, rotation=("thirsty", "hardy"), crops=crops))
    assert both["rainfed_share"]["thirsty"] < 0.40 <= both["rainfed_share"]["hardy"]
    assert both["irrigation_practically_required"] is False
    alone = model.simulate(inputs(hist=hist, rotation=("thirsty",), crops={"thirsty": crops["thirsty"]}))
    assert alone["irrigation_practically_required"] is True


def test_running_cost_and_yearly_cost_per_field_ha_for_a_full_coverage_system():
    eco = economics(om_rate=0.03, water_price=0.05, electricity_price=0.15)
    hose = replace(system(), annual_cost_per_ha=40.0, labour_eur_m3=0.02)
    r = model.simulate(_one_dry_year(eco=eco, systems=[hose], ha=10.0))
    s = r["systems"]["hose_reel"]
    h = s["scenarios"]["historical"]
    water = 250 / 0.75 * 10 * 10
    capex = 10_000 + 1500 * 10
    running = water * (0.05 + 0.5 * 0.15 + 0.02) + 0.03 * capex + 40.0 * 10
    capital = capex * model.crf(0.06, 15)
    assert h["running_cost_eur_mean"] == round(running)
    assert h["lost_harvest_eur_mean"] == 0 and s["unwatered_ha"] == 0
    assert h["yearly_cost_eur_per_field_ha"] == round((capital + running) / 10)


def test_pivot_corners_cost_the_harvest_lost_at_the_rainfed_yield_and_approved_price():
    eco = economics(om_rate=0.03, water_price=0.05, electricity_price=0.15)
    pivot = replace(system(key="center_pivot", eff=0.85, life=25, capex_ha=2000, kwh=0.33), coverage=0.78)
    r = model.simulate(_one_dry_year(eco=eco, systems=[pivot], ha=40.0))
    s = r["systems"]["center_pivot"]
    irrigated = 40 * 0.78
    rainfed = 10 * (50 / 300)                          # Ym 10 t/ha x (1 - loss)
    lost = (10 - rainfed) * 100 * (40 - irrigated)      # lost tonnes on the corners x approved price
    capex = 10_000 + 2000 * irrigated
    water = 250 / 0.85 * 10 * irrigated
    running = water * (0.05 + 0.33 * 0.15) + 0.03 * capex
    hist = s["scenarios"]["historical"]
    assert s["unwatered_ha"] == pytest.approx(40 - irrigated)
    assert hist["lost_harvest_eur_mean"] == round(lost)
    assert hist["running_cost_eur_mean"] == round(running)
    assert hist["yearly_cost_eur_per_field_ha"] == round((capex * model.crf(0.06, 25) + running + lost) / 40)
    # the low-price scenario values the lost harvest at the lower price
    assert s["scenarios"]["low_price"]["lost_harvest_eur_mean"] == round(lost * 0.8)


@pytest.mark.parametrize("price,winner", [(50.0, "center_pivot"), (2000.0, "drip")])
def test_a_pivot_wins_only_when_its_lower_cost_outweighs_the_lost_corners(price, winner):
    drip = system("drip", 0.9, 12, capex_ha=1500, kwh=0.25, annual=300.0)
    pivot = replace(system("center_pivot", 0.85, 25, capex_ha=900, kwh=0.33), coverage=0.78)
    r = model.simulate(inputs(hist=weather(range(2000, 2010), 0, 150), crops={"test": crop(price=price)},
                              systems=[drip, pivot], ha=40.0))
    costs = {k: s["scenarios"]["historical"]["yearly_cost_eur_per_field_ha"] for k, s in r["systems"].items()}
    assert r["best_system_by_field_cost"] == winner == min(costs, key=costs.get)


def test_an_unsuitable_system_is_never_the_cheapest():
    tiny = replace(system("center_pivot", 0.85, 25, capex_ha=1), coverage=0.78, min_field_ha=5.0)
    r = model.simulate(_one_dry_year(systems=[system(), tiny], ha=2.0))
    assert r["best_system_by_field_cost"] == "hose_reel"


def test_system_choice_needs_the_flag_and_a_yes_upper_estimate():
    paying = model.simulate(_one_dry_year(crops={"test": crop(price=1000.0)}))
    assert paying["systems"]["hose_reel"]["rule_verdict"] == "YES"
    assert paying["system_choice"] is True
    assert model.expected_verdict(paying, "hose_reel") == model.SYSTEM_CHOICE == "SYSTEM_CHOICE"
    assert model.code_best_system(paying) == paying["best_system_by_field_cost"]
    assert any("practically always irrigated" in w and "upper estimate" in w for w in paying["warnings"])
    # even the upper estimate loses money: the verdict stays NO, with the caveat
    tiny = model.simulate(_one_dry_year(ha=0.3))
    assert tiny["irrigation_practically_required"] is True and tiny["system_choice"] is False
    assert model.expected_verdict(tiny, "hose_reel") == tiny["systems"]["hose_reel"]["rule_verdict"] == "NO"
    assert any("upper estimate" in w and "at best" in w for w in tiny["warnings"])
    # not flagged: unchanged
    wet = model.simulate(inputs(hist=weather([2000], 200, 150), crops={"test": crop(price=1000.0)}))
    assert wet["system_choice"] is False and not any("practically" in w for w in wet["warnings"])
    assert model.code_best_system(wet) == wet["best_system_by_annualised_npv"]


# ---------------------------------------------------------------- agent: dry Spanish field, scripted client

SPAIN = {"lat": 41.65, "lon": -4.72, "ha": 30, "crops": ["potato"], "water_source": "canal_river"}


def dry_services(**kw):
    s = make_services(**kw)
    s.history = lambda lat, lon: {"ok": True, "monthly": monthly(1.3, 2.0), "first_year": 1996,
                                  "last_year": 2025, "n_years": 30, "source": "ERA5 test"}
    s.projection = lambda lat, lon, hist: {"ok": True, "monthly": monthly(1.4, 2.0),
                                           "reference_years": list(range(2010, 2026)), "models": ["TEST"],
                                           "excluded_models": [], "method": "delta test", "source": "CMIP6 test"}
    return s


def run_dry(form=SPAIN):
    state = loop.start_run(form, client=ScriptedClient(), model="scripted", services=dry_services())
    assert state.status == "awaiting_approval", state.trace.get("error")
    state = loop.auto_approve(state, "auto")
    return state.trace


@pytest.fixture(scope="module")
def dry_trace():
    return run_dry()


def test_dry_field_finishes_with_system_choice_and_the_cheapest_system(dry_trace):
    calc, final = dry_trace["calculator"], dry_trace["final"]
    assert dry_trace["status"] == "done"
    assert calc["system_choice"] is True
    assert final["verdict"] == "SYSTEM_CHOICE"
    assert final["recommended_system"] == calc["best_system_by_field_cost"]
    assert final["reasons"][0] == HEADLINE
    failed = [r for r in (f(dry_trace) for f in checks.ALWAYS_ON) if r and not r["passed"]]
    assert failed == []


def test_the_farmer_text_carries_no_profit_number(dry_trace):
    calc, final = dry_trace["calculator"], dry_trace["final"]
    text = " ".join(final["reasons"] + final["caveats"])
    said = [n["value"] for n in guardrails.extract_numbers(text)]
    for s in calc["systems"].values():
        for scen in s["scenarios"].values():
            for f in ("npv_eur", "annualised_npv_eur", "mean_net_benefit_eur"):
                assert not any(abs(x - scen[f]) <= 0.01 * abs(scen[f]) for x in said if scen[f]), f


def test_a_yes_or_a_quoted_npv_is_refused_in_system_choice(dry_trace):
    calc = dry_trace["calculator"]
    best = calc["best_system_by_field_cost"]
    sources = guardrails.grounding_sources(dry_trace)
    good = dict(dry_trace["final"])
    _, problems = guardrails.check_consistency(good, calc, sources)
    assert problems == []
    _, problems = guardrails.check_consistency({**good, "verdict": "YES"}, calc, sources)
    assert any("SYSTEM_CHOICE" in p for p in problems)
    _, problems = guardrails.check_consistency({**good, "recommended_system": None}, calc, sources)
    assert any("recommended_system" in p for p in problems)
    npv = calc["systems"][best]["scenarios"]["historical"]["npv_eur"]
    quoted = {**good, "reasons": good["reasons"][:4] + [f"Its net present value is EUR {npv:,}."]}
    _, problems = guardrails.check_consistency(quoted, calc, sources)
    assert any("upper estimate" in p for p in problems)
    payback = calc["systems"][best]["scenarios"]["historical"]["payback_years"]
    quoted = {**good, "reasons": good["reasons"][:4] + [f"It pays back in {payback} years."]}
    assert guardrails.check_consistency(quoted, calc, sources)[1]


def test_grounding_sources_leave_out_the_profit_only_in_system_choice(dry_trace):
    dumped = json.dumps(guardrails.grounding_sources(dry_trace))
    assert "npv_eur" not in dumped and "payback_years" not in dumped and "mean_net_benefit_eur" not in dumped
    assert "yearly_cost_eur_per_field_ha" in dumped and "running_cost_eur_mean" in dumped
    poznan = loop.auto_approve(loop.start_run({**SPAIN, "lat": 52.41, "lon": 16.93}, client=ScriptedClient(),
                                              model="scripted", services=make_services()), "auto").trace
    assert poznan["calculator"]["system_choice"] is False
    assert "npv_eur" in json.dumps(guardrails.grounding_sources(poznan))


def test_the_agent_sees_costs_not_profit_in_system_choice(dry_trace):
    view = tools.calc_view(dry_trace["calculator"])
    dumped = json.dumps(view)
    assert view["system_choice"] is True and view["verdict_required"] == "SYSTEM_CHOICE"
    assert view["best_system_by_field_cost"] == dry_trace["calculator"]["best_system_by_field_cost"]
    for f in ("npv_eur", "payback_years", "mean_net_benefit_eur", "npv_positive", "rule_verdict"):
        assert f not in dumped, f
    for f in ("capex_eur", "coverage", "unwatered_ha", "water_m3_mean", "water_m3_dry_year", "running_cost_eur_mean",
              "lost_harvest_eur_mean", "yearly_cost_eur_per_field_ha", "rainfed_share"):
        assert f in dumped, f


def test_prompt_schema_and_judge_know_system_choice():
    from evals import judge
    assert "SYSTEM_CHOICE" in prompts.SYSTEM_PROMPT and "best_system_by_field_cost" in prompts.SYSTEM_PROMPT
    assert HEADLINE in prompts.SYSTEM_PROMPT
    final_tool = next(t for t in tools.TOOLS if t["name"] == "submit_final_answer")
    assert "SYSTEM_CHOICE" in final_tool["input_schema"]["properties"]["verdict"]["enum"]
    FinalAnswer.model_validate({"verdict": "SYSTEM_CHOICE", "recommended_system": "drip", "reasons": ["x"],
                                "caveats": [], "sources": []})
    assert "SYSTEM_CHOICE" in judge.SYSTEM_PROMPT and "upper estimate" in judge.SYSTEM_PROMPT
    assert "SYSTEM_CHOICE" in checks.VERDICTS


def test_eval_checks_follow_the_expected_verdict(dry_trace):
    assert checks.check_verdict_matches_rule(dry_trace)["passed"]
    wrong = {**dry_trace, "final": {**dry_trace["final"], "verdict": "YES"}}
    assert not checks.check_verdict_matches_rule(wrong)["passed"]
    quoted = {**dry_trace, "final": {**dry_trace["final"], "reasons": dry_trace["final"]["reasons"] + [
        f"Its NPV is EUR {dry_trace['calculator']['systems']['drip']['scenarios']['historical']['npv_eur']:,}."]}}
    assert not checks.check_narrative_grounded(quoted)["passed"]


def test_the_advisor_summary_labels_the_profit_as_an_upper_estimate(dry_trace):
    md = guardrails.handoff_summary(dry_trace, country="ES")
    assert "practically always irrigated" in md and "upper estimate" in md
    assert "Yearly cost per ha of field" in md and "Harvest lost on unwatered area" in md


# ---------------------------------------------------------------- UI

def test_view_system_table_shows_coverage_and_lost_harvest(dry_trace):
    from ui import view
    calc = dry_trace["calculator"]
    rows = view.system_choice_table(calc)
    costs = [r["Yearly cost per hectare (EUR)"] for r in rows]
    assert costs == sorted(costs)
    assert rows[0]["System"] == view.SYSTEM_NAMES[calc["best_system_by_field_cost"]]
    pivot = next(r for r in rows if r["System"] == "Centre pivot")
    s = calc["systems"]["center_pivot"]
    ha = calc["inputs"]["ha"]
    assert pivot["Area watered"] == f"{s['irrigated_ha']:g} of {ha:g} ha ({s['coverage']:.0%})"
    assert pivot["Harvest lost on unwatered area per year (EUR)"] == \
        s["scenarios"]["historical"]["lost_harvest_eur_mean"] > 0
    drip = next(r for r in rows if r["System"] == "Drip")
    assert drip["Harvest lost on unwatered area per year (EUR)"] == 0
    assert view.VERDICT_TEXT["SYSTEM_CHOICE"] == HEADLINE


def test_app_shows_the_system_choice_page(monkeypatch):
    from streamlit.testing.v1 import AppTest
    monkeypatch.setenv("RAINCHECK_DEMO_PASSCODE", "pw")
    monkeypatch.setattr("core.budget.make_client", lambda *a, **k: (_ for _ in ()).throw(AssertionError("API")))
    monkeypatch.setattr("ui.runtime.make_client", lambda: ScriptedClient())
    monkeypatch.setattr("ui.runtime.make_services", lambda client: dry_services())
    at = AppTest.from_file(str(REPO / "app.py"), default_timeout=30).run()
    at.sidebar.radio(key="mode").set_value("Live analysis").run()
    at.sidebar.text_input(key="f_passcode").input("pw").run()
    at.sidebar.button[0].click().run()
    next(b for b in at.button if b.label == "Get started").click().run()
    at.number_input(key="f_lat").set_value(41.65)
    at.number_input(key="f_lon").set_value(-4.72)
    at.number_input(key="f_ha").set_value(30.0)
    at.selectbox(key="f_crop1").set_value("potato")
    at.selectbox(key="f_water").set_value("canal_river")
    next(b for b in at.button if b.label == "Check my field").click().run()
    next(b for b in at.button if b.label == "Approve and calculate").click().run()
    assert not at.exception
    trace = at.session_state.run.trace
    assert trace["final"]["verdict"] == "SYSTEM_CHOICE"
    assert HEADLINE in " ".join(str(e.value) for e in at.info)
    labels = [m.label for m in at.metric]
    assert not any("NPV" in lbl or "Payback" in lbl for lbl in labels), labels
    assert "Running cost per year" in labels and "Yearly cost per hectare" in labels
    measures = [i for df in at.dataframe for i in df.value.index]  # systems side by side, one row per measure
    assert "Area watered" in measures and "Harvest lost on unwatered area per year" in measures
    advisor = [e for e in at.expander if "upper estimate" in e.label]
    assert advisor, [e.label for e in at.expander]
    inside = [str(i) for df in advisor[0].dataframe for i in df.value.index]
    assert any("Total profit" in i for i in inside)  # plain words; NPV is in "Details for advisors"
    details = next(e for e in at.expander if e.label.startswith("Details for advisors"))
    assert any("NPV" in str(i) for df in details.dataframe for i in df.value.index)


# ---------------------------------------------------------------- the eval fields, real cached weather

@pytest.fixture
def repo_cache(monkeypatch):
    monkeypatch.setenv("RAINCHECK_CACHE_DIR", str(REPO / "data" / "cache"))


def dry_run_case(n: int) -> dict:
    case = next(c for c in checks.load_cases()["cases"] if c["id"].startswith(f"{n:02d}_"))
    client = ScriptedClient()
    services = tools.live_services(search_client=client, fetch=run_evals.offline_fetch, today=run_evals.DRY_RUN_TODAY)
    trace = run_evals.run_case(case, client=client, model="scripted", services=services, live_search=True)
    return case, trace


def test_case_3_valladolid_sugar_beet_becomes_system_choice(repo_cache):
    case, trace = dry_run_case(3)
    calc = trace["calculator"]
    assert calc["rainfed_share"]["sugar_beet"] < 0.40 and calc["system_choice"] is True
    assert trace["final"]["verdict"] == "SYSTEM_CHOICE"
    assert [r["check"] for r in checks.run_checks(case, trace) if not r["passed"]] == []


def test_case_5_toledo_stays_no_with_the_upper_estimate_caveat(repo_cache):
    case, trace = dry_run_case(5)
    calc = trace["calculator"]
    assert calc["irrigation_practically_required"] is True and calc["system_choice"] is False
    assert trace["final"]["verdict"] == "NO"
    assert any("upper estimate" in c for c in trace["final"]["caveats"])
    assert [r["check"] for r in checks.run_checks(case, trace) if not r["passed"]] == []


def test_case_1_poznan_potato_is_unchanged(repo_cache):
    case, trace = dry_run_case(1)
    calc = trace["calculator"]
    assert calc["irrigation_practically_required"] is False and calc["system_choice"] is False
    assert trace["final"]["verdict"] in ("YES", "MARGINAL")
