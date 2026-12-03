"""Regression tests for problems found in real use of the app (2026-12-03), one section
per problem. Each test failed before its fix. Offline: no network, no API.

1. Galicia potato, 100 ha: YES in every system, but the run escalated after two refused
   answers. The live re-run passed, so the refused text is unknown; offline, the check
   refused the true "pays back in under 1 year" (paybacks 0.3-0.5 years). Escalation
   reasons on screen are plain language.
"""
import pytest

from agent import loop
from core import guardrails

# ---------------------------------------------------------------- 1. Galicia: sub-year payback, plain reasons

# The calculator numbers of the live re-run (evals/results/live-ui/live_20261203T094430Z_galicia.json):
# pin 42.8, -7.9, 100 ha potato, well, Eurostat price 325.77 EUR/t.
GALICIA = {
    "best_system_by_annualised_npv": "hose_reel",
    "inputs": {"low_price_drop_pct": 20.0},
    "systems": {
        "drip": {"capex_eur": 123000, "lifetime_years": 12, "scenarios": {
            "historical": {"npv_eur": 3960898, "payback_years": 0.3, "mean_net_benefit_eur": 487115},
            "future": {"npv_eur": 4850758, "payback_years": 0.2},
            "low_price": {"npv_eur": 2978419, "payback_years": 0.3}}},
        "hose_reel": {"capex_eur": 184000, "lifetime_years": 15, "scenarios": {
            "historical": {"npv_eur": 4773218, "payback_years": 0.4, "mean_net_benefit_eur": 510409},
            "future": {"npv_eur": 5732414, "payback_years": 0.3},
            "low_price": {"npv_eur": 3635068, "payback_years": 0.5}}},
        "center_pivot": {"capex_eur": 206000, "lifetime_years": 25, "coverage": 0.78, "scenarios": {
            "historical": {"npv_eur": 5071066, "payback_years": 0.5, "mean_net_benefit_eur": 412808},
            "future": {"npv_eur": 6118619, "payback_years": 0.4},
            "low_price": {"npv_eur": 3902591, "payback_years": 0.6}}},
    },
}
FORM = {"lat": 42.8, "lon": -7.9, "ha": 100, "crops": ["potato"], "water_source": "well"}


def bad(text, calc=GALICIA):
    return guardrails.ungrounded_numbers(text, FORM, calc)


@pytest.mark.parametrize("text", [
    "The investment pays back in under 1 year.",
    "It pays back in less than 1 year in all three scenarios.",
    "The hose-reel pays back within 1 year.",
    "All three systems pay back in under 1 year (0.3 to 0.5 years).",
    "Even at 20% lower prices every system still pays back in under 1 year.",
    "The hose-reel pays back within 2 years even with prices 20% lower.",
    "The NPV is more than 4.7 million EUR in the historical climate.",
])
def test_1_true_bounds_on_galicia_numbers_are_grounded(text):
    """True upper and lower bounds ("under 1 year" for a 0.4-year payback) were refused:
    the check wanted the bound itself to equal a payback value."""
    assert bad(text) == []


@pytest.mark.parametrize("text, refused", [
    ("The investment pays back in under 1 year.", ["1"]),          # payback is 3.2 years below
    ("The hose-reel pays back within 1 year.", ["1"]),             # hose-reel 1.5, only drip is under 1
    ("The hose-reel NPV is more than 6 million EUR.", ["6 million EUR"]),  # only the pivot's (future) is
    ("The recommended system pays back in about 5 months.", ["5"]),       # a conversion: agent arithmetic
    ("The investment is 1,840 EUR per hectare.", ["1,840 EUR"]),           # a division: agent arithmetic
    ("The investment pays back in 1 year.", ["1"]),                # not a bound: must equal a payback
])
def test_1_false_bounds_and_agent_arithmetic_are_still_refused(text, refused):
    calc = GALICIA
    if "under 1 year" in text:
        calc = {"systems": {"hose_reel": {"scenarios": {"historical": {"payback_years": 3.2}}}}}
    elif "within 1 year" in text:
        calc = {"systems": {"drip": {"scenarios": {"historical": {"payback_years": 0.8}}},
                            "hose_reel": {"scenarios": {"historical": {"payback_years": 1.5}}}}}
    assert bad(text, calc) == refused


JARGON = ("consistency", "automatic check", "unverified default", "confidence is low", "default_unverified")


def test_1_escalation_reasons_are_plain_language():
    rows = [{"id": "crop_price.potato", "label": "Crop price: potato", "status": "default_unverified"},
            {"id": "electricity_price", "label": "Electricity price", "status": "default_unverified"}]
    reasons = guardrails.escalation_reasons(water_source="well", ha=100, approved_rows=rows, consistency_failures=2)
    reasons += [loop.MESSAGE_CHECK_FAILED]
    from agent import tools
    reasons += [tools.LOW_CONFIDENCE]
    text = " ".join(reasons).lower()
    assert not [j for j in JARGON if j in text], reasons
    assert "potato price" in text and "electricity price" in text and "advisor" in text


# ---------------------------------------------------------------- 2. Tarragona: place in a chat reply, turn budget

import re  # noqa: E402

from agent import tools  # noqa: E402
from core import weather  # noqa: E402
from evals.scripted_client import SequenceClient, text_block, tool_block  # noqa: E402
from fakes import make_services  # noqa: E402
from ui import view  # noqa: E402

# What Open-Meteo returned on 2026-12-03 (data/cache): a name with its province finds nothing.
OPEN_METEO = {
    "la riera de gaia": {"name": "la Riera de Gaià", "admin1": "Catalonia", "admin2": "Tarragona", "country_code": "ES",
                         "latitude": 41.16667, "longitude": 1.36667, "population": None, "feature_code": "PPL"},
    "tarragona": {"name": "Tarragona", "admin1": "Catalonia", "admin2": "Tarragona", "country_code": "ES",
                  "latitude": 41.11905, "longitude": 1.24544, "population": 141542, "feature_code": "PPLA2"},
}
LOOKUPS = []


def open_meteo_fetch(url, params, **kw):
    LOOKUPS.append(params["name"])
    hit = OPEN_METEO.get(weather._norm(params["name"])) if params["countryCode"] == "ES" else None
    return {"ok": True, "data": {"results": [hit]} if hit else {"generationtime_ms": 0.1}}


def tarragona_services():
    s = make_services()
    s.geocode = lambda name: weather.geocode(name, fetch=open_meteo_fetch)
    return s


def turn(*calls, prefix="t"):
    return [tool_block(name, inp, f"{prefix}{i}") for i, (name, inp) in enumerate(calls)]


CHAT = {"message": "Does irrigation pay off on my potato field?"}
REPLY = "Tarragona, La Riera de Gaià. 100 ha of potatoes, water from a well."
FIELD = {"place_name": "Tarragona, La Riera de Gaià", "ha": 100, "crops": ["potato"], "water_source": "well"}
ASK = [text_block("Where is the field, how many hectares is it, which crops and which water source?")]
DATA = [("get_weather_history", {"location_id": "c1"}), ("get_climate_projection", {}),
        ("get_official_crop_prices", {}), ("get_energy_price", {})]
APPROVE = ("request_user_approval", {"crop_prices": [{"crop": "potato", "choice": "official", "finding_id": None}]})


@pytest.mark.parametrize("name", ["Tarragona, La Riera de Gaià", "La Riera de Gaià, Tarragona",
                                  "La Riera de Gaià (Tarragona)", "La Riera de Gaià"])
def test_2_geocode_finds_a_place_written_with_its_province(name):
    r = weather.geocode(name, fetch=open_meteo_fetch)
    assert r["ok"] and [c["name"] for c in r["candidates"]] == ["la Riera de Gaià"], r
    assert r["exact_match"] and not r["ambiguous"]


def test_2_geocode_with_a_province_that_confirms_nothing_stays_ambiguous():
    r = weather.geocode("Tarragona, Xyzzy", fetch=open_meteo_fetch)
    assert [c["name"] for c in r["candidates"]] == ["Tarragona"]
    assert weather.geocode("Xyzzy, Qwerty", fetch=open_meteo_fetch)["candidates"] == []


def test_2_chat_reply_with_a_place_uses_the_form_lookup_and_reaches_approval():
    """The real run: chat question, the agent asks, the farmer replies with the place and the
    field. Before the fix a chat run had no way to set the field and the lookup missed the place."""
    client = SequenceClient([ASK, turn(("set_field_details", FIELD)), turn(*DATA, prefix="d"), turn(APPROVE, prefix="a")])
    state = loop.start_run(CHAT, client=client, services=tarragona_services())
    assert state.status == "needs_user_input"
    state = loop.resume_with_reply(state, REPLY)
    assert state.status == "awaiting_approval", state.trace.get("error") or state.trace["tool_calls"]
    assert (state.ctx.lat, state.ctx.lon, state.ctx.country) == (41.1667, 1.3667, "ES")
    assert state.trace["input"]["ha"] == 100 and state.trace["input"]["crops"] == ["potato"]
    assert state.trace["input"]["field_from_chat"] is True
    assert any(r["id"] == "field_ha" and r["value"] == 100 for r in state.trace["approval"]["proposed"])
    assert "from your messages" in state.trace["approval"]["notes"][0]
    assert view.place_candidates(state.trace)[0]["name"] == "la Riera de Gaià"


def test_2_chat_run_must_set_the_field_before_other_tools():
    client = SequenceClient([turn(("get_weather_history", {})), ASK])
    state = loop.start_run(CHAT, client=client, services=tarragona_services())
    first = state.trace["tool_calls"][0]
    assert not first["ok"] and "set_field_details" in first["result_summary"]["error"]


def test_2_chat_field_numbers_must_be_written_by_the_farmer():
    client = SequenceClient([ASK, turn(("set_field_details", {**FIELD, "ha": 150})), ASK])
    state = loop.start_run(CHAT, client=client, services=tarragona_services())
    state = loop.resume_with_reply(state, REPLY)
    call = state.trace["tool_calls"][0]
    assert not call["ok"] and state.ctx.chat_only and "ha" not in state.trace["input"]


def test_2_form_field_cannot_be_replaced_from_chat():
    form = {"lat": 41.17, "lon": 1.37, "ha": 20, "crops": ["maize"], "water_source": "well"}
    client = SequenceClient([turn(("set_field_details", FIELD)), ASK])
    state = loop.start_run(form, client=client, services=tarragona_services())
    assert not state.trace["tool_calls"][0]["ok"] and state.ctx.form["ha"] == 20


@pytest.mark.parametrize("start_form, first_turns", [
    (CHAT, [ASK, turn(("set_field_details", {**FIELD, "place_name": "Xyzzy"}))]),
    ({"place_name": "Xyzzy", "ha": 100, "crops": ["potato"], "water_source": "well"},
     [turn(("geocode_location", {"place_name": "Xyzzy"}))]),
])
def test_2_place_not_found_asks_for_a_map_pin_instead_of_asking_again(start_form, first_turns):
    data = [(n, {}) for n, _ in DATA]  # the pin is the location: no location_id
    client = SequenceClient(first_turns + [turn(*data, prefix="d"), turn(APPROVE, prefix="a")])
    state = loop.start_run(start_form, client=client, services=tarragona_services())
    if state.status == "needs_user_input":
        state = loop.resume_with_reply(state, "Xyzzy. 100 ha of potatoes, water from a well.")
    assert state.status == "needs_location" and len(client.calls) == len(first_turns)  # no model turn spent
    assert "map" in state.trace["messages_to_user"][-1]
    with pytest.raises(ValueError):
        loop.resume_with_pin(state, 48.85, 2.35)  # Paris: not Poland or Spain
    assert state.status == "needs_location"
    state = loop.resume_with_pin(state, 41.17, 1.37)
    assert state.status == "awaiting_approval", state.trace.get("error") or state.trace["tool_calls"]
    assert (state.ctx.lat, state.ctx.lon, state.ctx.country) == (41.17, 1.37, "ES")
    assert state.trace["input"]["lat"] == 41.17


def test_2_clarification_rounds_do_not_use_up_the_turn_budget():
    """Three rounds of five turns each before the farmer answers (15 in all) used to hit the
    12-turn cap; each round now has its own budget."""
    refused = ("set_field_details", {**FIELD, "ha": 150})  # not what the farmer wrote: refused
    responses = []
    for r in range(3):
        responses += [turn(refused, prefix=f"r{r}{i}") for i in range(4)] + [ASK]
    client = SequenceClient(responses + [turn(("set_field_details", FIELD)), turn(*DATA, prefix="d"),
                                         turn(APPROVE, prefix="a")])
    state = loop.start_run(CHAT, client=client, services=tarragona_services())
    for _ in range(3):
        assert state.status == "needs_user_input", state.trace.get("error")
        state = loop.resume_with_reply(state, REPLY)
    assert state.status == "awaiting_approval", state.trace.get("error")
    assert state.trace["turns"] == 18 > loop.MAX_TURNS


def test_2_one_round_is_still_capped_and_the_error_is_plain_language():
    client = SequenceClient([turn(("get_energy_price", {}), prefix=f"e{i}") for i in range(20)])
    state = loop.start_run({"lat": 52.41, "lon": 16.93, "ha": 40, "crops": ["potato"], "water_source": "well"},
                           client=client, services=make_services())
    assert state.status == "error" and "turn limit" in state.trace["error"]  # technical, for the evals
    shown = view.error_text(state.trace)
    assert shown == state.trace["error_message"]
    assert not re.search(r"turn limit|\d|max_tokens|Error\b", shown), shown


@pytest.mark.parametrize("error", ["turn limit reached (12 turns)", "model call failed: APIStatusError: 529",
                                   "the reply hit max_tokens (8000)", "budget cap: spent 9.01 of 9.00"])
def test_2_saved_traces_without_a_plain_message_still_show_plain_language(error):
    shown = view.error_text({"status": "error", "error": error})
    assert not re.search(r"turn limit|\d|max_tokens|Error\b|budget cap", shown), shown


def _live_app(monkeypatch, client, services):
    from streamlit.testing.v1 import AppTest
    from pathlib import Path
    monkeypatch.setenv("RAINCHECK_DEMO_PASSCODE", "pw")
    monkeypatch.setattr("ui.runtime.make_client", lambda: client)
    monkeypatch.setattr("ui.runtime.make_services", lambda c: services)
    at = AppTest.from_file(str(Path(__file__).resolve().parent.parent / "app.py"), default_timeout=30).run()
    at.sidebar.radio(key="mode").set_value("Live analysis").run()
    at.sidebar.text_input(key="f_passcode").input("pw").run()
    at.sidebar.button[0].click().run()
    next(b for b in at.button if b.label == "Get started").click().run()
    return at


def _start_chat(at, text):
    """Start a run from a chat message. The page no longer offers a question box (UI batch 2026-12-03),
    but the backend keeps the chat path (eval case 13): queue it as the box did."""
    at.session_state["pending"] = {"action": "start", "form": {"message": text}}
    at.session_state["busy"] = True
    return at.run()


def _texts(elements):
    return " ".join(str(e.value) for e in elements)


def test_2_app_chat_reply_place_not_found_shows_the_map_and_continues_with_the_pin(monkeypatch):
    data = [(n, {}) for n, _ in DATA]
    client = SequenceClient([ASK, turn(("set_field_details", {**FIELD, "place_name": "Xyzzy"})),
                             turn(*data, prefix="d"), turn(APPROVE, prefix="a")])
    at = _start_chat(_live_app(monkeypatch, client, tarragona_services()), "Does irrigation pay off on my potato field?")
    assert at.session_state.run.status == "needs_user_input"
    at.text_input(key="f_reply").input("Xyzzy. 100 ha of potatoes, water from a well.")
    next(b for b in at.button if b.label == "Send").click().run()
    assert not at.exception and at.session_state.run.status == "needs_location"
    assert "map" in _texts(at.markdown) and [b for b in at.button if b.label == "Use this pin"]
    at.number_input(key="f_lat").set_value(48.85)  # Paris
    at.number_input(key="f_lon").set_value(2.35)
    next(b for b in at.button if b.label == "Use this pin").click().run()
    assert at.session_state.run.status == "needs_location" and "Poland or Spain" in _texts(at.error)
    at.number_input(key="f_lat").set_value(41.17)
    at.number_input(key="f_lon").set_value(1.37)
    next(b for b in at.button if b.label == "Use this pin").click().run()
    assert not at.exception and at.session_state.run.status == "awaiting_approval"


def test_2_app_shows_a_stopped_run_in_plain_language(monkeypatch):
    client = SequenceClient([turn(("get_energy_price", {}), prefix=f"e{i}") for i in range(20)])
    at = _live_app(monkeypatch, client, make_services())
    at.number_input(key="f_lat").set_value(52.41)
    at.number_input(key="f_lon").set_value(16.93)
    at.number_input(key="f_ha").set_value(40.0)
    at.selectbox(key="f_crop1").set_value("potato")
    at.selectbox(key="f_water").set_value("well")
    next(b for b in at.button if b.label == "Check my field").click().run()
    assert at.session_state.run.status == "error"
    shown = _texts(at.error)
    assert "too many steps" in shown and "turn limit" not in shown and "12" not in shown


# ---------------------------------------------------------------- 3. Typical yield is optional

from agent import prompts  # noqa: E402


def test_3_system_prompt_says_the_typical_yield_is_optional():
    """The Tarragona chat run said it could not calculate without a typical yield. The prompt
    named the yield only as something that locks the calculator when implausible."""
    p = prompts.SYSTEM_PROMPT
    assert "The typical yield is optional" in p
    rule = next(line for line in p.splitlines() if "The typical yield is optional" in line)
    assert "default" in rule and "never ask for it" in rule and "never say" in rule
    step0 = next(line for line in p.splitlines() if line.startswith("0. "))
    assert "not the typical yield" in step0


def test_3_code_never_asks_for_a_yield_it_does_not_need():
    form = {"lat": 52.41, "lon": 16.93, "ha": 40, "crops": ["potato"], "water_source": "well"}
    state = loop.start_run(form, client=SequenceClient([ASK]), services=make_services())
    assert "typical yield: not given (default yields are used)" in state.messages[0]["content"]
    schema = next(t for t in tools.TOOLS if t["name"] == "set_field_details")["input_schema"]
    assert "typical_yields" not in schema["required"]


# ---------------------------------------------------------------- 4. Markdown in agent text

def shown(markdown_source: str) -> str:
    """What st.markdown displays for escaped text: every backslash escape resolved."""
    return re.sub(r"\\(.)", r"\1", markdown_source.replace("  \n", "\n"))


@pytest.mark.parametrize("text, plain", [
    ("**YES**: the **hose-reel** pays back in __0.4 years__.", "YES: the hose-reel pays back in 0.4 years."),
    ("NPV is ***4,773,218 EUR*** in the *historical* climate.", "NPV is 4,773,218 EUR in the historical climate."),
    ("## Verdict\n- drip\n* hose-reel\n1. pivot", "Verdict\n• drip\n• hose-reel\n1. pivot"),
    ("Use `apri_ap_crpouta` (Eurostat) for sugar_beet.", "Use apri_ap_crpouta (Eurostat) for sugar_beet."),
    ("See [the table](https://ec.europa.eu/x) and ![chart](https://evil.example/p.png).", "See the table and chart."),
    ("**Unclosed bold and 2 * 3 stays", "Unclosed bold and 2 * 3 stays"),
])
def test_4_agent_markdown_is_stripped_not_shown(text, plain):
    out = view.agent_markdown(text)
    assert shown(out) == plain
    assert "**" not in shown(out)


def test_4_stripped_text_stays_escaped():
    out = view.agent_markdown("<img src=x onerror=alert(1)> [x](javascript:alert(1)) # $x$ | a | :red[hi]")
    for ch in "<>[]()#$|:":  # every markdown or HTML special is still escaped
        assert re.search(rf"(?<!\\){re.escape(ch)}", out) is None, ch


def test_4_app_shows_agent_questions_without_literal_asterisks(monkeypatch):
    client = SequenceClient([[text_block("**Where** is your field? Please give its *size* in ha.")]])
    at = _live_app(monkeypatch, client, make_services())  # the question now comes after the form
    at.number_input(key="f_lat").set_value(52.41)
    at.number_input(key="f_lon").set_value(16.93)
    at.number_input(key="f_ha").set_value(40.0)
    next(b for b in at.button if b.label == "Check my field").click().run()
    body = next(m.value for m in at.markdown if "Where" in m.value)
    assert shown(body) == "Where is your field? Please give its size in ha."
