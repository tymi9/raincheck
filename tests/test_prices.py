import json
from datetime import date
from pathlib import Path

import pytest

from core import prices

FIX = Path(__file__).parent / "fixtures"
TODAY = date(2026, 12, 2)


def fixture(name):
    data = json.loads((FIX / name).read_text())
    return lambda *a, **k: {"ok": True, "data": data, "cached": False}


def test_parse_jsonstat_coordinates():
    data = {
        "id": ["geo", "time"], "size": [2, 2],
        "dimension": {
            "geo": {"category": {"index": {"ES": 0, "PL": 1}}},
            "time": {"category": {"index": ["2023", "2024"]}},
        },
        "value": {"0": 1.0, "3": 4.0}, "status": {"3": "p"},
    }
    rows = prices.parse_jsonstat(data)
    assert {"geo": "ES", "time": "2023", "value": 1.0, "status": None} in rows
    assert {"geo": "PL", "time": "2024", "value": 4.0, "status": "p"} in rows
    assert len(rows) == 2


def test_parse_jsonstat_list_values():
    data = {"id": ["t"], "size": [3], "dimension": {"t": {"category": {"index": {"a": 0, "b": 1, "c": 2}}}},
            "value": [1.5, None, 3.0]}
    assert [r["t"] for r in prices.parse_jsonstat(data)] == ["a", "c"]


def test_poland_crop_prices_match_spec_defaults():
    r = prices.get_crop_prices("PL", ["maize", "potato", "sugar_beet"], today=TODAY,
                               fetch=fixture("eurostat_crop_prices_pl_es.json"))
    assert r["ok"] and r["missing"] == []
    assert r["prices"]["maize"]["eur_t"] == 154.5      # 15.45 per 100 kg (SPEC section 6)
    assert r["prices"]["potato"]["eur_t"] == 276.3     # 27.63 per 100 kg
    assert r["prices"]["sugar_beet"]["eur_t"] == 40.97  # already per tonne
    assert r["prices"]["maize"]["year"] == 2024
    assert "apri_ap_crpouta" in r["source"]


def test_spain_has_eurostat_prices_now():
    r = prices.get_crop_prices("ES", ["maize", "potato", "sugar_beet"], today=TODAY,
                               fetch=fixture("eurostat_crop_prices_pl_es.json"))
    assert r["prices"]["maize"]["eur_t"] == pytest.approx(226.4)
    assert r["prices"]["potato"]["eur_t"] == pytest.approx(453.0)
    assert r["prices"]["sugar_beet"] == {
        "eur_t": 56.4, "published_value": 56.4, "published_unit": "EUR per 1000 kg",
        "year": 2024, "provisional": True,
    }


def test_no_data_is_missing_not_failure():
    empty = {"id": ["geo"], "size": [0], "dimension": {"geo": {"category": {"index": {}}}}, "value": {}}
    r = prices.get_crop_prices("ES", ["maize"], fetch=lambda *a, **k: {"ok": True, "data": empty})
    assert r["ok"] is True and r["prices"] == {} and r["missing"] == ["maize"]


def test_request_parameters():
    seen = {}

    def fetch(url, params, **kw):
        seen.update(url=url, params=params)
        return {"ok": True, "data": {"id": [], "size": [], "dimension": {}, "value": {}}}

    prices.get_crop_prices("PL", ["maize", "sugar_beet"], today=TODAY, fetch=fetch)
    assert seen["url"].endswith("/apri_ap_crpouta")
    assert seen["params"]["prod_veg"] == ["01500000", "02400000"]
    assert seen["params"]["sinceTimePeriod"] == "2020"


def test_unknown_crop():
    assert prices.get_crop_prices("PL", ["wheat"])["ok"] is False


def test_crop_price_timeout_is_structured():
    r = prices.get_crop_prices("PL", ["maize"], fetch=lambda *a, **k: {"ok": False, "error": "timed out after 10 s"})
    assert r == {"ok": False, "error": "Eurostat apri_ap_crpouta unavailable: timed out after 10 s"}


@pytest.mark.parametrize("country,expected", [("PL", 0.265), ("ES", 0.1631)])
def test_electricity_latest_semester(country, expected):
    r = prices.get_electricity_price(country, today=TODAY, fetch=fixture("eurostat_electricity_pl_es.json"))
    assert r["ok"] and r["eur_kwh"] == expected and r["period"] == "2026-S1"
    assert "nrg_pc_205" in r["source"]


def test_electricity_failure():
    r = prices.get_electricity_price("PL", fetch=lambda *a, **k: {"ok": False, "error": "HTTP 500: x"})
    assert r["ok"] is False and "nrg_pc_205" in r["error"]


def test_period_key_orders_semesters():
    assert sorted(["2025-S2", "2024-S1", "2025-S1"], key=prices._period_key) == ["2024-S1", "2025-S1", "2025-S2"]
