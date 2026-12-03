"""Loads data/crops.yaml and data/defaults.yaml and turns them into model inputs.

Monthly Kc comes from the FAO-56 method: a daily piecewise-linear Kc curve built
from the stage lengths (Table 11) and Kc ini / mid / end (Table 12), summed per
calendar month and divided by the days in that month, so that
`ETc = sum(kc_month[m] * ET0_month[m])` (SPEC section 7).
"""
from __future__ import annotations

import calendar
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path

import yaml

from core.model import CropParams, Economics, SystemParams

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
CROPS = ("maize", "potato", "sugar_beet")
COUNTRIES = ("PL", "ES")
REFERENCE_YEAR = 2001  # non-leap; seasons are fixed calendar windows


@lru_cache(maxsize=None)
def load_crops() -> dict:
    return yaml.safe_load((DATA_DIR / "crops.yaml").read_text())["crops"]


@lru_cache(maxsize=None)
def load_defaults() -> dict:
    return yaml.safe_load((DATA_DIR / "defaults.yaml").read_text())


def _crop(crop: str) -> dict:
    crops = load_crops()
    if crop not in crops:
        raise KeyError(f"unsupported crop {crop!r}; supported: {', '.join(CROPS)}")
    return crops[crop]


def kc_curve(stages: list[int], kc_ini: float, kc_mid: float, kc_end: float) -> list[float]:
    """Daily Kc over the season (FAO-56 eq. 66), day 1 to sum(stages)."""
    l_ini, l_dev, l_mid, l_late = stages
    curve = []
    for day in range(1, sum(stages) + 1):
        if day <= l_ini:
            kc = kc_ini
        elif day <= l_ini + l_dev:
            kc = kc_ini + (day - l_ini) / l_dev * (kc_mid - kc_ini)
        elif day <= l_ini + l_dev + l_mid:
            kc = kc_mid
        else:
            kc = kc_mid + (day - l_ini - l_dev - l_mid) / l_late * (kc_end - kc_mid)
        curve.append(kc)
    return curve


def season_window(crop: str, country: str) -> tuple[date, date]:
    """First and last day of the season in the reference year."""
    s = _crop(crop)["seasons"][country]
    month, day = (int(x) for x in s["planting"].split("-"))
    start = date(REFERENCE_YEAR, month, day)
    end = start + timedelta(days=sum(s["stages"]) - 1)
    if end.year != REFERENCE_YEAR:
        raise ValueError(f"{crop} season in {country} crosses the year end")
    return start, end


@lru_cache(maxsize=None)
def monthly_coefficients(crop: str, country: str) -> tuple[dict[int, float], dict[int, float]]:
    """(kc_month, season_frac) for one crop and country."""
    c = _crop(crop)
    stages = c["seasons"][country]["stages"]
    curve = kc_curve(stages, c["kc"]["ini"]["value"], c["kc"]["mid"]["value"], c["kc"]["end"]["value"])
    start, _ = season_window(crop, country)
    kc_sum: dict[int, float] = {}
    days: dict[int, int] = {}
    for i, kc in enumerate(curve):
        m = (start + timedelta(days=i)).month
        kc_sum[m] = kc_sum.get(m, 0.0) + kc
        days[m] = days.get(m, 0) + 1
    month_len = {m: calendar.monthrange(REFERENCE_YEAR, m)[1] for m in kc_sum}
    kc_month = {m: kc_sum[m] / month_len[m] for m in sorted(kc_sum)}
    season_frac = {m: days[m] / month_len[m] for m in sorted(days)}
    return kc_month, season_frac


def season_months(crop: str, country: str) -> list[int]:
    return list(monthly_coefficients(crop, country)[0])


def default_ym(crop: str, country: str) -> dict:
    """{'value', 'source', 'status'} for the unstressed yield default."""
    return dict(_crop(crop)["default_ym_t_ha"][country])


def plausible_yield(crop: str) -> tuple[float, float]:
    lo, hi = _crop(crop)["plausible_yield_t_ha"]
    return float(lo), float(hi)


def crop_params(crop: str, country: str, price_eur_t: float, ym_t_ha: float | None = None) -> CropParams:
    c = _crop(crop)
    kc_month, season_frac = monthly_coefficients(crop, country)
    return CropParams(
        key=crop,
        ky=c["ky"]["value"],
        kc_month=kc_month,
        season_frac=season_frac,
        ym=ym_t_ha if ym_t_ha is not None else default_ym(crop, country)["value"],
        price=price_eur_t,
        extra_cost_per_t=c["extra_cost_eur_t"][country]["value"],
        max_ym=c["max_ym_t_ha"]["value"],
    )


def system_params(country: str, overrides: dict[str, dict] | None = None) -> list[SystemParams]:
    """The three systems with defaults; `overrides[system][field]` replaces a value."""
    overrides = overrides or {}
    out = []
    for key, s in load_defaults()["systems"].items():
        o = overrides.get(key, {})
        out.append(SystemParams(
            key=key,
            efficiency=o.get("efficiency", s["efficiency"]["value"]),
            lifetime=int(o.get("lifetime_years", s["lifetime_years"]["value"])),
            capex_per_ha=o.get("capex_eur_ha", s["capex_eur_ha"][country]["value"]),
            kwh_per_m3=o.get("kwh_per_m3", s["kwh_per_m3"]["value"]),
            annual_cost_per_ha=o.get("annual_cost_eur_ha", s["annual_cost_eur_ha"]["value"]),
            min_field_ha=s["min_field_ha"]["value"],
            labour_eur_m3=o.get("labour_eur_m3", s["labour_eur_m3"]["value"]),
            coverage=o.get("coverage", s["coverage"]["value"]),
        ))
    return out


def default_economics(country: str, water_source: str, **overrides: float) -> Economics:
    d = load_defaults()
    water = d["water_price_eur_m3"][country].get(water_source)
    fixed = d["fixed_capex_eur"]
    values = dict(
        fixed_capex=fixed.get(water_source, fixed["well"])["value"],  # none/unknown: assume a well is needed
        water_price=water["value"] if water else 0.0,
        electricity_price=d["electricity_eur_kwh"][country]["value"],
        om_rate=d["economics"]["om_rate"]["value"],
        discount_rate=d["economics"]["discount_rate"]["value"],
        low_price_factor=d["economics"]["low_price_factor"]["value"],
        s0=d["economics"]["s0_mm"]["value"],
        soil_capacity_mm=d["economics"]["soil_capacity_mm"]["value"],
        practical_rainfed_share=d["economics"]["practical_rainfed_share"]["value"],
    )
    values.update(overrides)
    return Economics(**values)
