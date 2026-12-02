"""Eurostat clients: farm-gate crop prices and electricity prices (SPEC section 6).

Both use the Eurostat dissemination API (JSON-stat 2.0). Results carry the dataset,
period and a human-readable source URL so the approval table can cite them.

- Crop prices: `apri_ap_crpouta` (selling prices of crop products, absolute prices),
  converted to EUR per tonne. The default price is the Olympic average of the latest
  five years (drop the highest and lowest, average the other three), because an
  irrigation system lives 12-25 years and a single year can be a peak (Polish potato
  2024: EUR 276/t, the highest since 2010). The latest year is reported alongside.
- Electricity: `nrg_pc_205` (non-household consumers, bi-annual), band IB
  (20-499 MWh a year, a typical irrigation pump), excluding VAT and other recoverable
  taxes (farms reclaim VAT), latest semester with a value.

"No data" is not a failure: `ok` stays True with the crop listed under `missing`,
so the agent can decide to fall back to web search or the default.
"""
from __future__ import annotations

from datetime import date
from typing import Callable

from core.http import fetch_json

EUROSTAT_API = "https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data"
DATABROWSER = "https://ec.europa.eu/eurostat/databrowser/view/{dataset}/default/table"

CROP_DATASET = "apri_ap_crpouta"
ENERGY_DATASET = "nrg_pc_205"
# crop -> (Eurostat prod_veg code, multiplier from the published unit to EUR per tonne)
CROP_CODES = {
    "maize": ("01500000", 10.0),       # EUR per 100 kg
    "potato": ("05120000", 10.0),      # main crop potatoes, EUR per 100 kg
    "sugar_beet": ("02400000", 1.0),   # EUR per 1000 kg
}
ENERGY_BAND = "MWH20-499"
ENERGY_TAX = "X_VAT"
LOOKBACK_YEARS = 7  # enough to hold five published years
PRICE_YEARS = 5

Fetch = Callable[..., dict]


def parse_jsonstat(data: dict) -> list[dict]:
    """Flatten a JSON-stat 2.0 dataset into rows: {dim: code, ..., 'value', 'status'}."""
    dims = data.get("id") or []
    sizes = data.get("size") or []
    values = data.get("value") or {}
    statuses = data.get("status") or {}
    if isinstance(values, list):
        values = {str(i): v for i, v in enumerate(values) if v is not None}
    if isinstance(statuses, list):
        statuses = {str(i): s for i, s in enumerate(statuses) if s}
    codes = []
    for dim in dims:
        index = data["dimension"][dim]["category"]["index"]
        if isinstance(index, list):
            index = {code: i for i, code in enumerate(index)}
        codes.append({pos: code for code, pos in index.items()})

    rows = []
    for flat, value in values.items():
        if value is None:
            continue
        rest, coords = int(flat), []
        for size in reversed(sizes):
            coords.append(rest % size)
            rest //= size
        coords.reverse()
        row = {dim: codes[i][coords[i]] for i, dim in enumerate(dims)}
        row["value"] = float(value)
        row["status"] = statuses.get(flat)
        rows.append(row)
    return rows


def _period_key(period: str) -> tuple[int, int]:
    """'2024' -> (2024, 0); '2025-S2' -> (2025, 2)."""
    year, _, half = period.partition("-S")
    return int(year), int(half or 0)


def olympic_average(values: list[float]) -> float:
    """Mean after dropping the highest and lowest value (needs 5+ values); plain mean otherwise."""
    if not values:
        raise ValueError("no values")
    if len(values) >= 5:
        values = sorted(values)[1:-1]
    return sum(values) / len(values)


def get_crop_prices(country: str, crops: list[str], *, today: date | None = None, fetch: Fetch = fetch_json) -> dict:
    unknown = [c for c in crops if c not in CROP_CODES]
    if unknown:
        return {"ok": False, "error": f"no Eurostat code for {', '.join(unknown)}"}
    today = today or date.today()
    r = fetch(EUROSTAT_API + "/" + CROP_DATASET, {
        "geo": country,
        "currency": "EUR",
        "prod_veg": [CROP_CODES[c][0] for c in crops],
        "sinceTimePeriod": str(today.year - LOOKBACK_YEARS),
        "lang": "EN",
    })
    if not r["ok"]:
        return {"ok": False, "error": f"Eurostat {CROP_DATASET} unavailable: {r['error']}"}
    rows = parse_jsonstat(r["data"])
    prices, missing = {}, []
    for crop in crops:
        code, to_eur_t = CROP_CODES[crop]
        mine = [row for row in rows if row.get("prod_veg") == code and row.get("geo") == country]
        if not mine:
            missing.append(crop)
            continue
        mine = sorted((r for r in mine if r["value"] is not None), key=lambda row: _period_key(row["time"]))
        if not mine:
            missing.append(crop)
            continue
        recent = mine[-PRICE_YEARS:]
        yearly = {int(r["time"]): round(r["value"] * to_eur_t, 2) for r in recent}
        latest = recent[-1]
        prices[crop] = {
            "eur_t": round(olympic_average(list(yearly.values())), 2),
            "method": "olympic_average_5y" if len(yearly) >= PRICE_YEARS else f"mean_{len(yearly)}y",
            "yearly_eur_t": yearly,
            "latest_eur_t": yearly[int(latest["time"])],
            "year": int(latest["time"]),
            "provisional": latest["status"] == "p",
            "published_unit": "EUR per 1000 kg" if to_eur_t == 1.0 else "EUR per 100 kg",
        }
    return {
        "ok": True,
        "country": country,
        "prices": prices,
        "missing": missing,
        "dataset": CROP_DATASET,
        "source": f"Eurostat {CROP_DATASET} (selling prices of crop products, ex-farm). "
                  + DATABROWSER.format(dataset=CROP_DATASET),
    }


def get_electricity_price(country: str, *, today: date | None = None, fetch: Fetch = fetch_json) -> dict:
    today = today or date.today()
    r = fetch(EUROSTAT_API + "/" + ENERGY_DATASET, {
        "geo": country,
        "nrg_cons": ENERGY_BAND,
        "tax": ENERGY_TAX,
        "currency": "EUR",
        "unit": "KWH",
        "sinceTimePeriod": f"{today.year - 3}-S1",
        "lang": "EN",
    })
    if not r["ok"]:
        return {"ok": False, "error": f"Eurostat {ENERGY_DATASET} unavailable: {r['error']}"}
    rows = [row for row in parse_jsonstat(r["data"]) if row.get("geo") == country]
    if not rows:
        return {"ok": True, "country": country, "eur_kwh": None, "missing": True,
                "dataset": ENERGY_DATASET, "source": DATABROWSER.format(dataset=ENERGY_DATASET)}
    latest = max(rows, key=lambda row: _period_key(row["time"]))
    return {
        "ok": True,
        "country": country,
        "eur_kwh": round(latest["value"], 4),
        "period": latest["time"],
        "provisional": latest["status"] == "p",
        "missing": False,
        "band": "20-499 MWh/year (band IB), excluding VAT and recoverable taxes",
        "dataset": ENERGY_DATASET,
        "source": f"Eurostat {ENERGY_DATASET} (electricity prices for non-household consumers). "
                  + DATABROWSER.format(dataset=ENERGY_DATASET),
    }
