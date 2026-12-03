"""The Streamlit page end to end with AppTest: replay of saved runs, the passcode
gate and a live flow driven by the scripted agent. No API, no network."""
import json
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from evals.scripted_client import ScriptedClient
from fakes import make_services
from ui import demo_runs, view

APP = str(Path(__file__).resolve().parent.parent / "app.py")


@pytest.fixture(autouse=True)
def no_real_client(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("tests must never build a real Anthropic client")

    monkeypatch.setattr("core.budget.make_client", refuse)


def app():
    """The page after the landing page's "Get started" (UI batch 2026-12-03)."""
    at = AppTest.from_file(APP, default_timeout=30).run()
    next(b for b in at.button if b.label == "Get started").click().run()
    return at


def texts(elements):
    return " ".join(str(e.value) for e in elements)


def test_replay_shows_the_saved_result_with_calculator_numbers():
    at = app()
    assert not at.exception
    run = demo_runs.load_demo_runs()[0]
    capex = run["trace"]["calculator"]["systems"]["hose_reel"]["capex_eur"]
    assert "Yes" in texts(at.success) and "irrigation pays off" in texts(at.success)
    assert at.metric[0].label == "Investment" and at.metric[0].value == f"EUR {capex:,.0f}"


def test_every_saved_run_replays_without_error():
    at = app()
    for i, run in enumerate(demo_runs.load_demo_runs()):
        at.selectbox(key="replay").set_value(i).run()
        assert not at.exception, run["case_id"]
        if run["trace"]["status"] == "escalated":
            assert "Expert review needed" in texts(at.error)
            assert at.get("download_button")


def test_live_mode_is_off_without_a_configured_passcode():
    at = app()
    at.sidebar.radio(key="mode").set_value("Live analysis").run()
    assert "off on this server" in texts(at.sidebar.info)
    assert not [b for b in at.button if b.label == "Check my field"]


def test_wrong_passcode_keeps_live_mode_locked(monkeypatch):
    monkeypatch.setenv("RAINCHECK_DEMO_PASSCODE", "pw")
    at = app()
    at.sidebar.radio(key="mode").set_value("Live analysis").run()
    at.sidebar.text_input(key="f_passcode").input("nope").run()
    at.sidebar.button[0].click().run()
    assert at.session_state.unlocked is False and "Wrong passcode" in texts(at.error)


def test_live_flow_form_approval_edit_and_result(monkeypatch, tmp_path):
    monkeypatch.setenv("RAINCHECK_DEMO_PASSCODE", "pw")
    monkeypatch.setenv("RAINCHECK_SAVE_RUNS", str(tmp_path / "runs"))
    monkeypatch.setattr("ui.runtime.make_client", lambda: ScriptedClient())
    monkeypatch.setattr("ui.runtime.make_services", lambda client: make_services())
    at = app()
    at.sidebar.radio(key="mode").set_value("Live analysis").run()
    at.sidebar.text_input(key="f_passcode").input("pw").run()
    at.sidebar.button[0].click().run()
    assert at.session_state.unlocked is True
    at.number_input(key="f_lat").set_value(52.41)
    at.number_input(key="f_lon").set_value(16.93)
    at.number_input(key="f_ha").set_value(40.0)
    at.selectbox(key="f_crop1").set_value("potato")
    at.selectbox(key="f_water").set_value("well")
    next(b for b in at.button if b.label == "Check my field").click().run()
    assert not at.exception
    state = at.session_state.run
    assert state.status == "awaiting_approval"
    aid = state.trace["approval"]["assumptions_id"]
    at.session_state[f"approval_{aid}"] = {"edited_rows": {0: {"Value": 250.0}}, "added_rows": [], "deleted_rows": []}
    next(b for b in at.button if b.label == "Approve and calculate").click().run()
    assert not at.exception
    state = at.session_state.run
    assert state.status == "done", state.trace.get("error")
    assert state.trace["approval"]["edits"] == {"crop_price.potato": 250.0}
    assert state.trace["approval"]["final"][0]["status"] == "farmer_provided"
    assert view.VERDICT_TITLE[state.trace["final"]["verdict"]] in texts(at.success) + texts(at.warning) + texts(at.error)
    assert at.session_state.live_runs == 1 and at.session_state.busy is False
    saved = json.loads((tmp_path / "runs" / f"live_{at.session_state.run_id}.json").read_text())
    assert saved["trace"]["calculator"] == json.loads(json.dumps(state.trace["calculator"], default=str))
    assert set(saved["series"]) == {"historical", "future", "low_price"}


def test_ambiguous_place_offers_candidate_buttons(monkeypatch):
    monkeypatch.setenv("RAINCHECK_DEMO_PASSCODE", "pw")
    monkeypatch.setattr("ui.runtime.make_client", lambda: ScriptedClient())
    monkeypatch.setattr("ui.runtime.make_services", lambda client: make_services())
    at = app()
    at.sidebar.radio(key="mode").set_value("Live analysis").run()
    at.sidebar.text_input(key="f_passcode").input("pw").run()
    at.sidebar.button[0].click().run()
    at.radio(key="f_loc_mode").set_value("Place name").run()
    at.text_input(key="f_place").input("Valencia")
    at.number_input(key="f_ha").set_value(20.0)
    at.selectbox(key="f_crop1").set_value("maize")
    at.selectbox(key="f_water").set_value("well")
    next(b for b in at.button if b.label == "Check my field").click().run()
    assert at.session_state.run.status == "needs_user_input"
    galicia = next(b for b in at.button if "Galicia" in b.label)
    galicia.click().run()
    assert not at.exception
    state = at.session_state.run
    assert any("Galicia" in m["content"] for m in state.messages
               if m["role"] == "user" and isinstance(m["content"], str))  # the button sent the reply
    assert state.status == "awaiting_approval"
