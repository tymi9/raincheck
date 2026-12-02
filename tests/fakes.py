"""Shared offline fakes for the agent, the UI and the eval harness tests: synthetic
monthly weather and injected `Services` (no network, no API)."""
from agent import search, tools

ET0 = [10, 15, 35, 60, 95, 120, 135, 115, 70, 35, 15, 8]
YEARS = range(1996, 2026)


def monthly(et0_factor=1.0, precip=40.0):
    return {y: {m: (precip, ET0[m - 1] * et0_factor) for m in range(1, 13)} for y in YEARS}


def make_services(*, prices_ok=True, missing=(), search=None, calls=None):
    calls = calls if calls is not None else []

    def crop_prices(country, crops):
        calls.append(("crop_prices", country, tuple(crops)))
        if not prices_ok:
            return {"ok": False, "error": "Eurostat apri_ap_crpouta unavailable: timeout"}
        have = {c: {"eur_t": 196.77, "method": "olympic_average_5y", "year": 2024, "latest_eur_t": 276.3}
                for c in crops if c not in missing}
        return {"ok": True, "prices": have, "missing": [c for c in crops if c in missing], "source": "Eurostat test"}

    def do_search(crop, query, country, harness):
        calls.append(("search", crop))
        if search is not None:
            return search(crop, query, country, harness)
        return {"ok": False, "error": search_disabled(), "findings": [], "cost_usd": 0.0}

    return tools.Services(
        geocode=lambda name: {"ok": True, "ambiguous": True, "exact_match": True, "source": "test", "candidates": [
            {"name": "Valencia", "admin1": "Valencia", "admin2": None, "country_code": "ES", "latitude": 39.47,
             "longitude": -0.38},
            {"name": "Valencia", "admin1": "Galicia", "admin2": None, "country_code": "ES", "latitude": 42.47,
             "longitude": -8.63}]},
        history=lambda lat, lon: {"ok": True, "monthly": monthly(), "first_year": 1996, "last_year": 2025,
                                  "n_years": 30, "source": "ERA5 test"},
        projection=lambda lat, lon, hist: {"ok": True, "monthly": monthly(1.1), "reference_years": list(range(2010, 2026)),
                                           "models": ["TEST"], "excluded_models": [], "method": "delta test",
                                           "source": "CMIP6 test"},
        crop_prices=crop_prices,
        energy=lambda country: {"ok": True, "eur_kwh": 0.265, "period": "2026-S1", "missing": False, "source": "Eurostat"},
        search=do_search,
    )


def search_disabled():
    return search.DISABLED
