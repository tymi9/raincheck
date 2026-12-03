"""Result chart: built from calculator JSON only (no Streamlit, no API)."""
import json
from pathlib import Path

from ui import charts

V2 = Path(__file__).resolve().parent.parent / "evals" / "results" / "v2"
CALC2 = json.loads((V2 / "02_poznan_rotation.json").read_text())["trace"]["calculator"]
CALC1 = json.loads((V2 / "01_poznan_potato.json").read_text())["trace"]["calculator"]
ROTATION = ["maize", "potato", "sugar_beet"]


def fake_series(crops, years=range(1996, 2026)):
    rows = [{"year": y, "crop": crops[i % len(crops)], "net_benefit_eur": 1000.0 * (i - 5)} for i, y in enumerate(years)]
    return {s: {k: rows for k in ("drip", "hose_reel", "center_pivot")} for s in ("historical", "future", "low_price")}


def bars(fig):
    return [t for t in fig.data if t.type == "bar"]


def test_one_bar_per_season_coloured_by_crop_with_the_capital_charge_line():
    fig = charts.net_benefit_chart(fake_series(ROTATION), CALC2, "hose_reel")
    assert sum(len(t.x) for t in bars(fig)) == 30
    assert [t.name for t in bars(fig)] == ["Maize", "Potato", "Sugar beet"]
    assert [t.marker.color for t in bars(fig)] == [charts.CROP_COLORS[c] for c in ROTATION]
    assert {t.width for t in bars(fig)} == {0.8}  # rotation bars must not widen to the gap between seasons
    lines = [t for t in fig.data if t.type == "scatter"]
    charge = CALC2["systems"]["hose_reel"]["annual_capital_charge_eur"]
    assert len(lines) == 1 and set(lines[0].y) == {charge} and lines[0].line.dash == "dash"
    assert f"{charge:,.0f}" in lines[0].name and fig.layout.showlegend is True


def test_single_crop_keeps_its_colour():
    fig = charts.net_benefit_chart(fake_series(["potato"]), CALC1, "hose_reel", "future")
    assert len(bars(fig)) == 1 and bars(fig)[0].marker.color == charts.CROP_COLORS["potato"]


def test_captions_explain_each_scenario():
    assert "not a forecast" in charts.chart_caption(CALC1, "hose_reel", "future")
    assert "20% lower" in charts.chart_caption(CALC1, "hose_reel", "low_price")
    assert "1996–2025" in charts.chart_caption(CALC1, "hose_reel", "historical")


def test_the_chart_also_comes_as_a_table():
    rows = charts.season_rows(fake_series(ROTATION), "drip", "historical")
    assert len(rows) == 30 and rows[1] == {"Season": 1997, "Crop": "Potato", "Profit from watering (EUR)": -4000.0}
