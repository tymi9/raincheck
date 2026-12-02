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


def test_olympic_average_drops_extremes():
    assert prices.olympic_average([1, 2, 3, 4, 100]) == 3.0
    assert prices.olympic_average([10, 20]) == 15.0          # under 5 values: plain mean
    with pytest.raises(ValueError):
        prices.olympic_average([])


def test_poland_crop_prices_are_olympic_averages():
    r = prices.get_crop_prices("PL", ["maize", "potato", "sugar_beet"], today=TODAY,
                               fetch=fixture("eurostat_crop_prices_pl_es.json"))
    assert r["ok"] and r["missing"] == []
    potato = r["prices"]["potato"]
    # 2020-2024: 145.4 / 132.8 / 192.8 / 252.1 / 276.3; drop 132.8 and 276.3
    assert potato["eur_t"] == pytest.approx(196.77, abs=0.01)
    assert potato["latest_eur_t"] == 276.3 and potato["year"] == 2024
    assert potato["method"] == "olympic_average_5y"
    assert sorted(potato["yearly_eur_t"]) == [2020, 2021, 2022, 2023, 2024]
    assert r["prices"]["maize"]["eur_t"] == pytest.approx(165.57, abs=0.01)
    assert r["prices"]["sugar_beet"]["eur_t"] == pytest.approx(36.46, abs=0.01)
    assert r["prices"]["sugar_beet"]["published_unit"] == "EUR per 1000 kg"
    assert "apri_ap_crpouta" in r["source"]


def test_spain_has_eurostat_prices_now():
    r = prices.get_crop_prices("ES", ["maize", "potato", "sugar_beet"], today=TODAY,
                               fetch=fixture("eurostat_crop_prices_pl_es.json"))
    assert r["prices"]["maize"]["eur_t"] == pytest.approx(247.73, abs=0.01)
    assert r["prices"]["potato"]["eur_t"] == pytest.approx(325.77, abs=0.01)
    beet = r["prices"]["sugar_beet"]
    assert beet["eur_t"] == pytest.approx(37.73, abs=0.01)
    assert beet["latest_eur_t"] == 56.4 and beet["provisional"] is True


def test_short_history_uses_plain_mean():
    two_years = {
        "id": ["prod_veg", "geo", "time"], "size": [1, 1, 2],
        "dimension": {
            "prod_veg": {"category": {"index": {"05120000": 0}}},
            "geo": {"category": {"index": {"PL": 0}}},
            "time": {"category": {"index": {"2023": 0, "2024": 1}}},
        },
        "value": {"0": 25.21, "1": 27.63},
    }
    r = prices.get_crop_prices("PL", ["potato"], today=TODAY, fetch=lambda *a, **k: {"ok": True, "data": two_years})
    potato = r["prices"]["potato"]
    assert potato["method"] == "mean_2y"
    assert potato["eur_t"] == pytest.approx((252.1 + 276.3) / 2, abs=0.01)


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
    assert seen["params"]["sinceTimePeriod"] == "2019"   # LOOKBACK_YEARS = 7 before 2026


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
