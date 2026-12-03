"""UI view helpers on real saved traces (evals/results/v2): no Streamlit, no API."""
import json
import re
from pathlib import Path

import pytest

from agent import tools
from ui import access, view

V2 = Path(__file__).resolve().parent.parent / "evals" / "results" / "v2"


def trace(case_id: str) -> dict:
    return json.loads((V2 / f"{case_id}.json").read_text())["trace"]


T1, T2, T7, T16 = (trace(c) for c in ("01_poznan_potato", "02_poznan_rotation", "07_poznan_no_water",
                                      "16_slupsk_wetter_maize"))


def test_every_tool_has_a_farmer_label():
    for t in tools.TOOLS:
        line = view.step_log({"tool_calls": [{"name": t["name"], "ok": True, "input": {}, "result_summary": {}}]})[0]
        assert line["text"] != t["name"] and line["ok"]


def test_step_log_marks_failures_and_uses_tool_results():
    log = view.step_log(T1)
    assert len(log) == len(T1["tool_calls"]) and all(x["ok"] for x in log)
    assert any("1996–2025" in x["text"] for x in log)  # years from the weather tool result
    failed = view.step_log({"tool_calls": [{"name": "web_search", "ok": True, "input": {"crop": "sugar_beet"},
                                            "result_summary": {"ok": False, "error": "search disabled in this eval"}}]})
    assert failed[0]["ok"] is False and "disabled" in failed[0]["error"] and "sugar beet" in failed[0]["text"]


def test_headline_numbers_are_the_calculator_numbers():
    h = view.headline(T1)
    s = T1["calculator"]["systems"]["hose_reel"]
    assert h["system"] == "hose_reel" == T1["final"]["recommended_system"]
    assert (h["capex_eur"], h["npv_eur"], h["payback_years"]) == (
        s["capex_eur"], s["scenarios"]["historical"]["npv_eur"], s["scenarios"]["historical"]["payback_years"])
    assert h["water_m3_mean"] == s["scenarios"]["historical"]["water_m3_mean"]


def test_headline_handles_no_calculator_and_no_suitable_system():
    assert view.headline(T7) is None
    no_fit = {**T1, "final": {**T1["final"], "recommended_system": None},
              "calculator": {**T1["calculator"], "best_system_by_annualised_npv": None}}
    assert view.headline(no_fit) is None


def test_payback_text_says_never_or_beyond_the_life():
    h = view.headline(T16)
    assert view.payback_text(None) == "never"
    assert view.payback_text(h["payback_years"], h["lifetime_years"]).startswith("not within its")
    assert view.payback_text(1.1, 15) == "1.1 years"
    assert view.eur(-110687) == "EUR −110,687"


def test_scenario_table_has_every_system_and_scenario_from_the_calculator():
    rows = view.scenario_table(T2["calculator"])
    assert {r["System"] for r in rows} == {"Drip", "Hose-reel sprinkler", "Centre pivot"}
    names = view.scenario_names(T2["calculator"])
    assert names["low_price"] == "Prices 20% lower" and names["historical"] == "Past weather (1996–2025)"
    reel = next(r for r in rows if r["System"] == "Hose-reel sprinkler")
    assert reel["Total profit, future climate (EUR)"] == T2["calculator"]["systems"]["hose_reel"]["scenarios"]["future"]["npv_eur"]


def test_per_crop_table_only_for_rotations():
    assert view.per_crop_table(T1["calculator"], "hose_reel") == []
    rows = view.per_crop_table(T2["calculator"], "hose_reel")
    assert [r["Crop"] for r in rows] == ["Maize", "Potato", "Sugar beet"]
    per = T2["calculator"]["systems"]["hose_reel"]["scenarios"]["historical"]["per_crop"]
    assert rows[1]["Share of the profit"] == per["potato"]["share_of_total_benefit"]


def test_approval_rows_and_edits():
    rows = view.approval_rows(T1)
    assert rows[0]["id"] == "crop_price.potato" and rows[0]["From"] == "Official data"
    assert rows[0]["What"] == "Potato price"
    proposed = T1["approval"]["proposed"]
    values = {r["id"]: r["value"] for r in proposed}
    assert view.edits_from_table(proposed, values) == {}
    values["crop_price.potato"] = 250
    values["field_ha"] = float(values["field_ha"])  # same value, different type: not an edit
    assert view.edits_from_table(proposed, values) == {"crop_price.potato": 250.0}
    with pytest.raises(ValueError, match="enter a value"):
        view.edits_from_table(proposed, {**values, "electricity_price": None})


def test_sources_link_only_urls_seen_in_data():
    t = {**T1, "final": {**T1["final"], "sources": T1["final"]["sources"] + [
        {"title": "Made-up page", "url": "https://phish.example/login"},
        {"title": "Open-Meteo again", "url": "https://open-meteo.com/en/docs/historical-weather-api"}]}}
    out = view.sources(t)
    by_url = {s["url"]: s for s in out}
    assert by_url["https://open-meteo.com/en/docs/historical-weather-api"]["linked"]
    assert by_url["https://ec.europa.eu/eurostat/databrowser/view/apri_ap_crpouta/default/table"]["linked"]
    assert by_url["https://phish.example/login"]["linked"] is False
    assert len(out) == len(T1["final"]["sources"]) + 1  # duplicate dropped


@pytest.mark.parametrize("text", ["![x](http://tracker.example/p.png)", "[click](http://evil.example)",
                                  "costs $5 and $6", ":red[URGENT]", "# Heading", "<img src=x>"])
def test_md_escape_neutralises_markdown(text):
    out = view.md_escape(text)
    assert re.search(r"(?<!\\)[!\[\]()$#<>:]", out) is None  # every markdown character escaped
    assert out.replace("\\", "") == text  # same characters, only escaped


def test_case_7_escalation_note_passes_the_note_check():
    note = T7["escalation"]["agent_note"]
    assert view.agent_note(T7) == note  # its prices and pin come from tool results and the form
    bad = {**T7, "escalation": {**T7["escalation"], "agent_note": "The pump costs 12,345 EUR."}}
    assert view.agent_note(bad) is None


def test_place_candidates_from_the_last_lookup():
    t9 = trace("09_ambiguous_valencia")
    assert [c["region"] for c in view.place_candidates(t9)] == ["Valencia", "Galicia"]
    assert view.place_candidates(T1) == []


def test_live_mode_fails_closed_and_checks_the_passcode(monkeypatch):
    assert not access.live_configured() and not access.passcode_ok("anything")  # conftest: not configured
    monkeypatch.setenv("RAINCHECK_DEMO_PASSCODE", "correct horse")
    assert access.live_configured()
    assert access.passcode_ok("correct horse") and not access.passcode_ok("wrong") and not access.passcode_ok("")
    assert access.live_runs_left(0) == access.LIVE_RUNS_PER_SESSION and access.live_runs_left(9) == 0


def test_save_run_is_off_by_default_and_writes_trace_and_series(monkeypatch, tmp_path):
    from types import SimpleNamespace

    from ui import runtime
    state = SimpleNamespace(trace=T1, ctx=SimpleNamespace(calc_full={"series": {"historical": {}}}))
    assert runtime.save_run(state, "r1") is None  # conftest: RAINCHECK_SAVE_RUNS empty
    monkeypatch.setenv("RAINCHECK_SAVE_RUNS", str(tmp_path))
    path = runtime.save_run(state, "r1")
    saved = json.loads(path.read_text())
    assert path.name == "live_r1.json" and saved["trace"]["calculator"] == T1["calculator"]
    assert saved["series"] == {"historical": {}}
    assert runtime.save_run(None, "r2") is None
