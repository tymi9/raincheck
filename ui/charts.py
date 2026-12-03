"""Charts for the result screen (plan Block 4). Pure: series + calculator JSON in,
plotly figure out; every plotted number comes from the calculator.

Colours follow the dataviz reference palette: categorical slots 1-3 (blue, orange,
aqua; validated all-pairs for colour-vision deficiency) are fixed per crop, so a
crop keeps its colour in every chart. The capital-charge line is a neutral dashed
rule, not a series colour.
"""
from __future__ import annotations

import plotly.graph_objects as go

from ui.view import CROP_NAMES, SYSTEM_NAMES

CROP_COLORS = {"maize": "#257de0", "potato": "#f47230", "sugar_beet": "#00b894"}
TEXT_SECONDARY = "#666666"
GRID = "#e6e6e6"
SEASON_PROFIT = "Profit from watering (EUR)"


def net_benefit_chart(series: dict, calc: dict, system: str, scenario: str = "historical") -> go.Figure:
    """One bar per simulated season: the net benefit of irrigating that season (extra
    crop value minus water, energy, labour and upkeep), coloured by crop, with a dashed
    line at the system's yearly capital charge. A bar above the line pays for the system
    that year."""
    yearly = series[scenario][system]
    charge = calc["systems"][system]["annual_capital_charge_eur"]
    crops = [c for c in CROP_COLORS if any(y["crop"] == c for y in yearly)]
    fig = go.Figure()
    for crop in crops:
        pts = [y for y in yearly if y["crop"] == crop]
        fig.add_bar(
            x=[p["year"] for p in pts], y=[p["net_benefit_eur"] for p in pts], name=CROP_NAMES[crop],
            width=0.8,  # one season wide: in a rotation each crop's own bars are years apart
            marker={"color": CROP_COLORS[crop], "cornerradius": 4, "line": {"width": 0}},
            hovertemplate=f"{CROP_NAMES[crop]}, %{{x}}<br>Profit from watering EUR %{{y:,.0f}}<extra></extra>",
        )
    years = [y["year"] for y in yearly]
    fig.add_scatter(  # a legend entry instead of a text label that would sit on the bars
        x=[min(years) - 0.5, max(years) + 0.5], y=[charge, charge], mode="lines",
        name=f"Investment per year, {SYSTEM_NAMES.get(system, system).lower()} (EUR {charge:,.0f})",
        line={"dash": "dash", "color": TEXT_SECONDARY, "width": 2}, hoverinfo="skip")
    fig.add_hline(y=0, line={"color": TEXT_SECONDARY, "width": 1})
    fig.update_layout(
        barmode="overlay", bargap=0.2, height=380, margin={"l": 10, "r": 10, "t": 30, "b": 10},
        showlegend=True, legend={"orientation": "h", "y": 1.12, "x": 0, "title": None},
        plot_bgcolor="rgba(0,0,0,0)", paper_bgcolor="rgba(0,0,0,0)",
        yaxis={"title": "Profit from watering per season (EUR)", "tickformat": ",.0f", "gridcolor": GRID,
               "zeroline": False},
        xaxis={"title": None, "showgrid": False, "dtick": 2},
        hoverlabel={"bgcolor": "white"},
    )
    return fig


def chart_caption(calc: dict, system: str, scenario: str) -> str:
    sc = calc["systems"][system]["scenarios"][scenario]
    first, last = sc["first_year"], sc["last_year"]
    if scenario == "future":
        return (f"Future climate: each bar is one past season with the climate change projected for {first}–{last} "
                "applied to its weather. The years are labels, not a forecast of those years.")
    if scenario == "low_price":
        drop = calc.get("inputs", {}).get("low_price_drop_pct")
        return f"The same past seasons ({first}–{last}), with crop prices {drop:g}% lower."
    return (f"Each bar is one season ({first}–{last} weather): the extra harvest's value minus water, energy, "
            "labour and upkeep. Bars above the dashed line also pay that year's share of the investment; bars "
            "below zero mean watering cost more than it earned.")


def season_rows(series: dict, system: str, scenario: str) -> list[dict]:
    """The chart as a table (shown under it): orange and aqua bars sit below 3:1
    contrast on white, so the numbers must also be readable without the colours."""
    return [{"Season": y["year"], "Crop": CROP_NAMES[y["crop"]], SEASON_PROFIT: y["net_benefit_eur"]}
            for y in series[scenario][system]]
