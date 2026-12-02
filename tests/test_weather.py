import json
from datetime import date, timedelta
from pathlib import Path

import pytest

from core import weather

FIX = Path(__file__).parent / "fixtures"


def load(name):
    return json.loads((FIX / name).read_text())


# --- country check ---------------------------------------------------------

@pytest.mark.parametrize("place,lat,lon,expected", [
    ("Poznań", 52.41, 16.93, "PL"),
    ("Warsaw", 52.23, 21.01, "PL"),
    ("Kraków", 50.06, 19.94, "PL"),
    ("Gdańsk", 54.35, 18.65, "PL"),
    ("Szczecin", 53.43, 14.55, "PL"),
    ("Wrocław", 51.11, 17.03, "PL"),
    ("Lublin", 51.25, 22.57, "PL"),
    ("Białystok", 53.13, 23.16, "PL"),
    ("Valladolid", 41.65, -4.72, "ES"),
    ("Toledo", 39.86, -4.02, "ES"),
    ("Oviedo", 43.36, -5.85, "ES"),
    ("Seville", 37.39, -5.98, "ES"),
    ("Córdoba", 37.89, -4.78, "ES"),
    ("Zaragoza", 41.65, -0.89, "ES"),
    ("Valencia", 39.47, -0.38, "ES"),
    ("Palma", 39.57, 2.65, "ES"),
    ("Atlantic (eval case 8)", 40.0, -20.0, None),
    ("Lisbon", 38.72, -9.14, None),
    ("Porto", 41.15, -8.61, None),
    ("Toulouse", 43.60, 1.44, None),
    ("Perpignan", 42.70, 2.90, None),
    ("Berlin", 52.52, 13.40, None),
    ("Prague", 50.08, 14.44, None),
    ("Kaliningrad", 54.71, 20.51, None),
    ("Lviv", 49.84, 24.03, None),
    ("Vilnius", 54.69, 25.28, None),
    ("Tangier", 35.77, -5.80, None),
    ("out of range", 95.0, 10.0, None),
])
def test_country_for_point(place, lat, lon, expected):
    assert weather.country_for_point(lat, lon) == expected, place


# --- geocoding -------------------------------------------------------------

def fixture_fetch(prefix):
    def fetch(url, params, **kw):
        return {"ok": True, "data": load(f"geocode_{prefix}_{params['countryCode']}.json"), "cached": False}
    return fetch


def test_valencia_is_ambiguous():
    r = weather.geocode("Valencia", fetch=fixture_fetch("valencia"))
    assert r["ok"] and r["ambiguous"] and r["exact_match"]
    regions = {c["admin1"] for c in r["candidates"]}
    assert {"Valencia", "Galicia"} <= regions
    assert r["candidates"][0]["population"] == 824340  # biggest first
    assert all(c["country_code"] == "ES" for c in r["candidates"])


def test_poznan_matches_without_diacritics_and_skips_airports():
    r = weather.geocode("Poznań", fetch=fixture_fetch("poznan"))
    assert r["exact_match"]
    assert r["candidates"][0]["admin1"] == "Greater Poland"
    assert all(c["feature_code"].startswith("PPL") for c in r["candidates"])


def test_geocode_all_sources_fail():
    r = weather.geocode("Valencia", fetch=lambda *a, **k: {"ok": False, "error": "timed out"})
    assert r == {"ok": False, "error": "PL: timed out; ES: timed out"}


def test_geocode_no_results():
    r = weather.geocode("Xyzzy", fetch=lambda *a, **k: {"ok": True, "data": {"generationtime_ms": 0.1}})
    assert r["ok"] and r["candidates"] == [] and not r["ambiguous"]


def test_geocode_rejects_empty_name():
    assert weather.geocode(" ")["ok"] is False


# --- history -----------------------------------------------------------------

@pytest.mark.parametrize("today,window", [
    (date(2026, 12, 2), (1996, 2025)),
    (date(2027, 1, 5), (1996, 2025)),
    (date(2027, 1, 20), (1997, 2026)),
])
def test_history_window(today, window):
    assert weather.history_window(today) == window


def daily_series(first_year, last_year, p=2.0, e=3.0):
    d, end = date(first_year, 1, 1), date(last_year, 12, 31)
    times = []
    while d <= end:
        times.append(d.isoformat())
        d += timedelta(days=1)
    return times, [p] * len(times), [e] * len(times)


def test_daily_to_monthly_sums_and_coverage():
    times, p, e = daily_series(2020, 2020)
    p[0:2] = [None, None]  # 2 of 31 January days missing: kept, scaled up
    e[31:31 + 10] = [None] * 10  # 10 of 29 February days missing: dropped
    m = weather.daily_to_monthly(times, p, e, complete_years=False)
    assert m[2020][1] == (62.0, 93.0)
    assert 2 not in m[2020]
    assert m[2020][3] == (62.0, 93.0)
    assert weather.daily_to_monthly(times, p, e) == {}  # incomplete year dropped


def test_daily_to_monthly_on_real_archive_response():
    d = load("archive_poznan_2023_2024.json")["daily"]
    m = weather.daily_to_monthly(d["time"], d["precipitation_sum"], d["et0_fao_evapotranspiration"])
    assert set(m) == {2023, 2024}
    jul = m[2024][7]
    assert 20 < jul[0] < 200 and 80 < jul[1] < 200


def test_get_history_builds_30_years():
    times, p, e = daily_series(1996, 2025)

    def fetch(url, params, **kw):
        assert url == weather.ARCHIVE_URL and params["start_date"] == "1996-01-01"
        assert (params["latitude"], params["longitude"]) == (52.4, 16.9)  # snapped to 0.1 deg
        assert kw["timeout"] == weather.HEAVY_TIMEOUT_S
        assert kw["wait_on_429_s"] == weather.RATE_LIMIT_WAIT_S
        return {"ok": True, "data": {"elevation": 69, "daily": {
            "time": times, "precipitation_sum": p, "et0_fao_evapotranspiration": e}}}

    r = weather.get_history(52.4137, 16.8721, today=date(2026, 12, 2), fetch=fetch)
    assert r["ok"] and r["n_years"] == 30 and (r["first_year"], r["last_year"]) == (1996, 2025)
    assert r["monthly"][2000][7] == (62.0, 93.0)


def test_get_history_failure_is_structured():
    r = weather.get_history(52.4, 16.9, fetch=lambda *a, **k: {"ok": False, "error": "timed out after 30 s"})
    assert r == {"ok": False, "error": "ERA5 history unavailable: timed out after 30 s"}


def test_get_history_too_few_years():
    d = load("archive_poznan_2023_2024.json")
    r = weather.get_history(52.4, 16.9, fetch=lambda *a, **k: {"ok": True, "data": d})
    assert r["ok"] is False and "complete years" in r["error"]


# --- projection --------------------------------------------------------------

def test_extraterrestrial_radiation_fao56_example_8():
    # FAO-56 Example 8: 20 deg S on 3 September -> Ra = 32.2 MJ m-2 day-1
    assert weather.extraterrestrial_radiation(-20.0, 246) == pytest.approx(32.2, abs=0.1)


def test_hargreaves_is_plausible_for_a_polish_july_day():
    et0 = weather.hargreaves_et0(26.0, 14.0, 52.4, 196)
    assert 3.0 < et0 < 6.0
    assert weather.hargreaves_et0(10.0, 10.0, 52.4, 196) == 0.0


def flat_monthly(years, p, e):
    return {y: {m: (p, e) for m in range(1, 13)} for y in years}


def test_change_factors_and_clamp():
    base = flat_monthly(range(1995, 2015), 50.0, 100.0)
    fut = flat_monthly(range(2035, 2051), 40.0, 110.0)
    f = weather.change_factors({"A": {**base, **fut}})
    assert f["precip"][7] == pytest.approx(0.8) and f["et0"][7] == pytest.approx(1.1)
    extreme = weather.change_factors({"A": {**base, **flat_monthly(range(2035, 2051), 500.0, 10.0)}})
    assert extreme["precip"][1] == 2.0 and extreme["et0"][1] == 0.5


def test_change_factor_is_one_when_baseline_is_dry():
    base = flat_monthly(range(1995, 2015), 0.2, 100.0)
    fut = flat_monthly(range(2035, 2051), 5.0, 100.0)
    assert weather.change_factors({"A": {**base, **fut}})["precip"][8] == 1.0


def test_apply_delta_relabels_last_16_years():
    hist = {y: {m: (float(y - 1990), 100.0) for m in range(1, 13)} for y in range(1996, 2026)}
    factors = {"precip": {m: 0.5 for m in range(1, 13)}, "et0": {m: 1.2 for m in range(1, 13)}}
    fut = weather.apply_delta(hist, factors)
    assert sorted(fut) == list(range(2035, 2051))
    assert fut[2035][6] == ((2010 - 1990) * 0.5, 120.0)  # 2035 <- ERA5 2010
    assert fut[2050][6] == ((2025 - 1990) * 0.5, 120.0)


@pytest.mark.parametrize("x,snapped", [(52.4137, 52.4), (16.96, 17.0), (-4.7234, -4.7), (-0.06, -0.1)])
def test_snap(x, snapped):
    assert weather.snap(x) == snapped


def test_get_projection_with_hargreaves_fill():
    times, p, e = daily_series(1995, 2050)
    n = len(times)
    future_start = times.index("2035-01-01")
    p_a = [2.0] * future_start + [1.6] * (n - future_start)
    e_a = [3.0] * future_start + [3.3] * (n - future_start)
    first = {
        "time": times,
        "precipitation_sum_EC_Earth3P_HR": p_a,
        "et0_fao_evapotranspiration_sum_EC_Earth3P_HR": e_a,
        "precipitation_sum_MRI_AGCM3_2_S": p_a,
        "et0_fao_evapotranspiration_sum_MRI_AGCM3_2_S": [None] * n,  # forces Hargreaves
    }
    temps = {"time": times, "temperature_2m_max_MRI_AGCM3_2_S": [20.0] * n,
             "temperature_2m_min_MRI_AGCM3_2_S": [10.0] * n}
    requests_made = []

    def fetch(url, params, **kw):
        requests_made.append(params)
        return {"ok": True, "data": {"daily": temps if "temperature" in params["daily"] else first}}

    hist = flat_monthly(range(1996, 2026), 60.0, 90.0)
    r = weather.get_projection(52.4, 16.9, hist, fetch=fetch)
    assert r["ok"]
    assert [q["daily"] for q in requests_made] == [
        "precipitation_sum,et0_fao_evapotranspiration_sum", "temperature_2m_max,temperature_2m_min"]
    assert requests_made[1]["models"] == "MRI_AGCM3_2_S"  # only the model that lacked ET0
    assert r["models"] == ["EC_Earth3P_HR", "MRI_AGCM3_2_S"]  # MPI missing from the response
    assert r["hargreaves_days"] == n
    assert r["change_factors"]["precip"][7] == pytest.approx(0.8, abs=0.01)
    assert sorted(r["monthly"]) == list(range(2035, 2051))
    assert r["monthly"][2040][7][0] == pytest.approx(60.0 * r["change_factors"]["precip"][7], abs=0.01)


def test_get_projection_failure_is_structured():
    r = weather.get_projection(52.4, 16.9, {}, fetch=lambda *a, **k: {"ok": False, "error": "HTTP 502: bad gateway"})
    assert r == {"ok": False, "error": "CMIP6 projection unavailable: HTTP 502: bad gateway"}


def test_season_summary():
    hist = {2000: {6: (10.0, 100.0), 7: (20.0, 120.0)}, 2001: {6: (50.0, 90.0), 7: (60.0, 100.0)}}
    s = weather.season_summary(hist, [6, 7])
    assert s["n_years"] == 2 and s["mean_precip_mm"] == 70 and s["mean_et0_mm"] == 205
    assert s["driest_year"] == {"year": 2000, "precip_mm": 30}
    assert s["wettest_year"] == {"year": 2001, "precip_mm": 110}


def test_projection_delta_uses_same_years_as_observed_reference(monkeypatch):
    # Model and observations agree exactly, including warming already experienced.
    climate = {y: {m: (50.0, float(y - 1900)) for m in range(1, 13)}
               for y in range(1995, 2051)}
    hist = {y: climate[y] for y in range(1996, 2026)}
    monkeypatch.setattr(weather, '_model_monthly', lambda *args: (climate, 0))
    r = weather.get_projection(52.4, 16.9, hist,
                              fetch=lambda *a, **k: {'ok': True, 'data': {}})
    observed_future_mean = sum(ms[7][1] for ms in r['monthly'].values()) / 16
    true_future_mean = sum(climate[y][7][1] for y in range(2035, 2051)) / 16
    assert observed_future_mean == pytest.approx(true_future_mean, abs=0.1)
    assert r['reference_years'] == list(range(2010, 2026))
    assert '2010-2025' in r['method']


def test_projection_reference_preserves_gaps_in_observed_years(monkeypatch):
    climate = {y: {m: (50.0, float(y - 1900)) for m in range(1, 13)}
               for y in range(1995, 2051)}
    selected = list(range(2000, 2015)) + [2025]
    hist = {y: climate[y] for y in selected}
    monkeypatch.setattr(weather, '_model_monthly', lambda *args: (climate, 0))
    r = weather.get_projection(52.4, 16.9, hist,
                              fetch=lambda *a, **k: {'ok': True, 'data': {}})
    assert r['reference_years'] == selected
    assert sum(ms[7][1] for ms in r['monthly'].values()) / 16 == pytest.approx(142.5, abs=0.1)


@pytest.mark.parametrize('missing', ['future', 'july'])
def test_projection_rejects_missing_future_evidence(monkeypatch, missing):
    climate = flat_monthly(range(1995, 2051), 50.0, 100.0)
    for y in range(2035, 2051):
        if missing == 'future':
            del climate[y]
        else:
            del climate[y][7]
    monkeypatch.setattr(weather, '_model_monthly', lambda *args: (climate, 0))
    r = weather.get_projection(52.4, 16.9, flat_monthly(range(1996, 2026), 50.0, 100.0),
                              fetch=lambda *a, **k: {'ok': True, 'data': {}})
    assert r['ok'] is False
    assert 'coverage' in r['error']


def test_projection_lists_only_models_with_both_periods(monkeypatch):
    valid = flat_monthly(range(1995, 2051), 50.0, 100.0)
    baseline_only = flat_monthly(range(1995, 2026), 50.0, 100.0)
    monkeypatch.setattr(weather, '_model_monthly',
                        lambda daily, model, lat: (valid if model == weather.CLIMATE_MODELS[0] else baseline_only, 0))
    r = weather.get_projection(52.4, 16.9, flat_monthly(range(1996, 2026), 50.0, 100.0),
                              fetch=lambda *a, **k: {'ok': True, 'data': {}})
    assert r['ok']
    assert r['models'] == [weather.CLIMATE_MODELS[0]]
    assert r['excluded_models'] == sorted(weather.CLIMATE_MODELS[1:])


def test_change_factors_does_not_invent_neutral_missing_month():
    with pytest.raises(ValueError, match='coverage'):
        weather.change_factors({'A': flat_monthly(range(1995, 2015), 50.0, 100.0)})


@pytest.mark.parametrize('missing_years,ok', [([2050], True), ([2049, 2050], False), ([2011], False)])
def test_projection_period_coverage_thresholds(monkeypatch, missing_years, ok):
    climate = flat_monthly(range(1995, 2051), 50.0, 100.0)
    for y in missing_years:
        del climate[y]
    monkeypatch.setattr(weather, '_model_monthly', lambda *args: (climate, 0))
    r = weather.get_projection(52.4, 16.9, flat_monthly(range(1996, 2026), 50.0, 100.0),
                              fetch=lambda *a, **k: {'ok': True, 'data': {}})
    assert r['ok'] is ok


def test_history_explicitly_requests_era5_and_avoids_best_match_cache():
    from core.http import cache_key
    requests_made = []
    def fetch(url, params, **kwargs):
        requests_made.append((url, params))
        return {'ok': False, 'error': 'test stops before network'}
    weather.get_history(52.41, 16.93, today=date(2026, 12, 2), fetch=fetch)
    url, params = requests_made[0]
    assert params.get('models') == 'era5'
    old_params = {k: v for k, v in params.items() if k != 'models'}
    assert cache_key(url, params) != cache_key(url, old_params)


def test_sparse_daily_dates_cannot_masquerade_as_complete_years():
    times = [f'{y}-{m:02d}-01' for y in range(1996, 2026) for m in range(1, 13)]
    assert weather.daily_to_monthly(times, [2] * len(times), [3] * len(times)) == {}
    r = weather.get_history(52.4, 16.9, fetch=lambda *a, **k: {'ok': True, 'data': {'daily': {
        'time': times, 'precipitation_sum': [2] * len(times), 'et0_fao_evapotranspiration': [3] * len(times)}}})
    assert not r['ok']


def test_omitted_days_count_against_calendar_coverage_and_scale_sums():
    times, p, e = daily_series(2020, 2020)
    # Omitted dates, not null placeholders: March misses four of 31 days -> reject.
    keep = [i for i,t in enumerate(times) if t not in {'2020-01-01', '2020-02-01',
            '2020-03-01', '2020-03-02', '2020-03-03', '2020-03-04'}]
    m = weather.daily_to_monthly([times[i] for i in keep], [p[i] for i in keep],
                                 [e[i] for i in keep], complete_years=False)
    assert m[2020][1] == (62, 93)
    assert m[2020][2] == (58, 87)  # leap February has 29 days
    assert 3 not in m[2020]


@pytest.mark.parametrize('bad', ['duplicate', 'length', 'date'])
def test_malformed_daily_series_is_rejected_by_history_client(bad):
    times, p, e = daily_series(1996, 2025)
    if bad == 'duplicate': times[1] = times[0]
    if bad == 'length': e.pop()
    if bad == 'date': times[0] = '1996-02-30'
    r = weather.get_history(52.4, 16.9, fetch=lambda *a, **k: {'ok': True, 'data': {'daily': {
        'time': times, 'precipitation_sum': p, 'et0_fao_evapotranspiration': e}}})
    assert not r['ok']
    assert 'invalid' in r['error']


def test_invalid_daily_values_count_as_missing():
    times, p, e = daily_series(2020, 2020)
    p[:4] = [float('nan'), float('inf'), -1, 'bad']
    m = weather.daily_to_monthly(times, p, e, complete_years=False)
    assert 1 not in m[2020]


def test_malformed_climate_series_returns_structured_error():
    times, p, e = daily_series(1995, 2050)
    r = weather.get_projection(52.4, 16.9, flat_monthly(range(1996, 2026), 50, 100),
        fetch=lambda *a, **k: {'ok': True, 'data': {'daily': {'time': times,
            'precipitation_sum_EC_Earth3P_HR': p, 'et0_fao_evapotranspiration_sum_EC_Earth3P_HR': e[:-1]}}})
    assert not r['ok']
    assert 'invalid' in r['error']


def test_temperature_fallback_cannot_silently_shift_dates():
    times, p, e = daily_series(1995, 2050)
    def fetch(url, params, **kwargs):
        if 'temperature' in params['daily']:
            return {'ok': True, 'data': {'daily': {'time': list(reversed(times)),
                'temperature_2m_max_EC_Earth3P_HR': [20] * len(times),
                'temperature_2m_min_EC_Earth3P_HR': [10] * len(times)}}}
        return {'ok': True, 'data': {'daily': {'time': times, 'precipitation_sum_EC_Earth3P_HR': p}}}
    r = weather.get_projection(52.4, 16.9, flat_monthly(range(1996, 2026), 50, 100), fetch=fetch)
    assert not r['ok'] and 'dates' in r['error']
