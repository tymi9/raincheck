import calendar

import pytest

from core import crops, model

# SPEC section 4 seasons
SPEC_MONTHS = {
    ("maize", "PL"): [5, 6, 7, 8, 9],
    ("maize", "ES"): [4, 5, 6, 7, 8, 9],
    ("potato", "PL"): [4, 5, 6, 7, 8, 9],
    ("potato", "ES"): [4, 5, 6, 7, 8, 9],
    ("sugar_beet", "PL"): [4, 5, 6, 7, 8, 9, 10],
    ("sugar_beet", "ES"): [3, 4, 5, 6, 7, 8, 9],
}


@pytest.mark.parametrize("key,months", SPEC_MONTHS.items())
def test_season_months_match_spec(key, months):
    assert crops.season_months(*key) == months


def test_kc_curve_shape():
    curve = crops.kc_curve([10, 10, 10, 10], 0.3, 1.2, 0.6)
    assert len(curve) == 40
    assert curve[0] == 0.3 and curve[9] == 0.3
    assert curve[19] == pytest.approx(1.2) and curve[29] == 1.2
    assert curve[-1] == pytest.approx(0.6)
    assert all(0.3 <= x <= 1.2 for x in curve)


@pytest.mark.parametrize("key", SPEC_MONTHS)
def test_monthly_kc_preserves_seasonal_total(key):
    c = crops.load_crops()[key[0]]
    stages = c["seasons"][key[1]]["stages"]
    curve = crops.kc_curve(stages, c["kc"]["ini"]["value"], c["kc"]["mid"]["value"], c["kc"]["end"]["value"])
    kc_month, frac = crops.monthly_coefficients(*key)
    total = sum(v * calendar.monthrange(crops.REFERENCE_YEAR, m)[1] for m, v in kc_month.items())
    assert total == pytest.approx(sum(curve))
    days = sum(f * calendar.monthrange(crops.REFERENCE_YEAR, m)[1] for m, f in frac.items())
    assert days == pytest.approx(sum(stages))


def test_every_value_has_a_source():
    def walk(node, path):
        if isinstance(node, dict):
            if "value" in node:
                assert node.get("source"), f"{path} has no source"
                assert node.get("status") in {"sourced", "verify", "research"}, f"{path} bad status"
                assert node.get("confidence", "high") in {"high", "medium", "low"}, f"{path} bad confidence"
                if node["status"] == "research":
                    research.append(path)
            for k, v in node.items():
                walk(v, f"{path}.{k}")

    research: list[str] = []
    walk(crops.load_crops(), "crops")
    walk(crops.load_defaults(), "defaults")
    # Block 2D sourced everything except Spanish municipal water (no agricultural tariff found)
    assert research == ["defaults.water_price_eur_m3.ES.municipal"]


def test_unsupported_crop():
    with pytest.raises(KeyError):
        crops.crop_params("wheat", "PL", 200)


def test_crop_params_and_systems():
    p = crops.crop_params("potato", "PL", 276.3)
    assert p.ky == 1.10 and p.price == 276.3 and p.ym == crops.default_ym("potato", "PL")["value"]
    systems = crops.system_params("PL", overrides={"drip": {"capex_eur_ha": 999}})
    assert [s.key for s in systems] == list(model.SYSTEM_KEYS)
    assert systems[0].capex_per_ha == 999


def test_default_economics_with_override():
    eco = crops.default_economics("ES", "canal_river", electricity_price=0.2)
    assert eco.electricity_price == 0.2 and eco.s0 == 50 and eco.discount_rate == 0.06


def test_fixed_capex_depends_on_water_source():
    d = crops.load_defaults()["fixed_capex_eur"]
    assert crops.default_economics("PL", "well").fixed_capex == d["well"]["value"]
    assert crops.default_economics("ES", "canal_river").fixed_capex == d["canal_river"]["value"]
    assert crops.default_economics("PL", "municipal").fixed_capex == d["municipal"]["value"]
    # no water source yet: the farmer would have to drill a well
    assert crops.default_economics("PL", "none").fixed_capex == d["well"]["value"]
    assert d["canal_river"]["value"] < d["well"]["value"]


def test_per_tonne_costs_and_labour_are_loaded():
    for country in ("PL", "ES"):
        for key in ("maize", "potato", "sugar_beet"):
            p = crops.crop_params(key, country, 100.0)
            assert 0 < p.extra_cost_per_t < 100.0
        labour = {s.key: s.labour_eur_m3 for s in crops.system_params(country)}
        assert labour["hose_reel"] > 0 and labour["drip"] == 0 and labour["center_pivot"] == 0
    assert crops.system_params("PL", overrides={"hose_reel": {"labour_eur_m3": 0.05}})[1].labour_eur_m3 == 0.05


def test_only_the_pivot_leaves_corners_unirrigated():
    cover = {s.key: s.coverage for s in crops.system_params("ES")}
    assert cover == {"drip": 1.0, "hose_reel": 1.0, "center_pivot": 0.78}
    assert crops.system_params("PL", overrides={"center_pivot": {"coverage": 0.83}})[2].coverage == 0.83  # endgun


def test_full_pipeline_on_defaults_runs():
    hist = {y: {m: (40.0, 120.0) for m in range(1, 13)} for y in range(1995, 2025)}
    fut = {y: {m: (35.0, 130.0) for m in range(1, 13)} for y in range(2035, 2051)}
    rot = ("maize", "potato", "sugar_beet")
    inp = model.CalcInputs(
        ha=60.0,
        rotation=rot,
        crops={c: crops.crop_params(c, "PL", crops.load_defaults()["crop_prices_eur_t"]["PL"][c]["value"]) for c in rot},
        systems=crops.system_params("PL"),
        economics=crops.default_economics("PL", "well"),
        historical=hist,
        future=fut,
    )
    r = model.simulate(inp)
    pc = r["systems"]["hose_reel"]["scenarios"]["historical"]["per_crop"]
    assert set(pc) == set(rot)


def test_spanish_maincrop_potato_calendar_matches_price_category():
    from core import prices
    start, end = crops.season_window('potato', 'ES')
    # MAPA national main-season sowing peak is April; FAO-56 Europe stages are 145 days.
    assert start.month == 4
    assert end.month in (8, 9)
    assert crops.season_months('potato', 'ES') == [4, 5, 6, 7, 8, 9]
    season = crops.load_crops()['potato']['seasons']['ES']
    assert season['price_category'] == prices.CROP_CODES['potato'][0] == '05120000'
    default = crops.load_defaults()['crop_prices_eur_t']['ES']['potato']
    assert default['price_category'] == season['price_category']
    assert 'main crop' in default['source'].lower()
