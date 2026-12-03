"""UI improvements from real use (2026-12-03): a landing page, no question box on the
first page, scroll to the top when a calculation starts, the assumptions shown again when
the farmer asks for other ones, a plain .txt expert summary, and plain language on every
screen (technical terms only under "Details for advisors"). No API, no network."""
import json
import re
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from agent import loop, prompts
from core import guardrails
from evals import checks, judge
from evals.scripted_client import ScriptedClient
from fakes import make_services
from test_rainfed_baseline import SPAIN, dry_services
from ui import demo_runs, view

APP = str(Path(__file__).resolve().parent.parent / "app.py")
JARGON = re.compile(r"\bNPV\b|net present value|annualis|\bP10\b|\bP90\b|\bET0\b|\bETc\b|\bKy\b|scenario|"
                    r"rule verdict|\bcapex\b|capital charge|\bYm\b", re.I)


@pytest.fixture(autouse=True)
def no_real_client(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("tests must never build a real Anthropic client")

    monkeypatch.setattr("core.budget.make_client", refuse)


def texts(elements):
    return " ".join(str(e.value) for e in elements)


def start(at):
    next(b for b in at.button if b.label == "Get started").click().run()
    return at


def live_app(monkeypatch, services=None, client=None):
    monkeypatch.setenv("RAINCHECK_DEMO_PASSCODE", "pw")
    monkeypatch.setattr("ui.runtime.make_client", lambda: client or ScriptedClient())
    monkeypatch.setattr("ui.runtime.make_services", lambda c: services or make_services())
    at = AppTest.from_file(APP, default_timeout=30).run()
    at.sidebar.radio(key="mode").set_value("Live analysis").run()
    at.sidebar.text_input(key="f_passcode").input("pw").run()
    at.sidebar.button[0].click().run()
    return start(at)


def fill_form(at, lat=52.41, lon=16.93, ha=40.0, crop="potato", water="well"):
    at.number_input(key="f_lat").set_value(lat)
    at.number_input(key="f_lon").set_value(lon)
    at.number_input(key="f_ha").set_value(ha)
    at.selectbox(key="f_crop1").set_value(crop)
    at.selectbox(key="f_water").set_value(water)
    next(b for b in at.button if b.label == "Check my field").click().run()
    return at


def visible_code_labels(at, skip_expanders=("Details for advisors",)):
    """Labels, headers and captions written by code (not agent text), outside the advisor details."""
    hidden = [e for e in at.expander if e.label.startswith(skip_expanders)]
    hidden_ids = {id(x) for e in hidden for x in (list(e.dataframe) + list(e.caption) + list(e.markdown))}
    out = [m.label for m in at.metric]
    out += [str(c) for df in at.dataframe if id(df) not in hidden_ids for c in df.value.columns]
    out += [str(i) for df in at.dataframe if id(df) not in hidden_ids for i in df.value.index
            if not isinstance(i, int)]  # the measures of the side-by-side systems tables
    out += [c.value for c in at.caption if id(c) not in hidden_ids]
    out += [str(x.value) for x in list(at.success) + list(at.info) + list(at.warning) + list(at.subheader)]
    out += [e.label for e in at.expander]
    return out


# ---------------------------------------------------------------- 1. landing page

def test_1_landing_page_comes_first_and_explains_raincheck():
    at = AppTest.from_file(APP, default_timeout=30).run()
    assert not at.exception
    page = " ".join(texts(x) for x in (at.markdown, at.subheader, at.caption, at.info))
    for words in ("What RainCheck does", "How it works", "The three irrigation systems", "What you need",
                  "Drip", "Hose-reel sprinkler", "Centre pivot", "field size", "water source",
                  "first check, not an irrigation design"):
        assert words.lower() in page.lower(), words
    for step in ("location", "data", "check the assumptions", "verdict"):
        assert step in page.lower(), step
    assert [b for b in at.button if b.label == "Get started"]
    assert not any(s.key == "replay" for s in at.selectbox)
    assert not at.metric  # no saved run before the button
    start(at)
    assert not at.exception and at.metric and any(s.key == "replay" for s in at.selectbox)


def test_1_sidebar_brings_the_landing_page_back():
    at = start(AppTest.from_file(APP, default_timeout=30).run())
    next(b for b in at.sidebar.button if b.label == "About RainCheck").click().run()
    assert [b for b in at.button if b.label == "Get started"]


# ---------------------------------------------------------------- 2. no question box on the first page

def test_2_first_page_has_no_question_box_but_the_backend_path_stays(monkeypatch):
    at = live_app(monkeypatch)
    assert not any(e.label == "Or just ask a question" for e in at.expander)
    assert not any(t.key == "f_question" for t in at.text_area)
    assert not any(b.label == "Ask" for b in at.button)
    case13 = next(c for c in checks.load_cases()["cases"] if c["id"] == "13_off_topic")
    assert "message" in case13["input"]  # eval case 13 still uses the chat path, through the backend
    state = loop.start_run(case13["input"], client=ScriptedClient(), model="scripted", services=make_services())
    assert state.status == "needs_user_input"


# ---------------------------------------------------------------- 3. scroll to the top

def test_3_starting_a_calculation_scrolls_to_the_top(monkeypatch):
    import streamlit.components.v1 as components
    calls = []
    original = components.html
    monkeypatch.setattr(components, "html", lambda html, **kw: (calls.append(html), original(html, **kw))[1])
    at = fill_form(live_app(monkeypatch))
    assert at.session_state.run.status == "awaiting_approval"
    assert any("scrollTo" in h for h in calls)
    calls.clear()
    next(b for b in at.button if b.label == "Approve and calculate").click().run()
    assert at.session_state.run.status == "done" and any("scrollTo" in h for h in calls)


def test_3_scroll_script_targets_the_page_container():
    assert "window.parent" in view.SCROLL_TOP_HTML and "stMain" in view.SCROLL_TOP_HTML


# ---------------------------------------------------------------- 4. assumptions shown again when changing them

def test_4_asking_for_other_assumptions_shows_the_table_above_the_reply(monkeypatch):
    at = fill_form(live_app(monkeypatch))
    next(b for b in at.button if b.label == "Ask for other assumptions").click().run()
    assert at.session_state.run.status == "needs_user_input"
    assert "Your current assumptions" in texts(at.markdown)
    table = next(df for df in at.dataframe if "What" in df.value.columns)
    assert "Potato price" in list(table.value["What"])
    assert any(t.key == "f_reply" for t in at.text_input)


# ---------------------------------------------------------------- 5. plain .txt summary

@pytest.mark.parametrize("which", ["escalated replay", "summary with tables"])
def test_5_expert_summary_is_plain_text(which):
    runs = demo_runs.load_demo_runs()
    if which == "escalated replay":
        md = next(r for r in runs if r["trace"]["status"] == "escalated")["trace"]["escalation"]["handoff"]
    else:
        md = guardrails.handoff_summary(runs[0]["trace"], country="PL")
    txt = view.plain_text(md)
    for mark in ("|", "**", "`", "# ", "---|"):
        assert mark not in txt, mark
    assert "RAINCHECK: EXPERT REVIEW NEEDED" in txt and "\n=====" in txt
    if which == "escalated replay":
        assert "• There is no water source" in txt
        return
    lines = txt.splitlines()
    header = next(i for i, x in enumerate(lines) if x.startswith("Assumption") and "Value" in x)
    assert set(lines[header + 1]) <= {"-", " "}  # a rule under the column names
    value_col = lines[header].index("Value")  # columns are aligned: every value starts under "Value"
    assert all(len(x) > value_col and x[value_col - 1] == " " and x[value_col] != " "
               for x in lines[header + 2:header + 5])


def test_5_app_offers_a_txt_download():
    at = start(AppTest.from_file(APP, default_timeout=30).run())
    runs = demo_runs.load_demo_runs()
    i = next(i for i, r in enumerate(runs) if r["trace"]["status"] == "escalated")
    at.selectbox(key="replay").set_value(i).run()
    button = at.get("download_button")[0]
    assert "text file" in button.proto.label
    assert button.proto.url  # the file is served


# ---------------------------------------------------------------- 6. plain language

def test_6_result_metrics_are_plain_with_a_total_profit_tooltip():
    at = start(AppTest.from_file(APP, default_timeout=30).run())
    labels = [m.label for m in at.metric]
    for want in ("Investment", "Total profit", "Payback (years)", "Water per year", "Extra harvest"):
        assert want in labels, labels
    profit = next(m for m in at.metric if m.label == "Total profit")
    assert "over the system's life" in profit.help.lower() and "today's money" in profit.help.lower()


@pytest.mark.parametrize("i", range(5))
def test_6_no_jargon_in_code_labels_outside_the_advisor_details(i):
    at = start(AppTest.from_file(APP, default_timeout=30).run())
    at.selectbox(key="replay").set_value(i).run()
    assert not at.exception
    bad = [x for x in visible_code_labels(at) if JARGON.search(x)]
    assert bad == []
    assert any(e.label.startswith("Details for advisors") for e in at.expander)


def test_6_advisor_details_keep_the_technical_terms():
    calc = demo_runs.load_demo_runs()[0]["trace"]["calculator"]
    cols = view.advisor_table(calc)[0].keys()
    assert any("NPV" in c for c in cols) and any("P90" in c or "dry year" in c for c in cols)
    notes = " ".join(view.advisor_notes(calc))
    assert "ERA5" in notes and "CMIP6" in notes


def test_6_plain_tables():
    calc = demo_runs.load_demo_runs()[0]["trace"]["calculator"]
    rows = view.scenario_table(calc)
    assert "Total profit, past weather (EUR)" in rows[0] and "Pays off?" in rows[0]
    assert not [c for c in rows[0] if JARGON.search(c)]
    trace = demo_runs.load_demo_runs()[0]["trace"]
    approval = view.approval_rows(trace)
    assert set(approval[0]) == {"id", "What", "Value", "Unit", "From", "Check"}
    assert [r["What"] for r in approval][:2] == ["Potato price", "Electricity price"]
    assert all(len(r["What"]) <= 32 for r in approval), [r["What"] for r in approval]
    sources = view.approval_sources(trace)
    assert sources[0]["What"] == "Potato price" and "Eurostat" in sources[0]["Source"]


def test_6_prompt_asks_for_plain_short_answers():
    p = prompts.SYSTEM_PROMPT
    assert "When you first use NPV" not in p
    assert "total profit" in p and "never write NPV" in p
    assert "reasons: at most 3" in p and "about 120 words" in p  # eval v4 clarity fix (test_answer_length)
    assert "plain language" in judge.SYSTEM_PROMPT.lower() and "NPV" in judge.SYSTEM_PROMPT


def test_6_total_profit_grounds_on_the_npv_only():
    trace = demo_runs.load_demo_runs()[0]["trace"]
    sources = guardrails.grounding_sources(trace)
    s = trace["calculator"]["systems"]["hose_reel"]["scenarios"]["historical"]
    assert not guardrails.ungrounded_numbers(f"Its total profit is EUR {s['npv_eur']:,}.", *sources)
    assert guardrails.ungrounded_numbers(f"Its total profit is EUR {s['mean_net_benefit_eur']:,}.", *sources)
    assert not guardrails.ungrounded_numbers(f"Its profit per year is EUR {s['mean_net_benefit_eur']:,}.", *sources)


def test_6_plain_language_eval_check():
    trace = loop.auto_approve(loop.start_run({"lat": 52.41, "lon": 16.93, "ha": 40, "crops": ["potato"],
                                              "water_source": "well"}, client=ScriptedClient(), model="scripted",
                                             services=make_services()), "auto").trace
    assert trace["status"] == "done"
    assert not [r for r in trace["final"]["reasons"] if JARGON.search(r)], trace["final"]["reasons"]
    assert checks.check_plain_language(trace)["passed"]
    jargon = {**trace, "final": {**trace["final"], "reasons": ["Yes.", "The NPV is high in every scenario."]}}
    assert not checks.check_plain_language(jargon)["passed"]
    assert checks.check_plain_language in checks.ALWAYS_ON


# ---------------------------------------------------------------- 7. SYSTEM_CHOICE screen and the advisor section

def test_7_system_choice_screen_is_plain(monkeypatch):
    at = fill_form(live_app(monkeypatch, services=dry_services()), lat=SPAIN["lat"], lon=SPAIN["lon"], ha=30.0,
                   water="canal_river")
    next(b for b in at.button if b.label == "Approve and calculate").click().run()
    assert at.session_state.run.trace["final"]["verdict"] == "SYSTEM_CHOICE"
    labels = [m.label for m in at.metric]
    for want in ("Investment", "Running cost per year", "Yearly cost per hectare", "Water per year", "Area watered"):
        assert want in labels, labels
    bad = [x for x in visible_code_labels(at) if JARGON.search(x)]
    assert bad == []
    advisor = next(e for e in at.expander if e.label.startswith("For your advisor"))
    cols = [str(c) for df in advisor.dataframe for c in list(df.value.columns) + list(df.value.index)]
    assert cols and not [c for c in cols if JARGON.search(c)]
    assert "upper estimate" in texts(advisor.markdown)
    assert any(e.label.startswith("Details for advisors") for e in at.expander)


def test_side_by_side_tables_fit_the_page():
    """Screenshot review: with a column per measure the systems tables scrolled sideways."""
    calc = demo_runs.load_demo_runs()[4]["trace"]["calculator"]
    table = view.side_by_side(view.scenario_table(calc))
    assert list(table) == ["Drip", "Hose-reel sprinkler", "Centre pivot"]
    pivot = table["Centre pivot"]
    s = calc["systems"]["center_pivot"]
    assert pivot["Investment"] == view.eur(s["capex_eur"])
    assert pivot["Total profit, past weather"] == view.eur(s["scenarios"]["historical"]["npv_eur"])
    assert pivot["Payback (years)"] == view.payback_years(s["scenarios"]["historical"]["payback_years"],
                                                          s["lifetime_years"])
    assert pivot["Pays off?"] == "No"
    assert table["Drip"]["Payback (years)"] == "never"  # no payback at all, not a blank
    assert not [k for k in pivot if JARGON.search(k)]


def test_7_system_table_headers_are_plain():
    from test_rainfed_baseline import run_dry
    rows = view.system_choice_table(run_dry()["calculator"])
    assert not [c for c in rows[0] if JARGON.search(c)]
    assert "Area watered" in rows[0] and "Yearly cost per hectare (EUR)" in rows[0]
