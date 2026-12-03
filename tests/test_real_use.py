"""Regression tests for problems found in real use of the app (2026-12-03), one section
per problem. Each test failed before its fix. Offline: no network, no API.

1. Galicia potato, 100 ha: YES in every system, but the run escalated after two refused
   answers. The live re-run passed, so the refused text is unknown; offline, the check
   refused the true "pays back in under 1 year" (paybacks 0.3-0.5 years). Escalation
   reasons on screen are plain language.
"""
import pytest

from agent import loop
from core import guardrails

# ---------------------------------------------------------------- 1. Galicia: sub-year payback, plain reasons

# The calculator numbers of the live re-run (evals/results/live-ui/live_20261203T094430Z_galicia.json):
# pin 42.8, -7.9, 100 ha potato, well, Eurostat price 325.77 EUR/t.
GALICIA = {
    "best_system_by_annualised_npv": "hose_reel",
    "inputs": {"low_price_drop_pct": 20.0},
    "systems": {
        "drip": {"capex_eur": 123000, "lifetime_years": 12, "scenarios": {
            "historical": {"npv_eur": 3960898, "payback_years": 0.3, "mean_net_benefit_eur": 487115},
            "future": {"npv_eur": 4850758, "payback_years": 0.2},
            "low_price": {"npv_eur": 2978419, "payback_years": 0.3}}},
        "hose_reel": {"capex_eur": 184000, "lifetime_years": 15, "scenarios": {
            "historical": {"npv_eur": 4773218, "payback_years": 0.4, "mean_net_benefit_eur": 510409},
            "future": {"npv_eur": 5732414, "payback_years": 0.3},
            "low_price": {"npv_eur": 3635068, "payback_years": 0.5}}},
        "center_pivot": {"capex_eur": 206000, "lifetime_years": 25, "coverage": 0.78, "scenarios": {
            "historical": {"npv_eur": 5071066, "payback_years": 0.5, "mean_net_benefit_eur": 412808},
            "future": {"npv_eur": 6118619, "payback_years": 0.4},
            "low_price": {"npv_eur": 3902591, "payback_years": 0.6}}},
    },
}
FORM = {"lat": 42.8, "lon": -7.9, "ha": 100, "crops": ["potato"], "water_source": "well"}


def bad(text, calc=GALICIA):
    return guardrails.ungrounded_numbers(text, FORM, calc)


@pytest.mark.parametrize("text", [
    "The investment pays back in under 1 year.",
    "It pays back in less than 1 year in all three scenarios.",
    "The hose-reel pays back within 1 year.",
    "All three systems pay back in under 1 year (0.3 to 0.5 years).",
    "Even at 20% lower prices every system still pays back in under 1 year.",
    "The hose-reel pays back within 2 years even with prices 20% lower.",
    "The NPV is more than 4.7 million EUR in the historical climate.",
])
def test_1_true_bounds_on_galicia_numbers_are_grounded(text):
    """True upper and lower bounds ("under 1 year" for a 0.4-year payback) were refused:
    the check wanted the bound itself to equal a payback value."""
    assert bad(text) == []


@pytest.mark.parametrize("text, refused", [
    ("The investment pays back in under 1 year.", ["1"]),          # payback is 3.2 years below
    ("The hose-reel pays back within 1 year.", ["1"]),             # hose-reel 1.5, only drip is under 1
    ("The hose-reel NPV is more than 6 million EUR.", ["6 million EUR"]),  # only the pivot's (future) is
    ("The recommended system pays back in about 5 months.", ["5"]),       # a conversion: agent arithmetic
    ("The investment is 1,840 EUR per hectare.", ["1,840 EUR"]),           # a division: agent arithmetic
    ("The investment pays back in 1 year.", ["1"]),                # not a bound: must equal a payback
])
def test_1_false_bounds_and_agent_arithmetic_are_still_refused(text, refused):
    calc = GALICIA
    if "under 1 year" in text:
        calc = {"systems": {"hose_reel": {"scenarios": {"historical": {"payback_years": 3.2}}}}}
    elif "within 1 year" in text:
        calc = {"systems": {"drip": {"scenarios": {"historical": {"payback_years": 0.8}}},
                            "hose_reel": {"scenarios": {"historical": {"payback_years": 1.5}}}}}
    assert bad(text, calc) == refused


JARGON = ("consistency", "automatic check", "unverified default", "confidence is low", "default_unverified")


def test_1_escalation_reasons_are_plain_language():
    rows = [{"id": "crop_price.potato", "label": "Crop price: potato", "status": "default_unverified"},
            {"id": "electricity_price", "label": "Electricity price", "status": "default_unverified"}]
    reasons = guardrails.escalation_reasons(water_source="well", ha=100, approved_rows=rows, consistency_failures=2)
    reasons += [loop.MESSAGE_CHECK_FAILED]
    from agent import tools
    reasons += [tools.LOW_CONFIDENCE]
    text = " ".join(reasons).lower()
    assert not [j for j in JARGON if j in text], reasons
    assert "potato price" in text and "electricity price" in text and "advisor" in text
