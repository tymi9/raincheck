from dataclasses import replace

import pytest

from core import model
from core.model import CalcInputs, CropParams, Economics, SystemParams


def crop(key="test", ky=1.0, kc=None, frac=None, ym=10.0, price=100.0):
    kc = kc or {6: 1.0, 7: 1.0}
    return CropParams(key=key, ky=ky, kc_month=kc, season_frac=frac or {m: 1.0 for m in kc}, ym=ym, price=price)


def system(key="hose_reel", eff=0.75, life=15, capex_ha=1500, kwh=0.5, annual=0.0, min_ha=0.0):
    return SystemParams(key, eff, life, capex_ha, kwh, annual, min_ha)


def weather(years, p, et0, months=(6, 7)):
    return {y: {m: (p, et0) for m in months} for y in years}


def economics(**kw):
    base = dict(fixed_capex=10_000, water_price=0.05, electricity_price=0.15, om_rate=0.03,
                discount_rate=0.06, low_price_factor=0.8, s0=50.0)
    base.update(kw)
    return Economics(**base)


def inputs(hist=None, fut=None, rotation=("test",), crops=None, systems=None, eco=None, ha=10.0, typical=None):
    hist = hist or weather(range(1995, 2025), 40, 150)
    return CalcInputs(
        ha=ha,
        rotation=rotation,
        crops=crops or {"test": crop()},
        systems=systems or [system()],
        economics=eco or economics(),
        historical=hist,
        future=fut or weather(range(2035, 2051), 30, 165),
        typical_yields=typical or {},
    )


# --- effective rain --------------------------------------------------------

@pytest.mark.parametrize("p,expected", [(0, 0), (100, 84.0), (250, 150.0), (300, 155.0), (-5, 0)])
def test_effective_rain_both_branches(p, expected):
    assert model.effective_rain(p) == pytest.approx(expected)


def test_effective_rain_is_continuous_at_250():
    assert model.effective_rain(249.9999) == pytest.approx(model.effective_rain(250.0001), abs=1e-3)


# --- season balance --------------------------------------------------------

def test_etc_hand_calculation():
    c = crop(kc={6: 0.5, 7: 1.2})
    months = {6: (0.0, 100.0), 7: (0.0, 150.0)}
    b = model.season_balance(months, c, s0=0)
    assert b.etc == pytest.approx(0.5 * 100 + 1.2 * 150)


def test_dry_season_needs_irrigation_and_loses_yield():
    b = model.season_balance({6: (20, 150), 7: (20, 150)}, crop(ky=1.25), s0=50)
    peff = 2 * model.effective_rain(20)
    assert b.peff == pytest.approx(peff)
    assert b.eta_rainfed == pytest.approx(peff + 50)
    assert b.i_net == pytest.approx(300 - peff - 50)
    assert b.loss == pytest.approx(1.25 * (1 - (peff + 50) / 300))


def test_wet_season_needs_no_irrigation():
    b = model.season_balance({6: (300, 100), 7: (300, 100)}, crop(), s0=50)
    assert b.i_net == 0
    assert b.loss == 0
    assert b.eta_rainfed == b.etc


def test_partial_month_scales_effective_rain():
    full = model.season_balance({6: (100, 100)}, crop(kc={6: 1.0}, frac={6: 1.0}), 0)
    half = model.season_balance({6: (100, 100)}, crop(kc={6: 1.0}, frac={6: 0.5}), 0)
    assert half.peff == pytest.approx(full.peff / 2)


def test_monthly_balance_does_not_use_later_rain_to_erase_drought():
    b = model.season_balance({6: (0, 75), 7: (250, 75)}, crop(), s0=0)
    assert b.i_net == pytest.approx(75)
    assert b.eta_rainfed == pytest.approx(75)
    assert b.loss == pytest.approx(0.5)


def test_monthly_balance_caps_carryover_and_conserves_water():
    # 150 effective rain, 10 demand -> 40 stored and 100 drained; next month deficit 60.
    b = model.season_balance({6: (250, 10), 7: (0, 100)}, crop(), s0=0, soil_capacity_mm=40)
    assert b.i_net == pytest.approx(60)
    assert b.eta_rainfed == pytest.approx(50)
    assert b.drainage == pytest.approx(100)
    assert b.soil_end == pytest.approx(0)
    assert b.peff == pytest.approx(b.eta_rainfed + b.drainage + b.soil_end)


def test_monthly_balance_uses_calendar_order_and_initial_store():
    # Reverse insertion order cannot move July rain into June.
    b = model.season_balance({7: (250, 75), 6: (0, 75)},
                             crop(kc={7: 1.0, 6: 1.0}), s0=20, soil_capacity_mm=40)
    assert b.i_net == pytest.approx(55)
    assert b.eta_rainfed == pytest.approx(95)
    assert b.soil_end == pytest.approx(40)
    assert b.drainage == pytest.approx(35)


def test_missing_month_raises():
    with pytest.raises(ValueError):
        model.season_balance({6: (10, 100)}, crop(), 50)


@pytest.mark.parametrize("ky,eta,etc,expected", [
    (1.25, 0, 300, 1.0),     # clamped at 1
    (1.0, 300, 300, 0.0),
    (1.1, 150, 300, 0.55),
    (1.0, 10, 0, 0.0),       # no demand, no loss
])
def test_yield_loss_clamp(ky, eta, etc, expected):
    assert model.yield_loss(ky, eta, etc) == pytest.approx(expected)


def test_calibrate_ym():
    assert model.calibrate_ym(7.0, [0.2, 0.4], max_ym=18) == pytest.approx(10.0)
    assert model.calibrate_ym(7.0, [1.0, 1.0], max_ym=18) is None
    assert model.calibrate_ym(7.0, [], max_ym=18) is None


# --- economics -------------------------------------------------------------

def test_npv_matches_hand_annuity():
    annuity = (1 - 1.06 ** -10) / 0.06
    assert model.npv(1000, 200, 0.06, 10) == pytest.approx(-1000 + 200 * annuity)


def test_crf_zero_rate():
    assert model.crf(0, 20) == pytest.approx(0.05)


def test_payback():
    assert model.payback(10_000, 2_000) == 5
    assert model.payback(10_000, 0) is None
    assert model.payback(10_000, -50) is None


@pytest.mark.parametrize("hist,fut,low,verdict", [
    (1, 1, 1, "YES"),
    (1, 1, -1, "MARGINAL"),      # price-sensitive: YES needs all three scenarios
    (1, 1, 0, "MARGINAL"),       # zero is not > 0
    (1, -1, 1, "MARGINAL"),
    (1, -1, -1, "MARGINAL"),
    (-1, 1, 1, "NO"),            # future-only gains are NO: historical must pay first
    (0, 1, -1, "NO"),
    (0, 0, 0, "NO"),
])
def test_verdict_rule(hist, fut, low, verdict):
    assert model.verdict_rule(hist, fut, low) == verdict


def test_percentile_matches_numpy_linear():
    np = pytest.importorskip("numpy")
    vals = [5, 1, 9, 3, 7, 2]
    for q in (0, 10, 50, 90, 100):
        assert model.percentile(vals, q) == pytest.approx(np.percentile(vals, q))


def test_rotation_assignment():
    rot = ("maize", "potato", "sugar_beet")
    assert [model.crop_for_season(rot, i) for i in range(5)] == ["maize", "potato", "sugar_beet", "maize", "potato"]


# --- simulate --------------------------------------------------------------

def test_simulate_shape():
    r = model.simulate(inputs(systems=[system("drip", 0.9, 12), system("hose_reel"), system("center_pivot", 0.85, 25)]))
    assert set(r["systems"]) == {"drip", "hose_reel", "center_pivot"}
    for s in r["systems"].values():
        assert set(s["scenarios"]) == set(model.SCENARIOS)
        assert s["rule_verdict"] in {"YES", "MARGINAL", "NO"}
    first = r["series"]["historical"]["drip"][0]
    assert set(first) == {"year", "crop", "net_benefit_eur"}
    assert (first["year"], first["crop"]) == (1995, "test")
    assert isinstance(first["net_benefit_eur"], int)
    assert len(r["series"]["historical"]["drip"]) == 30
    assert len(r["series"]["future"]["drip"]) == 16
    assert "series" not in model.summary_for_agent(r)


def test_capex_and_water_formulas():
    hist = weather(range(2000, 2010), 0, 150)  # no rain: i_net = 300 - 0 - 50 = 250 mm
    r = model.simulate(inputs(hist=hist, ha=20.0))
    s = r["systems"]["hose_reel"]
    assert s["capex_eur"] == 10_000 + 1500 * 20
    assert s["scenarios"]["historical"]["water_m3_mean"] == round(250 / 0.75 * 10 * 20)


def test_benefit_formula_one_year():
    hist = weather([2000], 0, 150)
    eco = economics(om_rate=0.03, water_price=0.05, electricity_price=0.15)
    r = model.simulate(inputs(hist=hist, ha=10.0, eco=eco))
    loss = min(1.0, 1.0 * (1 - 50 / 300))
    water = 250 / 0.75 * 10 * 10
    capex = 10_000 + 1500 * 10
    expected = 10 * loss * 10 * 100 - water * 0.05 - water * 0.5 * 0.15 - 0.03 * capex
    assert r["series"]["historical"]["hose_reel"][0]["net_benefit_eur"] == round(expected)


def test_extra_tonne_cost_and_labour_reduce_benefit():
    hist = weather([2000], 0, 150)
    eco = economics(om_rate=0.03, water_price=0.05, electricity_price=0.15)
    c = replace(crop(), extra_cost_per_t=20.0)
    sysp = replace(system(), labour_eur_m3=0.02)
    r = model.simulate(inputs(hist=hist, ha=10.0, eco=eco, crops={"test": c}, systems=[sysp]))
    loss = 1 - 50 / 300
    gain_t = 10 * loss * 10                       # Ym 10 t/ha x loss x 10 ha
    water = 250 / 0.75 * 10 * 10
    capex = 10_000 + 1500 * 10
    expected = gain_t * (100 - 20) - water * (0.05 + 0.5 * 0.15 + 0.02) - 0.03 * capex
    assert r["series"]["historical"]["hose_reel"][0]["net_benefit_eur"] == round(expected)
    assert r["inputs"]["extra_cost_eur_t"] == {"test": 20.0}
    assert r["systems"]["hose_reel"]["labour_eur_m3"] == 0.02


def test_pivot_coverage_scales_capex_water_and_gain():
    hist = weather([2000], 0, 150)
    eco = economics(om_rate=0.03, water_price=0.05, electricity_price=0.15)
    pivot = replace(system(key="center_pivot", eff=0.85, life=25, capex_ha=2000, kwh=0.33), coverage=0.78)
    r = model.simulate(inputs(hist=hist, ha=40.0, eco=eco, systems=[pivot]))
    s = r["systems"]["center_pivot"]
    irrigated = 40 * 0.78                          # corners of a square field stay rainfed
    capex = 10_000 + 2000 * irrigated
    water = 250 / 0.85 * 10 * irrigated
    loss = 1 - 50 / 300
    expected = 10 * loss * irrigated * 100 - water * (0.05 + 0.33 * 0.15) - 0.03 * capex
    assert s["irrigated_ha"] == pytest.approx(irrigated) and s["coverage"] == 0.78
    assert s["capex_eur"] == round(capex)
    assert s["scenarios"]["historical"]["water_m3_mean"] == round(water)
    assert r["series"]["historical"]["center_pivot"][0]["net_benefit_eur"] == round(expected)
    # per-ha yields are per irrigated ha, so they do not change with coverage
    full = model.simulate(inputs(hist=hist, ha=40.0, eco=eco, systems=[replace(pivot, coverage=1.0)]))
    assert (s["scenarios"]["historical"]["yield_gain_t_ha_mean"]
            == full["systems"]["center_pivot"]["scenarios"]["historical"]["yield_gain_t_ha_mean"])


def test_low_price_cut_does_not_touch_extra_tonne_cost():
    eco = economics(water_price=0, electricity_price=0, om_rate=0)
    c = replace(crop(), extra_cost_per_t=30.0)
    sc = model.simulate(inputs(eco=eco, crops={"test": c}))["systems"]["hose_reel"]["scenarios"]
    base = model.simulate(inputs(eco=eco))["systems"]["hose_reel"]["scenarios"]
    gain_value = base["historical"]["mean_net_benefit_eur"]      # gain_t x 100
    # historical: gain_t x (100 - 30); low price: gain_t x (80 - 30)
    assert sc["historical"]["mean_net_benefit_eur"] == pytest.approx(0.7 * gain_value, abs=1)
    assert sc["low_price"]["mean_net_benefit_eur"] == pytest.approx(0.5 * gain_value, abs=1)


def test_low_price_is_eighty_percent_of_revenue():
    eco = economics(water_price=0, electricity_price=0, om_rate=0)
    r = model.simulate(inputs(eco=eco))
    sc = r["systems"]["hose_reel"]["scenarios"]
    assert sc["low_price"]["mean_net_benefit_eur"] == pytest.approx(0.8 * sc["historical"]["mean_net_benefit_eur"], abs=1)


def test_drier_weather_gives_bigger_benefit():
    wet = model.simulate(inputs(hist=weather(range(1995, 2025), 120, 150)))
    dry = model.simulate(inputs(hist=weather(range(1995, 2025), 20, 150)))
    w = wet["systems"]["hose_reel"]["scenarios"]["historical"]["mean_net_benefit_eur"]
    d = dry["systems"]["hose_reel"]["scenarios"]["historical"]["mean_net_benefit_eur"]
    assert d > w


def test_rotation_per_crop_shares_sum_to_one():
    crops = {"a": crop("a", ky=1.25, price=150), "b": crop("b", ky=1.1, price=280), "c": crop("c", ky=1.0, price=40, ym=70)}
    eco = economics(fixed_capex=0, om_rate=0)
    r = model.simulate(inputs(rotation=("a", "b", "c"), crops=crops, eco=eco, hist=weather(range(1995, 2025), 10, 160)))
    per_crop = r["systems"]["hose_reel"]["scenarios"]["historical"]["per_crop"]
    assert {c: v["n_seasons"] for c, v in per_crop.items()} == {"a": 10, "b": 10, "c": 10}
    assert sum(v["share_of_total_benefit"] for v in per_crop.values()) == pytest.approx(1.0, abs=0.02)
    assert [x["crop"] for x in r["series"]["historical"]["hose_reel"][:4]] == ["a", "b", "c", "a"]


def test_shares_are_none_when_total_benefit_negative():
    eco = economics(fixed_capex=1_000_000)
    r = model.simulate(inputs(eco=eco, hist=weather(range(1995, 2025), 200, 100)))
    pc = r["systems"]["hose_reel"]["scenarios"]["historical"]["per_crop"]["test"]
    assert pc["share_of_total_benefit"] is None
    assert r["systems"]["hose_reel"]["scenarios"]["historical"]["payback_years"] is None


def test_typical_yield_calibrates_ym():
    r = model.simulate(inputs(typical={"test": 6.0}))
    assert r["ym_calibrated"]["test"] is True
    assert r["ym_t_ha"]["test"] > 6.0
    r2 = model.simulate(inputs())
    assert r2["ym_calibrated"]["test"] is False and r2["ym_t_ha"]["test"] == 10.0


def test_calibration_skips_near_zero_rainfed_fraction_and_flags_default():
    # 3% rainfed yield: a reasonable farmer yield must not imply 200 t/ha maize.
    dry = weather(range(2000, 2020), 0, 100)
    inp = inputs(hist=dry, typical={"test": 6.0}, eco=economics(s0=6.0))
    r = model.simulate(inp)
    assert r["ym_t_ha"]["test"] == 10.0
    assert r["ym_calibrated"]["test"] is False
    assert r["yield_calibration"]["test"]["status"] == "skipped_low_rainfed_fraction"
    assert r["warnings"]


def test_calibration_caps_yield_at_sourced_crop_maximum():
    from core import crops as crop_data
    cp = crop_data.crop_params("maize", "ES", 247.7)
    # Enough rainfed yield for calibration, but a large typical yield would inflate Ym.
    h = {y: {m: (0.0, 100.0) for m in range(1, 13)} for y in range(2000, 2020)}
    r = model.simulate(inputs(hist=h, fut=h, crops={"maize": cp}, rotation=["maize"],
                              typical={"maize": 18.0}, eco=economics(s0=250, soil_capacity_mm=300)))
    maximum = crop_data.load_crops()["maize"]["max_ym_t_ha"]["value"]
    assert r["ym_t_ha"]["maize"] == maximum
    assert r["yield_calibration"]["maize"]["status"] == "capped_at_crop_maximum"
    assert r["warnings"]


def test_share_years_pays_uses_capital_charge():
    eco = economics(water_price=0, electricity_price=0, om_rate=0)
    r = model.simulate(inputs(eco=eco))
    s = r["systems"]["hose_reel"]
    hist = s["scenarios"]["historical"]
    # identical weather every year: either every year pays or none does
    pays = hist["mean_net_benefit_eur"] >= s["annual_capital_charge_eur"]
    assert hist["share_years_pays"] == (1.0 if pays else 0.0)


def test_small_field_marks_pivot_unsuitable_and_excludes_it_from_ranking():
    systems = [system("hose_reel"), system("center_pivot", 0.85, 25, capex_ha=1, min_ha=10)]
    r = model.simulate(inputs(systems=systems, ha=5.0))
    assert r["systems"]["center_pivot"]["suitable_for_field"] is False
    assert r["best_system_by_annualised_npv"] == "hose_reel"


def test_rule_verdict_follows_npv():
    eco = economics(fixed_capex=0, water_price=0, electricity_price=0, om_rate=0)
    r = model.simulate(inputs(eco=eco, hist=weather(range(1995, 2025), 0, 200), fut=weather(range(2035, 2051), 0, 200)))
    s = r["systems"]["hose_reel"]
    assert s["scenarios"]["historical"]["npv_eur"] > 0 and s["rule_verdict"] == "YES"
    r = model.simulate(inputs(eco=economics(fixed_capex=10_000_000)))
    assert r["systems"]["hose_reel"]["rule_verdict"] == "NO"


def test_rule_verdict_is_marginal_when_only_low_price_fails():
    # Pays in historical and future climate, but not at a near-zero price.
    eco = economics(fixed_capex=0, water_price=0, electricity_price=0, om_rate=0, low_price_factor=0.01)
    r = model.simulate(inputs(eco=eco, hist=weather(range(1995, 2025), 0, 200), fut=weather(range(2035, 2051), 0, 200)))
    s = r["systems"]["hose_reel"]
    npv = {k: v["npv_eur"] for k, v in s["scenarios"].items()}
    assert npv["historical"] > 0 and npv["future"] > 0 and npv["low_price"] < 0
    assert s["rule_verdict"] == "MARGINAL"


def test_yield_gain_pct_only_where_rainfed_is_viable():
    # 30 mm rain against 150 mm ET0: rainfed yield collapses, % gain would explode
    dry = model.simulate(inputs(hist=weather(range(1995, 2025), 0, 200), fut=weather(range(2035, 2051), 0, 200)))
    h = dry["systems"]["hose_reel"]["scenarios"]["historical"]
    assert h["rainfed_yield_t_ha_mean"] < 0.2 * h["irrigated_yield_t_ha_mean"]
    assert h["yield_gain_pct_mean"] is None and h["yield_gain_t_ha_mean"] > 0
    ok = model.simulate(inputs())["systems"]["hose_reel"]["scenarios"]["historical"]
    assert ok["irrigated_yield_t_ha_mean"] == pytest.approx(ok["rainfed_yield_t_ha_mean"] + ok["yield_gain_t_ha_mean"], abs=0.02)
    assert ok["yield_gain_pct_mean"] == pytest.approx(100 * ok["yield_gain_t_ha_mean"] / ok["rainfed_yield_t_ha_mean"], rel=0.01)


def test_wet_dry_year_benefits_follow_weather_even_when_drought_loses_money():
    hist = {2000: {6: (250, 75), 7: (250, 75)}, 2001: {6: (0, 75), 7: (0, 75)}}
    r = model.simulate(inputs(hist=hist, fut=hist, crops={'test': crop(price=0)}))
    s = r['systems']['hose_reel']['scenarios']['historical']
    # With no crop revenue, drought increases pumping costs and REDUCES benefit.
    assert s['dry_year_p90_eur'] < s['wet_year_p10_eur']
    assert s['wet_year'] == 2000 and s['dry_year'] == 2001
    by_year = {row['year']: row for row in r['series']['historical']['hose_reel']}
    assert s['dry_year_p90_eur'] == by_year[2001]['net_benefit_eur']
    b = model.season_balance(hist[2001], crop(), 50)
    assert s['water_m3_dry_year'] == round(b.i_net / 0.75 * 10 * 10)


def test_weather_year_selection_is_shared_across_rotation_prices_and_systems():
    # Wetter 2000 grows valuable crop A, drier 2001 grows valueless crop B.
    hist = {2000: {6: (50, 100), 7: (50, 100)}, 2001: {6: (0, 100), 7: (0, 100)}}
    inp = inputs(hist=hist, fut=hist, rotation=('a', 'b'),
                 crops={'a': crop('a', price=1000), 'b': crop('b', price=0)},
                 systems=[system('drip', eff=0.9), system('hose_reel', eff=0.7)])
    r = model.simulate(inp)
    for sys in r['systems'].values():
        for s in sys['scenarios'].values():
            assert s['wet_year'] == 2000 and s['dry_year'] == 2001
            assert s['dry_year_p90_eur'] < s['wet_year_p10_eur']
    assert r['weather_years']['historical']['dry']['climatic_deficit_mm'] == 200
    swapped = model.simulate(replace(inp, rotation=('b', 'a')))
    assert swapped['weather_years'] == r['weather_years']


def test_weather_years_use_nearest_rank_and_deterministic_ties():
    hist = weather(range(2000, 2010), 40, 100)
    r = model.simulate(inputs(hist=hist, fut=hist))
    s = r['systems']['hose_reel']['scenarios']['historical']
    assert s['wet_year'] == 2000  # rank ceil(0.1 * 10), ties by year
    assert s['dry_year'] == 2008  # rank ceil(0.9 * 10)
