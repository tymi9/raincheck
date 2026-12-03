"""Open-Meteo clients: geocoding, ERA5 history and CMIP6 projection (SPEC section 6).

Output weather format (consumed by core.model): `{year: {month: (precip_mm, et0_mm)}}`.

- History: daily ERA5 `precipitation_sum` and `et0_fao_evapotranspiration` for the
  last 30 full years, summed per month (plan item 3).
- Future (plan item 4, delta method): monthly change factors from three CMIP6 models
  (mean 2035-2050 vs the same years as the ERA5 reference, clamped to [0.5, 2.0]) are applied
  to the most recent 16 ERA5 years, which are relabelled 2035-2050. This keeps real
  year-to-year variability and removes model bias. ET0 comes from the climate API's
  `et0_fao_evapotranspiration_sum`; missing days fall back to Hargreaves (FAO-56 eq. 52).
- Country: coarse PL / ES border polygons (plan item 12), so a pin in the Atlantic,
  Portugal or France is rejected before any weather call. Accuracy is roughly
  10-30 km near borders and coasts.
"""
from __future__ import annotations

import math
import calendar
import re
import unicodedata
from datetime import date
from typing import Callable

from core.http import fetch_json

ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"
CLIMATE_URL = "https://climate-api.open-meteo.com/v1/climate"
GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
ARCHIVE_PAGE = "https://open-meteo.com/en/docs/historical-weather-api"
CLIMATE_PAGE = "https://open-meteo.com/en/docs/climate-api"

CLIMATE_MODELS = ("EC_Earth3P_HR", "MRI_AGCM3_2_S", "MPI_ESM1_2_XR")
HISTORY_YEARS = 30
BASELINE = (1995, 2014)
FUTURE = (2035, 2050)
FACTOR_BOUNDS = (0.5, 2.0)
HEAVY_TIMEOUT_S = 30.0  # 30 years of daily ERA5 took 8.5 s in testing; 10 s was too tight
RATE_LIMIT_WAIT_S = 61.0  # Open-Meteo free tier: multi-decade requests trip a per-minute 429


def _failed(error: str, r: dict) -> dict:
    """A failed download; `rate_limited` when Open-Meteo still answered 429 after the one retry (its free
    tier counts a 30-year request as about 780 calls: one new location uses about 3,000 of 5,000 an hour)."""
    return {"ok": False, "error": error, **({"rate_limited": True} if r.get("status") == 429 else {})}
GRID_DEG = 0.1  # requests snap to 0.1 deg (ERA5 cells are 0.1-0.25 deg): nearby pins share the cache
MIN_DAY_COVERAGE = 0.9
MIN_FUTURE_YEAR_COVERAGE = 0.9  # at least 15 of 16 years for every calendar month

Fetch = Callable[..., dict]
Monthly = dict[int, dict[int, tuple[float, float]]]

# --- country check --------------------------------------------------------------

# (lat, lon) vertices, coarse, slightly offshore on coasts.
POLY_PL = [
    (53.92, 14.21), (54.25, 15.60), (54.65, 16.85), (54.90, 18.30), (54.40, 18.70),
    (54.45, 19.60), (54.36, 22.79), (54.00, 23.50), (53.20, 23.90), (52.70, 23.93),
    (52.10, 23.65), (51.55, 23.68), (50.85, 24.14), (50.40, 23.95), (49.80, 22.95),
    (49.00, 22.87), (49.40, 21.90), (49.38, 20.90), (49.18, 20.10), (49.55, 19.20),
    (49.50, 18.95), (49.95, 18.30), (50.10, 17.75), (50.33, 17.45), (50.15, 16.85),
    (50.15, 16.65), (50.45, 16.25), (50.74, 15.74), (50.87, 15.00), (50.87, 14.82),
    (51.15, 14.99), (51.55, 14.72), (51.95, 14.72), (52.35, 14.55), (52.85, 14.12),
    (53.40, 14.28), (53.75, 14.25),
]
POLY_ES = [
    (41.87, -8.87), (42.10, -8.95), (42.90, -9.35), (43.45, -8.40), (43.80, -7.70),
    (43.62, -5.80), (43.52, -3.80), (43.40, -1.80), (43.08, -1.40), (42.80, -0.40),
    (42.85, 0.70), (42.50, 1.40), (42.45, 2.00), (42.43, 3.17), (41.95, 3.25),
    (41.38, 2.25), (40.70, 1.00), (39.45, -0.25), (38.75, 0.30), (37.60, -0.60),
    (36.70, -2.10), (36.65, -4.40), (35.98, -5.62), (36.50, -6.35), (37.17, -7.42),
    (37.55, -7.50), (38.20, -6.95), (38.85, -7.05), (39.40, -7.50), (39.70, -7.00),
    (40.20, -6.85), (41.00, -6.90), (41.60, -6.20), (41.95, -6.55), (42.00, -7.20),
    (41.88, -8.15), (42.08, -8.30), (42.03, -8.65),
]
BBOX_BALEARICS = (38.60, 40.10, 1.15, 4.35)  # lat min, lat max, lon min, lon max


def _inside(lat: float, lon: float, poly: list[tuple[float, float]]) -> bool:
    inside = False
    j = len(poly) - 1
    for i in range(len(poly)):
        yi, xi = poly[i]
        yj, xj = poly[j]
        if (yi > lat) != (yj > lat) and lon < (xj - xi) * (lat - yi) / (yj - yi) + xi:
            inside = not inside
        j = i
    return inside


def country_for_point(lat: float, lon: float) -> str | None:
    """'PL', 'ES' or None (outside both, or outside the valid lat/lon range)."""
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    if _inside(lat, lon, POLY_PL):
        return "PL"
    if _inside(lat, lon, POLY_ES):
        return "ES"
    la0, la1, lo0, lo1 = BBOX_BALEARICS
    if la0 <= lat <= la1 and lo0 <= lon <= lo1:
        return "ES"
    return None


# --- geocoding --------------------------------------------------------------------

def _norm(name: str) -> str:
    folded = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    return folded.casefold().strip()


def _km(a: dict, b: dict) -> float:
    dlat = math.radians(b["latitude"] - a["latitude"])
    dlon = math.radians(b["longitude"] - a["longitude"]) * math.cos(math.radians(a["latitude"]))
    return 6371.0 * math.hypot(dlat, dlon)


_NAME_PARTS = re.compile(r"[,;/()]")


def _places(name: str, fetch: Fetch, countries: tuple[str, ...]) -> tuple[list[dict], list[str]]:
    """Populated places in `countries` for one name, largest first (and the errors)."""
    results, errors = [], []
    for cc in countries:
        r = fetch(GEOCODE_URL, {"name": name, "count": 10, "language": "en", "format": "json", "countryCode": cc})
        if not r["ok"]:
            errors.append(f"{cc}: {r['error']}")
            continue
        results.extend(r["data"].get("results") or [])
    places = [
        {
            "name": p.get("name"),
            "admin1": p.get("admin1"),
            "admin2": p.get("admin2"),
            "country_code": p.get("country_code"),
            "latitude": round(float(p["latitude"]), 4),
            "longitude": round(float(p["longitude"]), 4),
            "population": p.get("population"),
            "feature_code": p.get("feature_code"),
        }
        for p in results
        if p.get("country_code") in countries and str(p.get("feature_code", "")).startswith("PPL")
    ]
    places.sort(key=lambda p: p["population"] or 0, reverse=True)
    return places, errors


def _by_parts(parts: list[str], fetch: Fetch, countries: tuple[str, ...]) -> tuple[list[dict], list[str], bool]:
    """A name written with its province ("Tarragona, La Riera de Gaià"), which Open-Meteo
    does not find as a whole (real use, 2026-12-03): look each part up and keep the exact
    matches whose region or district is another part. With none confirmed, every part's
    exact matches (or all its matches) are candidates. Returns (places, errors, exact)."""
    found, errors = {}, []
    for part in parts:
        places, errs = _places(part, fetch, countries)
        found[part], errors = places, errors + errs
    confirmed = [p for part, places in found.items() for p in places
                 if _norm(p["name"] or "") == _norm(part)
                 and any(_norm(other) in (_norm(p["admin1"] or ""), _norm(p["admin2"] or ""))
                         for other in parts if other != part)]
    if confirmed:
        return confirmed, errors, True
    exact = [p for part, places in found.items() for p in places if _norm(p["name"] or "") == _norm(part)]
    return exact or [p for places in found.values() for p in places], errors, bool(exact)


def geocode(name: str, *, fetch: Fetch = fetch_json, countries: tuple[str, ...] = ("PL", "ES")) -> dict:
    """Place name -> candidates in Poland and Spain.

    `ambiguous` is True when two or more distinct places (more than 10 km apart)
    have exactly this name, or when there is no exact match but several partial ones.
    The agent decides whether to ask the farmer. A name with commas or brackets that
    finds nothing is looked up part by part (`_by_parts`). No candidates: the run asks
    the farmer for a map pin (agent.tools._geocode).
    """
    name = (name or "").strip()
    if len(name) < 2:
        return {"ok": False, "error": "place name is too short"}
    places, errors = _places(name, fetch, countries)
    exact = [p for p in places if _norm(p["name"] or "") == _norm(name)]
    parts = [p.strip() for p in _NAME_PARTS.split(name) if len(p.strip()) >= 2]
    if not places and len(parts) > 1:
        places, more, by_part_exact = _by_parts(parts, fetch, countries)
        errors += more
        exact = places if by_part_exact else []
    if errors and not places:
        return {"ok": False, "error": "; ".join(errors)}
    distinct: list[dict] = []
    for p in exact or places:
        if all(_km(p, q) > 10 for q in distinct):
            distinct.append(p)
    return {
        "ok": True,
        "query": name,
        "candidates": distinct[:5],
        "exact_match": bool(exact),
        "ambiguous": len(distinct) > 1,
        "source": "Open-Meteo Geocoding API (GeoNames)",
    }


# --- history ----------------------------------------------------------------------

def snap(x: float) -> float:
    """Snap a coordinate to the request grid (0.1 deg)."""
    return round(round(x / GRID_DEG) * GRID_DEG, 1)


def history_window(today: date | None = None) -> tuple[int, int]:
    """Last 30 full years. ERA5 lags about 5 days, so early January uses the year before."""
    today = today or date.today()
    last = today.year - 1 if (today.month, today.day) >= (1, 15) else today.year - 2
    return last - HISTORY_YEARS + 1, last


def _finite_number(value, *, nonnegative: bool = False) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) and (not nonnegative or v >= 0) else None


def daily_to_monthly(times: list[str], precip: list, et0: list, complete_years: bool = True) -> Monthly:
    """Sum paired valid daily values, requiring 90% of actual calendar days.

    Omitted dates and invalid values count as missing. Accepted sums are scaled to
    the calendar month. Duplicate/invalid dates and unequal arrays are malformed.
    """
    if len(times) != len(precip) or len(times) != len(et0):
        raise ValueError("daily arrays have unequal lengths")
    sums: dict[tuple[int, int], list[float]] = {}
    seen = set()
    for t, p, e in zip(times, precip, et0):
        d = date.fromisoformat(t)
        if d.isoformat() != t or d in seen:
            raise ValueError("invalid or duplicate daily date")
        seen.add(d)
        acc = sums.setdefault((d.year, d.month), [0.0, 0.0, 0])
        p, e = _finite_number(p, nonnegative=True), _finite_number(e, nonnegative=True)
        if p is None or e is None:
            continue
        acc[0] += p
        acc[1] += e
        acc[2] += 1
    monthly: Monthly = {}
    for (y, m), (p, e, n_ok) in sums.items():
        expected = calendar.monthrange(y, m)[1]
        if n_ok / expected >= MIN_DAY_COVERAGE:
            factor = expected / n_ok
            monthly.setdefault(y, {})[m] = (round(p * factor, 2), round(e * factor, 2))
    if complete_years:
        monthly = {y: ms for y, ms in monthly.items() if len(ms) == 12}
    return dict(sorted(monthly.items()))


def get_history(lat: float, lon: float, *, today: date | None = None, fetch: Fetch = fetch_json) -> dict:
    first, last = history_window(today)
    r = fetch(
        ARCHIVE_URL,
        {
            "latitude": snap(lat), "longitude": snap(lon),
            "start_date": f"{first}-01-01", "end_date": f"{last}-12-31",
            "daily": "precipitation_sum,et0_fao_evapotranspiration", "timezone": "auto",
            "models": "era5",
        },
        timeout=HEAVY_TIMEOUT_S,
        wait_on_429_s=RATE_LIMIT_WAIT_S,
    )
    if not r["ok"]:
        return _failed(f"ERA5 history unavailable: {r['error']}", r)
    daily = r["data"].get("daily") or {}
    try:
        monthly = daily_to_monthly(daily.get("time", []), daily.get("precipitation_sum", []),
                                   daily.get("et0_fao_evapotranspiration", []))
    except (TypeError, ValueError) as exc:
        return {"ok": False, "error": f"invalid ERA5 daily data: {exc}"}
    if len(monthly) < 20:
        return {"ok": False, "error": f"only {len(monthly)} complete years of ERA5 data"}
    return {
        "ok": True,
        "monthly": monthly,
        "first_year": min(monthly),
        "last_year": max(monthly),
        "n_years": len(monthly),
        "elevation_m": r["data"].get("elevation"),
        "model": "era5",
        "source": f"Open-Meteo Historical Weather API (ERA5), {min(monthly)}-{max(monthly)}. {ARCHIVE_PAGE}",
    }


# --- projection -------------------------------------------------------------------

def extraterrestrial_radiation(lat_deg: float, doy: int) -> float:
    """Ra in MJ m-2 day-1 (FAO-56 eq. 21)."""
    phi = math.radians(lat_deg)
    dr = 1 + 0.033 * math.cos(2 * math.pi * doy / 365)
    delta = 0.409 * math.sin(2 * math.pi * doy / 365 - 1.39)
    ws = math.acos(max(-1.0, min(1.0, -math.tan(phi) * math.tan(delta))))
    return 24 * 60 / math.pi * 0.0820 * dr * (
        ws * math.sin(phi) * math.sin(delta) + math.cos(phi) * math.cos(delta) * math.sin(ws)
    )


def hargreaves_et0(tmax: float, tmin: float, lat_deg: float, doy: int) -> float:
    """Reference ET0 in mm/day from temperature only (FAO-56 eq. 52)."""
    tmean = (tmax + tmin) / 2
    ra_mm = 0.408 * extraterrestrial_radiation(lat_deg, doy)
    return max(0.0, 0.0023 * (tmean + 17.8) * math.sqrt(max(0.0, tmax - tmin)) * ra_mm)


def _et0_coverage(daily: dict, model: str) -> float:
    values = daily.get(f"et0_fao_evapotranspiration_sum_{model}") or []
    return sum(_finite_number(v, nonnegative=True) is not None for v in values) / len(values) if values else 0.0


def _model_monthly(daily: dict, model: str, lat: float) -> tuple[Monthly, int]:
    times = daily.get("time", [])
    precip = daily.get(f"precipitation_sum_{model}") or [None] * len(times)
    et0 = list(daily.get(f"et0_fao_evapotranspiration_sum_{model}") or [None] * len(times))
    tmax = daily.get(f"temperature_2m_max_{model}") or [None] * len(times)
    tmin = daily.get(f"temperature_2m_min_{model}") or [None] * len(times)
    if any(len(values) != len(times) for values in (precip, et0, tmax, tmin)):
        raise ValueError(f"{model} daily arrays have unequal lengths")
    filled = 0
    for i, t in enumerate(times):
        et0[i] = _finite_number(et0[i], nonnegative=True)
        high, low = _finite_number(tmax[i]), _finite_number(tmin[i])
        if et0[i] is None and high is not None and low is not None and high >= low:
            doy = date.fromisoformat(t).timetuple().tm_yday
            et0[i] = hargreaves_et0(high, low, lat, doy)
            filled += 1
    return daily_to_monthly(times, precip, et0, complete_years=False), filled


def _climate_request(lat: float, lon: float, models: list[str], daily_vars: str, fetch: Fetch) -> dict:
    return fetch(
        CLIMATE_URL,
        {
            "latitude": snap(lat), "longitude": snap(lon),
            "start_date": f"{BASELINE[0]}-01-01", "end_date": f"{FUTURE[1]}-12-31",
            "models": ",".join(models),
            "daily": daily_vars,
        },
        timeout=HEAVY_TIMEOUT_S,
        wait_on_429_s=RATE_LIMIT_WAIT_S,
    )


def _period_means(monthly: Monthly, years: list[int], min_coverage: float = 1.0) -> dict[int, tuple[float, float]]:
    out = {}
    for m in range(1, 13):
        vals = [monthly[y][m] for y in years if y in monthly and m in monthly[y]]
        if years and len(vals) >= math.ceil(len(years) * min_coverage):
            out[m] = (sum(v[0] for v in vals) / len(vals), sum(v[1] for v in vals) / len(vals))
    return out


def _projection_periods(per_model: dict[str, Monthly], reference_years: list[int]) -> tuple[dict, dict]:
    # Require all reference years to match the observed sample exactly. Future models
    # may omit one year (some HighResMIP responses stop in 2049), but no month is invented.
    base = {k: _period_means(v, reference_years) for k, v in per_model.items()}
    fut = {k: _period_means(v, list(range(FUTURE[0], FUTURE[1] + 1)), MIN_FUTURE_YEAR_COVERAGE)
           for k, v in per_model.items()}
    usable = [k for k in per_model if len(base[k]) == 12 and len(fut[k]) == 12]
    return {k: base[k] for k in usable}, {k: fut[k] for k in usable}


def change_factors(per_model: dict[str, Monthly], *, reference_years: list[int] | None = None) -> dict[str, dict[int, float]]:
    """Ensemble-mean monthly ratios future/baseline for precipitation and ET0."""
    reference_years = reference_years if reference_years is not None else list(range(BASELINE[0], BASELINE[1] + 1))
    lo, hi = FACTOR_BOUNDS
    out = {"precip": {}, "et0": {}}
    base, fut = _projection_periods(per_model, reference_years)
    if not base:
        raise ValueError("insufficient CMIP6 reference/future coverage for all calendar months")
    for m in range(1, 13):
        models = list(base)
        for idx, var in ((0, "precip"), (1, "et0")):
            b = sum(base[k][m][idx] for k in models) / len(models)
            f = sum(fut[k][m][idx] for k in models) / len(models)
            ratio = f / b if b >= 1.0 else 1.0  # near-zero baselines give meaningless ratios
            out[var][m] = round(min(hi, max(lo, ratio)), 3)
    return out


def apply_delta(historical: Monthly, factors: dict[str, dict[int, float]]) -> Monthly:
    """Scale the last 16 historical years and relabel them 2035-2050."""
    n = FUTURE[1] - FUTURE[0] + 1
    recent = sorted(historical)[-n:]
    return {
        FUTURE[0] + i: {
            m: (round(p * factors["precip"][m], 2), round(e * factors["et0"][m], 2))
            for m, (p, e) in historical[y].items()
        }
        for i, y in enumerate(recent)
    }


def get_projection(lat: float, lon: float, historical: Monthly, *, fetch: Fetch = fetch_json) -> dict:
    """Future-climate monthly weather by the delta method.

    One request for precipitation and ET0 (kept small for the free tier); a second,
    temperature-only request is made only for models whose ET0 is mostly missing.
    """
    r = _climate_request(lat, lon, list(CLIMATE_MODELS), "precipitation_sum,et0_fao_evapotranspiration_sum", fetch)
    if not r["ok"]:
        return _failed(f"CMIP6 projection unavailable: {r['error']}", r)
    daily = dict(r["data"].get("daily") or {})
    need_temps = [m for m in CLIMATE_MODELS
                  if daily.get(f"precipitation_sum_{m}") and _et0_coverage(daily, m) < MIN_DAY_COVERAGE]
    if need_temps:
        t = _climate_request(lat, lon, need_temps, "temperature_2m_max,temperature_2m_min", fetch)
        if not t["ok"] and t.get("status") == 429:  # never silently fewer climate models
            return _failed(f"CMIP6 projection unavailable: {t['error']}", t)
        if t["ok"]:
            temperature_daily = t["data"].get("daily") or {}
            if temperature_daily.get("time") != daily.get("time"):
                return {"ok": False, "error": "invalid CMIP6 temperature fallback: dates do not match"}
            for key, values in temperature_daily.items():
                if key != "time":
                    daily[key] = values
    per_model, filled_by_model = {}, {}
    for model in CLIMATE_MODELS:
        try:
            monthly, filled = _model_monthly(daily, model, lat)
        except (TypeError, ValueError) as exc:
            return {"ok": False, "error": f"invalid CMIP6 daily data: {exc}"}
        if monthly:
            per_model[model] = monthly
            filled_by_model[model] = filled
    if not per_model:
        return {"ok": False, "error": "no CMIP6 model returned usable data"}
    if len(historical) < FUTURE[1] - FUTURE[0] + 1:
        return {"ok": False, "error": "not enough historical years to build the future scenario"}
    reference_years = sorted(historical)[-(FUTURE[1] - FUTURE[0] + 1):]
    if reference_years[0] < BASELINE[0] or reference_years[-1] >= FUTURE[0]:
        return {"ok": False, "error": "historical reference years outside the climate reference window"}
    usable, _ = _projection_periods(per_model, reference_years)
    if not usable:
        return {"ok": False, "error": "insufficient CMIP6 reference/future coverage for all calendar months"}
    excluded = sorted(set(CLIMATE_MODELS) - set(usable))
    per_model = {k: per_model[k] for k in usable}
    factors = change_factors(per_model, reference_years=reference_years)
    return {
        "ok": True,
        "monthly": apply_delta(historical, factors),
        "change_factors": factors,
        "reference_years": reference_years,
        "models": sorted(per_model),
        "excluded_models": excluded,
        "coverage_policy": "all reference years and at least 90% of future years for every calendar month",
        "hargreaves_days": sum(filled_by_model[k] for k in per_model),
        "method": (
            f"Delta method: mean of {len(per_model)} CMIP6 models, monthly change "
            f"{FUTURE[0]}-{FUTURE[1]} vs matching reference years "
            f"{reference_years[0]}-{reference_years[-1]} (exact years in reference_years), "
            f"applied to those {len(reference_years)} ERA5 years"
        ),
        "source": f"Open-Meteo Climate API (CMIP6 HighResMIP: {', '.join(sorted(per_model))}). {CLIMATE_PAGE}",
    }


# --- summaries for the agent -----------------------------------------------------

def season_summary(monthly: Monthly, months: list[int]) -> dict:
    """Compact facts about one season window (no daily data, few tokens)."""
    rows = [(y, sum(ms[m][0] for m in months), sum(ms[m][1] for m in months))
            for y, ms in monthly.items() if all(m in ms for m in months)]
    if not rows:
        return {"n_years": 0}
    rows.sort(key=lambda r: r[1])
    return {
        "n_years": len(rows),
        "months": months,
        "mean_precip_mm": round(sum(r[1] for r in rows) / len(rows)),
        "mean_et0_mm": round(sum(r[2] for r in rows) / len(rows)),
        "driest_year": {"year": rows[0][0], "precip_mm": round(rows[0][1])},
        "wettest_year": {"year": rows[-1][0], "precip_mm": round(rows[-1][1])},
    }
