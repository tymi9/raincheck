"""Open-Meteo's free tier counts a 30-year request as about 780 calls, so one new location uses about 3,000
of the 5,000/hour and 10,000/day free limits. When a weather or climate download is rate-limited (HTTP 429)
and the one retry after 61 s also fails, the run stops at once: no more model turns, no more downloads.
The farmer reads a plain message and gets the eval pins that are already in the weather cache as
one-click buttons. While a download runs the step log says so. No network, no API."""
from datetime import date

import pytest

from agent import loop, tools
from core import http, weather
from evals import checks
from evals.scripted_client import ScriptedClient, SequenceClient, text_block
from fakes import make_services
from test_loop import DATA_TURN, POZNAN, turn
from test_ui_plain import fill_form, live_app, texts
from test_weather import daily_series
from ui import ready, view

LIMIT = "HTTP 429: Minutely API request limit exceeded. Please try again in one minute."
KRAKOW = (50.06, 19.94)  # a new location, not in the cache


# ---------------------------------------------------------------- core: weather and climate report the limit

def test_a_rate_limited_history_says_so():
    r = weather.get_history(52.4, 16.9, fetch=lambda *a, **k: {"ok": False, "error": LIMIT, "status": 429})
    assert r == {"ok": False, "error": f"ERA5 history unavailable: {LIMIT}", "rate_limited": True}


def test_other_failures_are_not_a_rate_limit():
    r = weather.get_history(52.4, 16.9, fetch=lambda *a, **k: {"ok": False, "error": "HTTP 502: bad", "status": 502})
    assert "rate_limited" not in r
    r = weather.get_projection(52.4, 16.9, {}, fetch=lambda *a, **k: {"ok": False, "error": "timed out", "status": None})
    assert "rate_limited" not in r


def _climate_daily(models_with_et0=weather.CLIMATE_MODELS):
    times, p, e = daily_series(1995, 2050)
    daily = {"time": times}
    for m in weather.CLIMATE_MODELS:
        daily[f"precipitation_sum_{m}"] = p
        daily[f"et0_fao_evapotranspiration_sum_{m}"] = e if m in models_with_et0 else [None] * len(times)
    return daily


def test_a_rate_limited_projection_says_so_for_either_request():
    r = weather.get_projection(52.4, 16.9, {}, fetch=lambda *a, **k: {"ok": False, "error": LIMIT, "status": 429})
    assert r["ok"] is False and r["rate_limited"] is True

    first = _climate_daily(models_with_et0=weather.CLIMATE_MODELS[:1])  # the others need the temperature request

    def fetch(url, params, **kw):
        if "temperature" in params["daily"]:
            return {"ok": False, "error": LIMIT, "status": 429}
        return {"ok": True, "data": {"daily": first}}

    hist = {y: {m: (60.0, 90.0) for m in range(1, 13)} for y in range(1996, 2026)}
    r = weather.get_projection(52.4, 16.9, hist, fetch=fetch)
    assert r["ok"] is False and r["rate_limited"] is True  # never silently fewer climate models


# ---------------------------------------------------------------- core: the cache, without the network

def test_cache_only_fetch_reads_the_cache_and_never_the_network(monkeypatch):
    monkeypatch.setattr("requests.get", lambda *a, **k: pytest.fail("network"))
    params = {"latitude": 52.4, "longitude": 16.9}
    assert http.cache_only_fetch("https://x.example/a", params)["ok"] is False
    http._write_cache(http.cache_key("https://x.example/a", params), {"daily": {}})
    assert http.cache_only_fetch("https://x.example/a", params, timeout=30, wait_on_429_s=61) == {
        "ok": True, "data": {"daily": {}}, "cached": True}


def _cache_fetch_for(pins, *, temperature_cached=True, models_with_et0=weather.CLIMATE_MODELS):
    """A cache-only fetch that holds the weather and climate of `pins` (snapped lat, lon)."""
    times, p, e = daily_series(1996, 2025)
    history = {"daily": {"time": times, "precipitation_sum": p, "et0_fao_evapotranspiration": e}}
    climate = {"daily": _climate_daily(models_with_et0)}
    times_c = climate["daily"]["time"]
    temps = {"daily": {"time": times_c, **{f"temperature_2m_{x}_{m}": [15.0] * len(times_c)
                                           for m in weather.CLIMATE_MODELS for x in ("max", "min")}}}

    def fetch(url, params, **kw):
        if (params["latitude"], params["longitude"]) not in pins:
            return {"ok": False, "error": "not in the cache", "status": None}
        if url == weather.ARCHIVE_URL:
            return {"ok": True, "data": history, "cached": True}
        if "temperature" in params["daily"]:
            return ({"ok": True, "data": temps, "cached": True} if temperature_cached
                    else {"ok": False, "error": "not in the cache", "status": None})
        return {"ok": True, "data": climate, "cached": True}
    return fetch


def test_ready_locations_are_the_eval_pins_whose_weather_and_climate_are_cached():
    fetch = _cache_fetch_for({(52.4, 16.9), (41.6, -4.7)})
    got = ready.ready_locations(today=date(2026, 12, 3), fetch=fetch, max_age_s=0)
    assert [x["name"] for x in got] == ["Poznań, Poland", "Valladolid, Spain"]
    assert all({"name", "lat", "lon"} <= set(x) for x in got)


def test_a_pin_missing_any_request_is_not_ready():
    fetch = _cache_fetch_for({(52.4, 16.9)}, temperature_cached=False, models_with_et0=weather.CLIMATE_MODELS[:1])
    assert ready.ready_locations(today=date(2026, 12, 3), fetch=fetch, max_age_s=0) == []


def test_the_ready_pins_are_the_eval_pins():
    pins = {(c["input"]["lat"], c["input"]["lon"]) for c in checks.load_cases()["cases"]
            if (c.get("input") or {}).get("lat") is not None
            and weather.country_for_point(c["input"]["lat"], c["input"]["lon"]) in ("PL", "ES")}
    assert {(p["lat"], p["lon"]) for p in ready.EVAL_PINS} == pins
    assert len(ready.EVAL_PINS) == 6


# ---------------------------------------------------------------- the agent run stops at once

def limited_services(only_at=None, which="history"):
    """Fake services whose weather history (or climate projection) is rate-limited, everywhere or at one pin."""
    base, calls = make_services(), []

    def limited(lat, lon):
        return only_at is None or (round(lat, 2), round(lon, 2)) == only_at

    def history(lat, lon):
        calls.append(("history", lat, lon))
        if which == "history" and limited(lat, lon):
            return {"ok": False, "error": f"ERA5 history unavailable: {LIMIT}", "rate_limited": True}
        return base.history(lat, lon)

    def projection(lat, lon, hist):
        calls.append(("projection", lat, lon))
        if which == "projection" and limited(lat, lon):
            return {"ok": False, "error": f"CMIP6 projection unavailable: {LIMIT}", "rate_limited": True}
        return base.projection(lat, lon, hist)

    s = tools.Services(geocode=base.geocode, history=history, projection=projection, crop_prices=base.crop_prices,
                       energy=base.energy, search=base.search)
    s.calls = calls  # type: ignore[attr-defined]
    return s


@pytest.mark.parametrize("which", ["history", "projection"])
def test_a_rate_limited_download_ends_the_run_with_the_plain_message(which):
    services = limited_services(which=which)
    client = SequenceClient([turn(*DATA_TURN), [text_block("never reached")]])
    state = loop.start_run(POZNAN, client=client, services=services)
    t = state.trace
    assert state.status == "error" and t["error_kind"] == tools.WEATHER_RATE_LIMIT
    assert t["error_message"] == tools.WEATHER_LIMIT == ("The free weather service has reached its limit for now. "
                                                         "Try one of the ready locations below, or try again later.")
    assert t["turns"] == 1  # no model turn after the failure: nothing more to wait for
    failed = {"history": "get_weather_history", "projection": "get_climate_projection"}[which]
    assert [c["name"] for c in t["tool_calls"]][-1] == failed and t["tool_calls"][-1]["ok"] is False
    assert len(services.calls) == {"history": 1, "projection": 2}[which]  # each download tried once
    assert view.error_text(t) == tools.WEATHER_LIMIT


def test_other_weather_failures_still_go_back_to_the_assistant():
    services = make_services()
    services = tools.Services(**{**services.__dict__, "history": lambda lat, lon: {
        "ok": False, "error": "ERA5 history unavailable: HTTP 502: bad gateway"}})
    state = loop.start_run(POZNAN, client=SequenceClient([turn(*DATA_TURN), [text_block("Shall I try again?")]]),
                           services=services)
    assert state.status == "needs_user_input" and not state.trace.get("error_kind")


# ---------------------------------------------------------------- the step log while it downloads

def test_the_step_log_says_it_is_downloading_while_the_weather_loads():
    seen = []

    def on_step(trace):
        seen.append([(x["text"], x.get("pending", False)) for x in view.step_log(trace)])

    state = loop.start_run(POZNAN, client=ScriptedClient(), services=make_services(), on_step=on_step)
    assert ("Downloading 30 years of weather for your field…", True) in [s[-1] for s in seen if s]
    assert ("Downloading the climate projections to 2050 for your field…", True) in [s[-1] for s in seen if s]
    assert "working_on" not in state.trace  # nothing left in the saved trace
    assert not any(x.get("pending") for x in view.step_log(state.trace))


def test_a_pending_line_only_for_the_downloads():
    trace = {"tool_calls": [], "working_on": "get_official_crop_prices"}
    assert view.step_log(trace) == []
    trace["working_on"] = "get_weather_history"
    assert view.step_log(trace) == [{"ok": True, "pending": True, "error": None,
                                     "text": "Downloading 30 years of weather for your field…"}]


# ---------------------------------------------------------------- the page

def test_the_page_shows_the_message_and_the_ready_locations_as_buttons(monkeypatch):
    services = limited_services(only_at=KRAKOW)
    monkeypatch.setattr("ui.ready.ready_locations", lambda **kw: [
        {"name": "Poznań, Poland", "lat": 52.41, "lon": 16.93}, {"name": "Valladolid, Spain", "lat": 41.65, "lon": -4.72}])
    at = live_app(monkeypatch, services=services)
    at.number_input(key="f_lat").set_value(KRAKOW[0])
    at.number_input(key="f_lon").set_value(KRAKOW[1])
    at.number_input(key="f_ha").set_value(25.0)
    at.selectbox(key="f_crop1").set_value("sugar_beet")
    at.selectbox(key="f_water").set_value("well")
    next(b for b in at.button if b.label == "Check my field").click().run()
    assert not at.exception
    assert tools.WEATHER_LIMIT in texts(at.error)
    labels = [b.label for b in at.button]
    assert "Poznań, Poland" in labels and "Valladolid, Spain" in labels
    next(b for b in at.button if b.label == "Poznań, Poland").click().run()  # one click: a new analysis there
    assert not at.exception
    assert services.calls[-1][1:] == (52.41, 16.93)
    assert "Check the assumptions" in " ".join(str(h.value) for h in at.subheader)
    assert not any(tools.WEATHER_LIMIT in str(e.value) for e in at.error)
    run = at.session_state["run"]
    assert run.trace["input"] == {"lat": 52.41, "lon": 16.93, "ha": 25.0, "crops": ["sugar_beet"],
                                  "water_source": "well"}  # the farmer's field details, at the ready pin
    assert at.session_state["live_runs"] == 2


def test_without_ready_locations_the_page_says_try_again_later(monkeypatch):
    at = fill_form(live_app(monkeypatch, services=limited_services()))  # the test cache is empty: nothing ready
    assert not at.exception
    shown = texts(at.error)
    assert ready.NOTHING_READY in shown and "ready locations below" not in shown
    assert "Start a new analysis" in [b.label for b in at.button]


def test_the_real_client_reports_the_daily_limit_after_its_one_retry(monkeypatch):
    """The user's live run of 2026-12-03 18:38 UTC: "HTTP 429: Daily API request limit exceeded. Please try
    again tomorrow." Haiku called the weather tool three times (each a 61 s wait and a retry) and then asked
    for an expert. Through the real HTTP client: one request, one retry after the wait, then rate_limited."""
    from test_http import FakeResponse, script
    waits = []
    monkeypatch.setattr(http.time, "sleep", waits.append)
    daily = {"error": True, "reason": "Daily API request limit exceeded. Please try again tomorrow."}
    calls = script(monkeypatch, FakeResponse(429, daily), FakeResponse(429, daily))
    r = weather.get_history(51.37, 17.2, today=date(2026, 12, 3))
    assert r["ok"] is False and r["rate_limited"] is True and "Daily API request limit" in r["error"]
    assert len(calls) == 2 and waits == [weather.RATE_LIMIT_WAIT_S]
