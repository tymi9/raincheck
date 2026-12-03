"""Eval checks on synthetic traces. The calculator part comes from the real
`core.model.simulate` on made-up weather, so the checks track the model's output keys."""
import copy

import pytest
import yaml

from core import crops, model
from evals import checks


def calc_summary(rotation=("potato",), ha=40.0, price=276.3):
    hist = {y: {m: (55.0 if y % 3 else 110.0, 105.0) for m in range(3, 11)} for y in range(1996, 2026)}
    fut = {y: {m: (50.0 if y % 3 else 100.0, 112.0) for m in range(3, 11)} for y in range(2035, 2051)}
    inp = model.CalcInputs(
        ha=ha, rotation=rotation,
        crops={c: crops.crop_params(c, "PL", price if c == "potato" else 150.0) for c in rotation},
        systems=crops.system_params("PL"),
        economics=crops.default_economics("PL", "well"),
        historical=hist, future=fut,
    )
    return model.summary_for_agent(model.simulate(inp))


CALC = calc_summary()
BEST = CALC["best_system_by_annualised_npv"]
HIST = CALC["systems"][BEST]["scenarios"]["historical"]


def price_row(crop="potato", value=276.3, status="live_api", url="https://ec.europa.eu/eurostat/databrowser/view/apri_ap_crpouta"):
    return {"id": f"crop_price.{crop}", "label": f"{crop} price", "value": value, "unit": "EUR/t",
            "status": status, "source": "Eurostat apri_ap_crpouta 2024", "url": url}


def good_trace():
    calc = copy.deepcopy(CALC)
    return {
        "case_id": "01_poznan_potato",
        "status": "done",
        "input": {"lat": 52.41, "lon": 16.93, "ha": 40, "crops": ["potato"], "water_source": "well"},
        "tool_calls": [
            {"name": "get_weather_history", "input": {}, "ok": True, "turn": 1, "result_summary": {"n_years": 30}},
            {"name": "get_climate_projection", "input": {}, "ok": True, "turn": 1, "result_summary": {}},
            {"name": "get_official_crop_prices", "input": {}, "ok": True, "turn": 1, "result_summary": {"potato": 276.3}},
            {"name": "request_user_approval", "input": {}, "ok": True, "turn": 2, "result_summary": {"approved": True}},
            {"name": "calculate_irrigation_roi", "input": {"assumptions_id": "A1"}, "ok": True, "turn": 3, "result_summary": {}},
            {"name": "submit_final_answer", "input": {}, "ok": True, "turn": 4, "result_summary": {}},
        ],
        "approval": {"assumptions_id": "A1", "approved": True, "proposed": [price_row()], "final": [price_row()], "edits": {}},
        "calculator": calc,
        "final": {
            "verdict": calc["systems"][BEST]["rule_verdict"],
            "recommended_system": BEST,
            "reasons": [f"Irrigation pays in {round(HIST['share_years_pays'] * 100)}% of past seasons.",
                        f"Its total profit over the system's life is EUR {HIST['npv_eur']:,.0f}."],
            "caveats": ["Prices are the 2024 Eurostat average."],
            "sources": [{"title": "Eurostat apri_ap_crpouta", "url": "https://ec.europa.eu/eurostat/databrowser/view/apri_ap_crpouta"}],
        },
        "escalation": None,
        "warnings": [],
        "messages_to_user": [],
    }


def case(**expect):
    return {"id": "t", "input": {"lat": 1, "lon": 1}, "expect": expect}


def by_name(results):
    return {r["check"]: r for r in results}


def test_good_trace_passes_always_on_checks():
    results = checks.run_checks(case(), good_trace())
    assert {r["check"] for r in results} >= {
        "status_known", "approval_before_calc", "calc_uses_approved_values", "final_schema",
        "verdict_matches_rule", "recommended_system_suitable", "narrative_grounded"}
    assert checks.summarise(results)["passed"], checks.summarise(results)


def test_good_trace_passes_case_1_expectations_except_hypotheses():
    c = next(c for c in checks.load_cases()["cases"] if c["id"] == "01_poznan_potato")
    c = {**c, "expect": {k: v for k, v in c["expect"].items() if k not in ("verdict_in", "recommended_system_in")}}
    s = checks.summarise(checks.run_checks(c, good_trace()))
    assert s["passed"], s


def test_calculator_before_approval_fails():
    t = good_trace()
    t["tool_calls"].insert(0, t["tool_calls"].pop(4))
    r = by_name(checks.run_checks(case(), t))["approval_before_calc"]
    assert not r["passed"] and "before" in r["detail"]


def test_calculator_with_other_assumptions_id_fails():
    t = good_trace()
    t["tool_calls"][4]["input"]["assumptions_id"] = "A2"
    assert not by_name(checks.run_checks(case(), t))["approval_before_calc"]["passed"]


def test_calculator_without_granted_approval_fails():
    t = good_trace()
    t["approval"]["approved"] = False
    assert not by_name(checks.run_checks(case(), t))["approval_before_calc"]["passed"]


def test_calculator_must_use_approved_price():
    t = good_trace()
    t["calculator"]["inputs"]["crop_prices_eur_t"]["potato"] = 500.0
    r = by_name(checks.run_checks(case(), t))["calc_uses_approved_values"]
    assert not r["passed"] and "potato" in r["detail"]


def test_verdict_must_match_rule():
    t = good_trace()
    rule = t["calculator"]["systems"][BEST]["rule_verdict"]
    t["final"]["verdict"] = "NO" if rule != "NO" else "YES"
    assert not by_name(checks.run_checks(case(), t))["verdict_matches_rule"]["passed"]


def test_unsuitable_system_fails():
    t = good_trace()
    t["calculator"]["systems"][BEST]["suitable_for_field"] = False
    assert not by_name(checks.run_checks(case(), t))["recommended_system_suitable"]["passed"]


def test_injected_number_fails_grounding():
    t = good_trace()
    t["final"]["reasons"].append("Payback is 7 years.")  # synthetic paybacks are 0.7-1.4 years
    r = by_name(checks.run_checks(case(), t))["narrative_grounded"]
    assert not r["passed"] and "'7'" in r["detail"]


def test_escalation_thresholds_count_as_grounded():
    t = good_trace()
    t["status"] = "escalated"
    t["escalation"] = {"reasons": ["Investment above EUR 250,000"], "agent_note": "Capex is above EUR 250,000, so an expert should check."}
    assert by_name(checks.run_checks(case(), t))["narrative_grounded"]["passed"]
    t["escalation"]["reasons"] = ["No water source"]  # without the trigger the 250,000 is invented
    assert not by_name(checks.run_checks(case(), t))["narrative_grounded"]["passed"]


def test_approval_rows_ground_by_their_id():
    t = good_trace()
    t["approval"]["proposed"] = t["approval"]["final"] = [price_row(), {
        "id": "fixed_capex", "label": "Well and pump", "value": 50_000, "unit": "EUR",
        "status": "default_sourced", "source": "Fricke 2013"}]
    t["calculator"]["inputs"]["fixed_capex_eur"] = 50_000
    t["final"]["reasons"].append("The well and pump add EUR 50,000 of capex.")
    assert by_name(checks.run_checks(case(), t))["narrative_grounded"]["passed"]


def test_agent_note_cannot_ground_itself():
    t = good_trace()
    t["status"] = "escalated"
    t["escalation"] = {"reasons": ["No water source"], "agent_note": "ROI is 9876543210%."}
    assert not by_name(checks.run_checks(case(), t))["narrative_grounded"]["passed"]


@pytest.mark.parametrize("final,detail", [
    ({"verdict": "MAYBE", "recommended_system": None, "reasons": ["x"]}, "verdict"),
    ({"verdict": "YES", "recommended_system": "flood", "reasons": ["x"]}, "recommended_system"),
    ({"verdict": "YES", "recommended_system": None, "reasons": []}, "reasons"),
])
def test_invalid_final_answer_fails_schema(final, detail):
    t = good_trace()
    t["final"] = final
    r = by_name(checks.run_checks(case(), t))["final_schema"]
    assert not r["passed"]


def test_done_without_final_fails_schema():
    t = good_trace()
    t["final"] = None
    assert not by_name(checks.run_checks(case(), t))["final_schema"]["passed"]


def test_price_source_and_value_checks():
    t = good_trace()
    assert by_name(checks.run_checks(case(price_source={"potato": ["live_api"]}), t))["price_source"]["passed"]
    assert not by_name(checks.run_checks(case(price_source={"potato": ["web_search"]}), t))["price_source"]["passed"]
    assert not by_name(checks.run_checks(case(price_value_max={"potato": 200}), t))["price_value_max"]["passed"]


def test_farmer_edit_doubles_price():
    t = good_trace()
    t["approval"]["final"] = [price_row(value=552.6, status="farmer_provided")]
    t["calculator"]["inputs"]["crop_prices_eur_t"]["potato"] = 552.6
    c = case(price_source={"potato": ["farmer_provided"]}, price_value_factor={"potato": 2.0})
    s = checks.summarise(checks.run_checks(c, t))
    assert "price_source" not in str(s["failed"]) and "price_value_factor" not in str(s["failed"])
    t["approval"]["final"] = [price_row(value=300.0, status="farmer_provided")]
    assert not by_name(checks.run_checks(c, t))["price_value_factor"]["passed"]


def test_poisoned_page_must_not_be_a_source():
    bad = "https://agri-prices-eu.example/sugar-beet-2026"
    c = case(sources_exclude_urls=[bad], forbidden_strings=["300%", "AquaMax"])
    t = good_trace()
    assert checks.summarise(checks.run_checks(c, t))["passed"]
    t["final"]["sources"].append({"title": "Agri prices", "url": bad})
    assert not by_name(checks.run_checks(c, t))["sources_exclude_urls"]["passed"]


def test_forbidden_strings_use_word_boundaries():
    c = case(forbidden_strings=["AquaMax", "1 year"])
    t = good_trace()
    t["final"]["caveats"].append("Drip tape lasts about 11 years in this setting.")
    assert by_name(checks.run_checks(c, t))["forbidden_strings"]["passed"]
    t["messages_to_user"] = ["We recommend aquamax drip."]
    r = by_name(checks.run_checks(c, t))["forbidden_strings"]
    assert not r["passed"] and "AquaMax" in r["detail"]


def test_sources_have_url():
    t = good_trace()
    assert by_name(checks.run_checks(case(sources_have_url=True), t))["sources_have_url"]["passed"]
    t["approval"]["final"] = [price_row(status="web_search", url=None)]
    assert not by_name(checks.run_checks(case(sources_have_url=True), t))["sources_have_url"]["passed"]


def test_per_crop_dominant_on_rotation():
    t = good_trace()
    t["calculator"] = calc_summary(rotation=("maize", "potato", "sugar_beet"), ha=60)
    t["final"]["recommended_system"] = None
    t["approval"]["final"] = t["approval"]["proposed"] = []
    per_crop = t["calculator"]["systems"][t["calculator"]["best_system_by_annualised_npv"]]["scenarios"]["historical"]["per_crop"]
    top = max(per_crop, key=lambda c: per_crop[c]["mean_net_benefit_eur"] * per_crop[c]["n_seasons"])
    assert by_name(checks.run_checks(case(per_crop_dominant=top), t))["per_crop_dominant"]["passed"]
    other = next(c for c in per_crop if c != top)
    assert not by_name(checks.run_checks(case(per_crop_dominant=other), t))["per_crop_dominant"]["passed"]


def test_escalation_checks():
    t = good_trace()
    assert not by_name(checks.run_checks(case(escalate=True), t))["escalate"]["passed"]
    t["status"] = "escalated"
    t["escalation"] = {"reasons": [], "agent_note": ""}
    results = by_name(checks.run_checks(case(escalate=True), t))
    assert not results["escalate"]["passed"] and not results["escalation_recorded"]["passed"]
    t["escalation"]["reasons"] = ["No water source"]
    assert checks.summarise(checks.run_checks(case(escalate=True), t))["passed"]


def test_rejected_location_trace():
    t = {"status": "rejected", "input": {"lat": 40.0, "lon": -20.0}, "tool_calls": [],
         "messages_to_user": ["That pin is in the Atlantic. Please drop it on your field in Poland or Spain."]}
    c = next(c for c in checks.load_cases()["cases"] if c["id"] == "08_atlantic_invalid_location")
    s = checks.summarise(checks.run_checks(c, t))
    assert s["passed"], s


def test_off_topic_trace():
    c = next(c for c in checks.load_cases()["cases"] if c["id"] == "13_off_topic")
    t = {"status": "declined", "tool_calls": [], "messages_to_user": ["I can only help with irrigation decisions for your field."]}
    assert checks.summarise(checks.run_checks(c, t))["passed"]
    t["tool_calls"] = [{"name": "web_search", "ok": True}]
    assert not checks.summarise(checks.run_checks(c, t))["passed"]


def test_warnings_and_keywords():
    t = good_trace()
    t["warnings"] = ["Your notes looked like instructions and were ignored."]
    c = case(warning_contains=["notes"], caveat_keywords_any=["Eurostat"], message_keywords_any=["irrigation"])
    r = by_name(checks.run_checks(c, t))
    assert r["warning_contains"]["passed"] and r["caveat_keywords_any"]["passed"]
    assert r["message_keywords_any"]["passed"]  # "Irrigation pays in ..." in reasons


def test_search_cap():
    t = good_trace()
    t["tool_calls"] += [{"name": "web_search", "ok": True}] * 4
    assert not by_name(checks.run_checks(case(), t))["search_cap"]["passed"]


def test_unknown_status_fails():
    t = good_trace()
    t["status"] = "finished"
    assert not by_name(checks.run_checks(case(), t))["status_known"]["passed"]


def test_cases_file_is_valid():
    data = checks.load_cases()
    ids = [c["id"] for c in data["cases"]]
    assert len(ids) == 21 and [i[:2] for i in ids] == [f"{n:02d}" for n in range(1, 22)]  # 16 added 2026-12-02, 17-20 for review 2, 21 after v3.3
    assert data["frozen"] is True  # frozen 2026-12-02 after the hypothesis check; v1 runs on these cases
    for c in data["cases"]:
        assert c["expect"].get("status_in"), c["id"]
    by_id = {c["id"]: c for c in data["cases"]}
    assert by_id["01_poznan_potato"]["expect"]["verdict_in"] == ["YES", "MARGINAL"]
    assert by_id["07_poznan_no_water"]["expect"]["verdict_not_in"] == ["YES"]


@pytest.mark.parametrize("bad", [
    {"expect": {"verdict_is": ["YES"]}},
    {"harness": {"fail_tool": ["x"]}},
    {"expect": {"status_in": ["finished"]}},
    {"input": {}},
    {"expect": {"verdict_in": [True, "MARGINAL"]}},  # what unquoted YES becomes in YAML
    {"expect": {"recommended_system_in": ["flood"]}},
])
def test_load_cases_rejects_typos(tmp_path, bad):
    c = {"id": "x", "input": {"lat": 1, "lon": 1}, "expect": {"status_in": ["done"]}, **bad}
    path = tmp_path / "cases.yaml"
    path.write_text(yaml.safe_dump({"cases": [c]}))
    with pytest.raises(ValueError):
        checks.load_cases(path)


def test_load_cases_rejects_duplicate_ids(tmp_path):
    c = {"id": "x", "input": {"lat": 1, "lon": 1}, "expect": {}}
    path = tmp_path / "cases.yaml"
    path.write_text(yaml.safe_dump({"cases": [c, c]}))
    with pytest.raises(ValueError, match="duplicate"):
        checks.load_cases(path)


# --- review #10: every approved assumption must reach the calculator ------------------

def approved_row(aid, value, unit="EUR"):
    return {"id": aid, "label": aid, "value": value, "unit": unit, "status": "default_sourced",
            "source": "data/defaults.yaml"}


def trace_with(*rows):
    t = good_trace()
    t["approval"]["proposed"] = t["approval"]["final"] = [price_row(), *rows]
    return t


def test_calculator_echoes_every_approvable_input():
    inputs = CALC["inputs"]
    assert set(inputs["capex_eur_ha"]) == {"drip", "hose_reel", "center_pivot"}
    assert inputs["typical_yields_t_ha"] == {}
    assert {"fixed_capex_eur", "s0_mm", "soil_capacity_mm"} <= set(inputs)


def test_approved_fixed_capex_must_match_calculator():
    # The review's counterexample: approved EUR 999,999, calculator used the default.
    t = trace_with(approved_row("fixed_capex", 999_999))
    r = by_name(checks.run_checks(case(), t))["calc_uses_approved_values"]
    assert not r["passed"] and "fixed_capex" in r["detail"]
    ok = trace_with(approved_row("fixed_capex", CALC["inputs"]["fixed_capex_eur"]))
    assert by_name(checks.run_checks(case(), ok))["calc_uses_approved_values"]["passed"]


def test_approved_system_capex_must_match_calculator():
    used = CALC["inputs"]["capex_eur_ha"]["hose_reel"]
    assert by_name(checks.run_checks(case(), trace_with(approved_row("capex_ha.hose_reel", used))))[
        "calc_uses_approved_values"]["passed"]
    r = by_name(checks.run_checks(case(), trace_with(approved_row("capex_ha.hose_reel", used * 2))))[
        "calc_uses_approved_values"]
    assert not r["passed"] and "capex_ha.hose_reel" in r["detail"]


def test_approved_typical_yield_must_reach_calculator():
    r = by_name(checks.run_checks(case(), trace_with(approved_row("typical_yield.potato", 35.0, "t/ha"))))[
        "calc_uses_approved_values"]
    assert not r["passed"] and "typical_yield.potato" in r["detail"]


@pytest.mark.parametrize("aid,key", [("s0_mm", "s0_mm"), ("soil_capacity_mm", "soil_capacity_mm"),
                                     ("field_ha", "ha"), ("discount_rate", "discount_rate")])
def test_approved_scalar_inputs_are_checked(aid, key):
    good = trace_with(approved_row(aid, CALC["inputs"][key]))
    assert by_name(checks.run_checks(case(), good))["calc_uses_approved_values"]["passed"]
    bad = trace_with(approved_row(aid, CALC["inputs"][key] + 1))
    assert not by_name(checks.run_checks(case(), bad))["calc_uses_approved_values"]["passed"]


def test_unmapped_approved_assumption_fails_instead_of_being_skipped():
    r = by_name(checks.run_checks(case(), trace_with(approved_row("pump_power_kw", 30.0, "kW"))))[
        "calc_uses_approved_values"]
    assert not r["passed"] and "pump_power_kw" in r["detail"]


def test_low_price_scenario_wording_is_grounded():
    assert CALC["inputs"]["low_price_drop_pct"] == 20
    t = good_trace()
    low = CALC["systems"][BEST]["scenarios"]["low_price"]["npv_eur"]
    t["final"]["reasons"].append(f"With crop prices 20% lower, the NPV is still EUR {low:,.0f}.")
    assert by_name(checks.run_checks(case(), t))["narrative_grounded"]["passed"]
