"""Smoke tests against the real, free data APIs. Never calls Anthropic.

Run with: pytest -m live   (excluded from the default run)
"""
import pytest

from core import crops, model, prices, weather

pytestmark = pytest.mark.live

POZNAN = (52.41, 16.93)
VALLADOLID = (41.65, -4.72)


@pytest.fixture(autouse=True)
def shared_cache(monkeypatch):
    # Use the real (gitignored) disk cache so repeated runs don't hit Open-Meteo's
    # free-tier rate limit; the first run also warms the cache for the app.
    monkeypatch.delenv("RAINCHECK_CACHE_DIR", raising=False)


def test_geocode_valladolid():
    r = weather.geocode("Valladolid")
    assert r["ok"] and r["candidates"]
    top = r["candidates"][0]
    assert top["country_code"] == "ES"
    assert weather.country_for_point(top["latitude"], top["longitude"]) == "ES"


@pytest.mark.parametrize("name", ["Tarragona, La Riera de Gaià", "La Riera de Gaià, Tarragona"])
def test_geocode_place_written_with_its_province(name):
    """Real use 2026-12-03: Open-Meteo finds nothing for the whole name; the parts do."""
    r = weather.geocode(name)
    assert r["ok"] and [c["name"] for c in r["candidates"]] == ["la Riera de Gaià"], r
    assert r["candidates"][0]["admin2"] == "Tarragona"


def test_history_and_projection_poznan():
    h = weather.get_history(*POZNAN)
    assert h["ok"], h.get("error")
    assert h["n_years"] == 30
    summer = weather.season_summary(h["monthly"], [5, 6, 7, 8, 9])
    assert 150 < summer["mean_precip_mm"] < 450 and 350 < summer["mean_et0_mm"] < 750

    p = weather.get_projection(*POZNAN, h["monthly"])
    assert p["ok"], p.get("error")
    assert len(p["models"]) >= 2
    assert sorted(p["monthly"]) == list(range(2035, 2051))
    for var in ("precip", "et0"):
        assert all(0.5 <= f <= 2.0 for f in p["change_factors"][var].values())


@pytest.mark.parametrize("country", ["PL", "ES"])
def test_eurostat_crop_prices(country):
    r = prices.get_crop_prices(country, list(crops.CROPS))
    assert r["ok"], r.get("error")
    for crop, row in r["prices"].items():
        assert 10 < row["eur_t"] < 1000, (crop, row)


@pytest.mark.parametrize("country", ["PL", "ES"])
def test_eurostat_electricity(country):
    r = prices.get_electricity_price(country)
    assert r["ok"] and 0.05 < r["eur_kwh"] < 0.6


def test_simulate_on_real_poznan_weather():
    h = weather.get_history(*POZNAN)
    p = weather.get_projection(*POZNAN, h["monthly"])
    price = crops.load_defaults()["crop_prices_eur_t"]["PL"]["potato"]["value"]
    r = model.simulate(model.CalcInputs(
        ha=40.0,
        rotation=("potato",),
        crops={"potato": crops.crop_params("potato", "PL", price)},
        systems=crops.system_params("PL"),
        economics=crops.default_economics("PL", "well"),
        historical=h["monthly"],
        future=p["monthly"],
    ))
    hr = r["systems"]["hose_reel"]["scenarios"]["historical"]
    assert hr["n_seasons"] == 30 and hr["water_m3_mean"] > 0
