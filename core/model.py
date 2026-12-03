"""Water balance, yield response and irrigation economics (SPEC section 7).

Pure functions only: no I/O, no network, no model calls. Every number the UI shows
comes from `simulate()`.

Weather is monthly: `{year: {month: (precip_mm, et0_mm)}}`. The water balance
advances chronologically with a capped soil store (SPEC section 7). Monthly Kc
and rainfall are approximations that do not resolve within-month dry spells.
Partial months at the start and end of a season are handled by
`CropParams.kc_month` (already scaled by the share of the month in season) and
`CropParams.season_frac`.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Mapping, Sequence

SYSTEM_KEYS = ("drip", "hose_reel", "center_pivot")
SCENARIOS = ("historical", "future", "low_price")

MonthlyWeather = Mapping[int, Mapping[int, tuple[float, float]]]


@dataclass(frozen=True)
class CropParams:
    key: str
    ky: float
    kc_month: Mapping[int, float]     # month -> sum of daily Kc in season / days in month
    season_frac: Mapping[int, float]  # month -> share of the month inside the season
    ym: float                         # unstressed yield, t/ha (default; may be calibrated)
    price: float                      # EUR per t
    extra_cost_per_t: float = 0.0     # cost that scales with yield: harvest, haulage, sorting, drying
    max_ym: float | None = None      # sourced calibration ceiling; absent -> retain default Ym as ceiling


@dataclass(frozen=True)
class SystemParams:
    key: str
    efficiency: float
    lifetime: int
    capex_per_ha: float
    kwh_per_m3: float
    annual_cost_per_ha: float = 0.0
    min_field_ha: float = 0.0
    labour_eur_m3: float = 0.0        # moving hose-reels etc., per m3 applied
    coverage: float = 1.0             # share of the field the system irrigates (pivot circle in a square: ~0.78)


@dataclass(frozen=True)
class Economics:
    fixed_capex: float
    water_price: float        # EUR per m3
    electricity_price: float  # EUR per kWh
    om_rate: float = 0.03
    discount_rate: float = 0.06
    low_price_factor: float = 0.8
    s0: float = 50.0          # soil water available at sowing, mm
    soil_capacity_mm: float = 90.0  # FAO-56 Example 36 loamy sand at an assumed 1 m depth
    # Rainfed yield below this share of the irrigated yield: the crop is practically always
    # irrigated there (MAPA secano vs regadío; data/defaults.yaml economics.practical_rainfed_share)
    practical_rainfed_share: float = 0.40


@dataclass(frozen=True)
class CalcInputs:
    ha: float
    rotation: Sequence[str]
    crops: Mapping[str, CropParams]
    systems: Sequence[SystemParams]
    economics: Economics
    historical: MonthlyWeather
    future: MonthlyWeather
    typical_yields: Mapping[str, float] = field(default_factory=dict)


@dataclass(frozen=True)
class SeasonBalance:
    etc: float
    peff: float
    eta_rainfed: float
    i_net: float
    loss: float
    drainage: float
    soil_end: float


# --- water balance and yield response ----------------------------------------

MIN_RAINFED_SHARE = 0.2  # rainfed yield below 20% of irrigated: report gain in t/ha only
MIN_CALIBRATION_RAINFED_SHARE = 0.1  # SPEC §7 numerical safeguard, not an agronomic constant


def effective_rain(p_mm: float) -> float:
    """Monthly USDA-SCS effective rainfall (as in FAO CROPWAT), mm."""
    p = max(0.0, float(p_mm))
    if p <= 250.0:
        return p * (125.0 - 0.2 * p) / 125.0
    return 125.0 + 0.1 * p


def yield_loss(ky: float, eta: float, etc: float) -> float:
    """FAO-33 relative yield loss, clamped to [0, 1]."""
    if etc <= 0:
        return 0.0
    return min(1.0, max(0.0, ky * (1.0 - eta / etc)))


def season_balance(months: Mapping[int, tuple[float, float]], crop: CropParams, s0: float,
                   soil_capacity_mm: float = 90.0) -> SeasonBalance:
    """Monthly bucket balance; excess rain drains and cannot cancel earlier deficits.

    Irrigation supplies only each month's unmet ETc. This leaves the same end-month
    store as the rainfed balance, so total net irrigation is sum(ETc_month - ETa_month).
    Effective rainfall is assumed available during its month; intramonth timing is unresolved.
    """
    if not (math.isfinite(s0) and math.isfinite(soil_capacity_mm) and 0 <= s0 <= soil_capacity_mm):
        raise ValueError("initial soil water must be between zero and the finite soil capacity")
    missing = [m for m in crop.kc_month if m not in months]
    if missing:
        raise ValueError(f"weather is missing months {missing} for {crop.key}")
    etc = peff = eta = deficit = drainage = 0.0
    store = s0
    for m in sorted(crop.kc_month):
        demand = crop.kc_month[m] * months[m][1]
        rain = crop.season_frac[m] * effective_rain(months[m][0])
        available = store + rain
        actual = min(demand, available)
        surplus = available - actual
        drainage += max(0.0, surplus - soil_capacity_mm)
        store = min(soil_capacity_mm, surplus)
        etc += demand
        peff += rain
        eta += actual
        deficit += demand - actual
    return SeasonBalance(
        etc=etc,
        peff=peff,
        eta_rainfed=eta,
        i_net=deficit,
        loss=yield_loss(crop.ky, eta, etc),
        drainage=drainage,
        soil_end=store,
    )


def calibrate_ym(typical_yield: float, losses: Sequence[float], *, max_ym: float) -> float | None:
    """Bound the calibrated yield; None means the weather cannot support calibration.

    The 10% minimum rainfed fraction limits amplification to tenfold before applying
    the crop ceiling. Empty history cannot calibrate a farm's typical yield either.
    """
    if not math.isfinite(typical_yield) or typical_yield <= 0 or not math.isfinite(max_ym) or max_ym <= 0:
        raise ValueError("typical yield and maximum yield must be finite and positive")
    mean_relative = sum(1.0 - l for l in losses) / len(losses) if losses else 0.0
    if mean_relative < MIN_CALIBRATION_RAINFED_SHARE:
        return None
    return min(max_ym, typical_yield / mean_relative)


# --- economics ----------------------------------------------------------------

def crf(rate: float, years: int) -> float:
    """Capital recovery factor: annual payment per EUR of capex over `years`."""
    if years <= 0:
        raise ValueError("lifetime must be positive")
    if rate == 0:
        return 1.0 / years
    g = (1.0 + rate) ** years
    return rate * g / (g - 1.0)


def npv(capex: float, annual_benefit: float, rate: float, years: int) -> float:
    """NPV of a constant annual benefit over the system lifetime."""
    return -capex + annual_benefit / crf(rate, years)


def payback(capex: float, mean_benefit: float) -> float | None:
    """Simple payback in years; None when the system never pays back."""
    if mean_benefit <= 0:
        return None
    return capex / mean_benefit


def web_price_check(price_eur_t: float, web_prices_eur_t: list[float], low_price_factor: float) -> dict:
    """Where an approved web price sits among the usable web prices found for its crop,
    and whether the low-price scenario reaches the lowest of them (eval v3.2: the agent
    took the highest of 36, 61 and 75 EUR/t; prices 20% lower test 60, not 36)."""
    low = min(web_prices_eur_t)
    tested = round(price_eur_t * low_price_factor, 2)
    return {"approved_eur_t": float(price_eur_t), "web_prices_found": len(web_prices_eur_t),
            "lowest_web_eur_t": float(low), "highest_web_eur_t": float(max(web_prices_eur_t)),
            "low_price_scenario_eur_t": tested, "lowest_tested": low >= tested}


SYSTEM_CHOICE = "SYSTEM_CHOICE"
SYSTEM_CHOICE_HEADLINE = ("In this climate this crop is practically always irrigated: the question is which system, "
                          "not whether.")
# Fields that measure the gain over growing the crop without water: only an upper estimate when
# the crop is practically always irrigated (system_choice), so they stay out of the farmer's text.
UPPER_ESTIMATE_FIELDS = ("npv_eur", "annualised_npv_eur", "payback_years", "mean_net_benefit_eur", "wet_year_p10_eur",
                         "dry_year_p90_eur", "share_years_pays", "share_of_total_benefit", "npv_positive",
                         "rule_verdict")


def verdict_rule(npv_historical: float, npv_future: float, npv_low_price: float) -> str:
    """SPEC section 7: YES if NPV > 0 in all three scenarios; MARGINAL if NPV > 0 in
    historical but not in all three; NO otherwise (including future-only gains)."""
    if npv_historical <= 0:
        return "NO"
    return "YES" if npv_future > 0 and npv_low_price > 0 else "MARGINAL"


def expected_verdict(result: dict, system: str) -> str:
    """The verdict an answer recommending `system` must give: SYSTEM_CHOICE where the crop is
    practically always irrigated and the profit passes YES as an upper estimate, otherwise
    the system's rule_verdict."""
    if result.get("system_choice"):
        return SYSTEM_CHOICE
    return result["systems"][system]["rule_verdict"]


def code_best_system(result: dict) -> str | None:
    """The system code ranks first: cheapest per hectare of the whole field in system-choice
    mode, best annualised NPV otherwise."""
    if result.get("system_choice"):
        return result.get("best_system_by_field_cost")
    return result.get("best_system_by_annualised_npv")


def without_upper_estimate(obj):
    """A copy of a calculator result without the profit fields (UPPER_ESTIMATE_FIELDS)."""
    if isinstance(obj, dict):
        return {k: without_upper_estimate(v) for k, v in obj.items() if k not in UPPER_ESTIMATE_FIELDS}
    if isinstance(obj, list):
        return [without_upper_estimate(v) for v in obj]
    return obj


def percentile(values: Sequence[float], q: float) -> float:
    """Linear-interpolated percentile (same as numpy's default), q in [0, 100]."""
    if not values:
        raise ValueError("no values")
    s = sorted(values)
    pos = (len(s) - 1) * q / 100.0
    lo, hi = math.floor(pos), math.ceil(pos)
    return s[lo] + (s[hi] - s[lo]) * (pos - lo)


# --- full simulation ----------------------------------------------------------

def crop_for_season(rotation: Sequence[str], index: int) -> str:
    """SPEC section 7: crop in season y = rotation[y mod len(rotation)] (y counted from 0)."""
    return rotation[index % len(rotation)]


def _round(x: float | None, nd: int = 0):
    if x is None:
        return None
    return int(round(x)) if nd == 0 else round(x, nd)


def simulate(inp: CalcInputs) -> dict:
    """3 systems x 3 scenarios, single crop or rotation. Returns JSON-ready dict.

    `series` holds the year-by-year net benefit for the chart; everything else is
    the summary the agent and the UI read.
    """
    if not inp.rotation:
        raise ValueError("rotation must name at least one crop")
    eco = inp.economics

    # Calibrate Ym per crop on the historical weather (as if grown every year).
    ym: dict[str, float] = {}
    calibration: dict[str, dict] = {}
    warnings = []
    for c in dict.fromkeys(inp.rotation):
        crop = inp.crops[c]
        maximum = crop.max_ym if crop.max_ym is not None else crop.ym
        ym[c] = crop.ym
        calibration[c] = {"status": "default", "mean_rainfed_fraction": None, "max_ym_t_ha": maximum}
        if c in inp.typical_yields:
            losses = [season_balance(inp.historical[y], crop, eco.s0, eco.soil_capacity_mm).loss for y in sorted(inp.historical)]
            fraction = sum(1.0 - loss for loss in losses) / len(losses) if losses else 0.0
            calibrated = calibrate_ym(inp.typical_yields[c], losses, max_ym=maximum)
            calibration[c]["mean_rainfed_fraction"] = round(fraction, 4)
            if calibrated is None:
                calibration[c]["status"] = "skipped_low_rainfed_fraction"
                warnings.append(f"{c}: yield calibration skipped because modelled rainfed yield is too low; default yield retained.")
            else:
                ym[c] = calibrated
                capped = inp.typical_yields[c] > maximum * fraction
                calibration[c]["status"] = "capped_at_crop_maximum" if capped else "calibrated"
                if capped:
                    warnings.append(f"{c}: calibrated yield capped at the sourced crop ceiling; the typical yield is not reproduced.")

    weather_for = {"historical": inp.historical, "future": inp.future, "low_price": inp.historical}
    price_factor = {"historical": 1.0, "future": 1.0, "low_price": eco.low_price_factor}

    # Season balances depend on weather and crop, not on the system: compute once.
    seasons: dict[str, list[tuple[int, str, SeasonBalance]]] = {}
    weather_years = {}
    representative_indices = {}
    # Use one common calendar window for the whole rotation, independent of the
    # crop grown in a particular year, prices, soil assumptions and irrigation system.
    weather_months = sorted({m for c in inp.rotation for m in inp.crops[c].kc_month})
    for scen, weather in weather_for.items():
        rows = []
        for i, year in enumerate(sorted(weather)):
            c = crop_for_season(inp.rotation, i)
            rows.append((year, c, season_balance(weather[year], inp.crops[c], eco.s0, eco.soil_capacity_mm)))
        seasons[scen] = rows
        scores = [sum(weather[y][m][1] - weather[y][m][0] for m in weather_months) for y, _, _ in rows]
        ordered = sorted(range(len(rows)), key=lambda i: (scores[i], rows[i][0]))
        wet_i = ordered[max(0, math.ceil(0.10 * len(rows)) - 1)]
        dry_i = ordered[max(0, math.ceil(0.90 * len(rows)) - 1)]
        representative_indices[scen] = wet_i, dry_i
        weather_years[scen] = {
            "definition": "nearest-rank P10 (wet) / P90 (dry) of sum(ET0 - precipitation); ties by year",
            "months": weather_months,
            "wet": {"year": rows[wet_i][0], "climatic_deficit_mm": _round(scores[wet_i], 2)},
            "dry": {"year": rows[dry_i][0], "climatic_deficit_mm": _round(scores[dry_i], 2)},
        }

    # Rainfed share per crop (historical seasons): mean modelled rainfed yield / irrigated yield.
    shares: dict[str, list[float]] = {}
    for _, c, b in seasons["historical"]:
        shares.setdefault(c, []).append(1.0 - b.loss)
    rainfed_share = {c: sum(v) / len(v) for c, v in shares.items()}
    practically_irrigated = all(v < eco.practical_rainfed_share for v in rainfed_share.values())

    systems_out: dict[str, dict] = {}
    series: dict[str, dict[str, list[dict]]] = {s: {} for s in SCENARIOS}
    for sysp in inp.systems:
        # A pivot irrigates a circle, so the corners of the field stay rainfed: capex per ha,
        # water, yield gain and per-ha running costs apply to the irrigated area only.
        irrigated_ha = inp.ha * sysp.coverage
        unwatered_ha = inp.ha - irrigated_ha
        capex = eco.fixed_capex + sysp.capex_per_ha * irrigated_ha
        capital_charge = capex * crf(eco.discount_rate, sysp.lifetime)
        scen_out = {}
        for scen in SCENARIOS:
            benefits, waters, gains, rainfed, running_costs, lost_harvests = [], [], [], [], [], []
            per_crop: dict[str, list[float]] = {}
            per_crop_gain: dict[str, list[float]] = {}
            yearly = []
            for year, c, b in seasons[scen]:
                crop = inp.crops[c]
                y_rainfed = ym[c] * (1.0 - b.loss)
                gain = ym[c] - y_rainfed
                water_m3 = b.i_net / sysp.efficiency * 10.0 * irrigated_ha
                running = (water_m3 * (eco.water_price + sysp.kwh_per_m3 * eco.electricity_price + sysp.labour_eur_m3)
                           + eco.om_rate * capex
                           + sysp.annual_cost_per_ha * irrigated_ha)
                benefit = gain * irrigated_ha * (crop.price * price_factor[scen] - crop.extra_cost_per_t) - running
                # harvest the unwatered area (pivot corners) loses against full irrigation: it gives the
                # rainfed yield instead of the irrigated one, valued at the approved price
                lost = gain * unwatered_ha * crop.price * price_factor[scen]
                benefits.append(benefit)
                running_costs.append(running)
                lost_harvests.append(lost)
                waters.append(water_m3)
                gains.append(gain)
                rainfed.append(y_rainfed)
                per_crop.setdefault(c, []).append(benefit)
                per_crop_gain.setdefault(c, []).append(gain)
                yearly.append({"year": year, "crop": c, "net_benefit_eur": _round(benefit)})
            series[scen][sysp.key] = yearly

            mean_benefit = sum(benefits) / len(benefits)
            mean_running = sum(running_costs) / len(running_costs)
            mean_lost = sum(lost_harvests) / len(lost_harvests)
            total = sum(benefits)
            npv_value = npv(capex, mean_benefit, eco.discount_rate, sysp.lifetime)
            mean_rainfed = sum(rainfed) / len(rainfed)
            mean_gain = sum(gains) / len(gains)
            pb = payback(capex, mean_benefit)
            wet_i, dry_i = representative_indices[scen]
            scen_out[scen] = {
                "n_seasons": len(benefits),
                "first_year": seasons[scen][0][0],
                "last_year": seasons[scen][-1][0],
                "mean_net_benefit_eur": _round(mean_benefit),
                "wet_year": seasons[scen][wet_i][0],
                "dry_year": seasons[scen][dry_i][0],
                "wet_year_p10_eur": _round(benefits[wet_i]),
                "dry_year_p90_eur": _round(benefits[dry_i]),
                "share_years_pays": _round(sum(x >= capital_charge for x in benefits) / len(benefits), 2),
                "payback_years": _round(pb, 1),
                "npv_eur": _round(npv_value),
                "annualised_npv_eur": _round(npv_value * crf(eco.discount_rate, sysp.lifetime)),
                "water_m3_mean": _round(sum(waters) / len(waters)),
                "water_m3_dry_year": _round(waters[dry_i]),
                "running_cost_eur_mean": _round(mean_running),
                "lost_harvest_eur_mean": _round(mean_lost),
                # what the system costs a year per hectare of the whole field: capital charge,
                # running cost and the harvest lost on any unwatered area
                "yearly_cost_eur_per_field_ha": _round((capital_charge + mean_running + mean_lost) / inp.ha),
                "rainfed_yield_t_ha_mean": _round(mean_rainfed, 2),
                "irrigated_yield_t_ha_mean": _round(mean_rainfed + mean_gain, 2),
                "yield_gain_t_ha_mean": _round(mean_gain, 2),
                # % gain only where rainfed farming is viable; otherwise it explodes (Toledo maize: 3,500%)
                "yield_gain_pct_mean": (_round(100.0 * mean_gain / mean_rainfed, 1)
                                        if mean_rainfed >= MIN_RAINFED_SHARE * (mean_rainfed + mean_gain) else None),
                "per_crop": {
                    c: {
                        "n_seasons": len(v),
                        "mean_net_benefit_eur": _round(sum(v) / len(v)),
                        "share_of_total_benefit": _round(sum(v) / total, 2) if total > 0 else None,
                        "yield_gain_t_ha_mean": _round(sum(per_crop_gain[c]) / len(per_crop_gain[c]), 2),
                    }
                    for c, v in per_crop.items()
                },
            }
        suitable = inp.ha >= sysp.min_field_ha
        systems_out[sysp.key] = {
            "capex_eur": _round(capex),
            "annual_capital_charge_eur": _round(capital_charge),
            "lifetime_years": sysp.lifetime,
            "efficiency": sysp.efficiency,
            "kwh_per_m3": sysp.kwh_per_m3,
            "labour_eur_m3": sysp.labour_eur_m3,
            "annual_cost_eur_ha": sysp.annual_cost_per_ha,
            "coverage": sysp.coverage,
            "irrigated_ha": _round(irrigated_ha, 2),
            "unwatered_ha": _round(unwatered_ha, 2),
            "suitable_for_field": suitable,
            "suitability_note": None if suitable else f"needs at least {sysp.min_field_ha:g} ha",
            "scenarios": scen_out,
            "rule_verdict": verdict_rule(scen_out["historical"]["npv_eur"], scen_out["future"]["npv_eur"],
                                         scen_out["low_price"]["npv_eur"]),
        }

    ranked = sorted(
        (k for k, v in systems_out.items() if v["suitable_for_field"]),
        key=lambda k: systems_out[k]["scenarios"]["historical"]["annualised_npv_eur"],
        reverse=True,
    )
    by_cost = sorted((k for k, v in systems_out.items() if v["suitable_for_field"]),
                     key=lambda k: systems_out[k]["scenarios"]["historical"]["yearly_cost_eur_per_field_ha"])
    cheapest = by_cost[0] if by_cost else None
    system_choice = bool(practically_irrigated and cheapest and systems_out[cheapest]["rule_verdict"] == "YES")
    if practically_irrigated:
        names = ", ".join(c.replace("_", " ") for c in rainfed_share).capitalize()
        pct = f"{eco.practical_rainfed_share:.0%}"
        if system_choice:
            warnings.append(f"{names}: in this climate it is practically always irrigated (without water the model "
                            f"gives less than {pct} of the yield with water), so the systems are compared by cost; "
                            "the profit against growing it without water is only an upper estimate, for the "
                            "advisor.")
        else:
            warnings.append(f"{names}: in this climate it is practically always irrigated (without water the model "
                            f"gives less than {pct} of the yield with water); the profit is an upper estimate "
                            "against growing it without water, so the real result is at best this.")
    return {
        "inputs": {
            "ha": inp.ha,
            "rotation": list(inp.rotation),
            "s0_mm": eco.s0,
            "soil_capacity_mm": eco.soil_capacity_mm,
            "practical_rainfed_share": eco.practical_rainfed_share,
            "discount_rate": eco.discount_rate,
            "om_rate": eco.om_rate,
            "low_price_factor": eco.low_price_factor,
            "low_price_drop_pct": round((1 - eco.low_price_factor) * 100, 6),  # "prices 20% lower"
            "fixed_capex_eur": eco.fixed_capex,
            "capex_eur_ha": {s.key: s.capex_per_ha for s in inp.systems},
            "typical_yields_t_ha": dict(inp.typical_yields),
            "water_price_eur_m3": eco.water_price,
            "electricity_price_eur_kwh": eco.electricity_price,
            "crop_prices_eur_t": {c: inp.crops[c].price for c in dict.fromkeys(inp.rotation)},
            "extra_cost_eur_t": {c: inp.crops[c].extra_cost_per_t for c in dict.fromkeys(inp.rotation)},
        },
        "ym_t_ha": {c: _round(v, 2) for c, v in ym.items()},
        "ym_calibrated": {c: calibration[c]["status"] in {"calibrated", "capped_at_crop_maximum"} for c in ym},
        "yield_calibration": calibration,
        "weather_years": weather_years,
        "warnings": warnings,
        "rainfed_share": {c: _round(v, 3) for c, v in rainfed_share.items()},
        "irrigation_practically_required": practically_irrigated,
        "system_choice": system_choice,
        "systems": systems_out,
        "best_system_by_annualised_npv": ranked[0] if ranked else None,
        "best_system_by_field_cost": cheapest,
        "series": series,
    }


def summary_for_agent(result: dict) -> dict:
    """The calculator result without the year-by-year series (saves tokens)."""
    return {k: v for k, v in result.items() if k != "series"}
