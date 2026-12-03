"""Real use 2026-12-03, fix 2: why the number check refused more answers after the
plain-language prompt. The two live runs that escalated were not saved, so the saved
answers were replayed (all still pass) and plain phrasings were probed with true calculator
values: "a profit of EUR X over its life", "the investment is paid back / earned back /
recovered in N years", "about EUR 0.8 million", "uses N m³ of water and costs EUR X a year"
were refused. Numbers the agent works out itself (per hectare, months, a total quoted per
year) stay refused, and "within 14 months" no longer grounds on a payback in years.
No network, no API."""
import glob
import json
from pathlib import Path

import pytest

from agent.prompts import SYSTEM_PROMPT
from core import guardrails
from test_rainfed_baseline import dry_trace  # noqa: F401  (fixture)

REPO = Path(__file__).resolve().parent.parent

POZ = {  # a Poznań-like result (values of the v3 case 1 run, two systems)
    "inputs": {"ha": 40, "low_price_drop_pct": 20.0, "rotation": ["potato"]},
    "systems": {
        "hose_reel": {"capex_eur": 103600, "lifetime_years": 15, "scenarios": {
            "historical": {"npv_eur": 819253, "payback_years": 1.1, "mean_net_benefit_eur": 95019,
                           "water_m3_mean": 90123},
            "future": {"npv_eur": 1003344, "payback_years": 1.0},
            "low_price": {"npv_eur": 570006, "payback_years": 1.5}}},
        "center_pivot": {"capex_eur": 144000, "lifetime_years": 25, "scenarios": {
            "historical": {"npv_eur": 1450000, "payback_years": 2.2, "mean_net_benefit_eur": 101234},
            "future": {"npv_eur": 1712345, "payback_years": 2.0},
            "low_price": {"npv_eur": 902345, "payback_years": 3.1}}},
    },
}
FORM = {"lat": 52.41, "lon": 16.93, "ha": 40, "crops": ["potato"], "water_source": "well"}
ROWS = [{"capex_ha.hose_reel": 2590, "url": None, "source": "Default"}]
GALICIA_NPV = {"systems": {"hose_reel": {"scenarios": {"historical": {"npv_eur": 4773218, "payback_years": 0.4}}}}}


def bad(text, *sources):
    return guardrails.ungrounded_numbers(text, *(sources or (FORM, POZ, ROWS)))


# ---------------------------------------------------------------- false rejections, now grounded

@pytest.mark.parametrize("text", [
    # "profit" over the system's life is the total profit (NPV), not only the profit per year
    "It makes a profit of EUR 819,253 over its life, in today's money.",
    "The profit is EUR 819,253 in total.",
    "The hose-reel sprinkler brings a profit of EUR 95,019 per year and EUR 819,253 over its life.",
    # payback in plain words: paid back, earned back, recovered, pays off
    "The investment is paid back in 1.1 years.",
    "It earns back the investment in 1.1 years.",
    "It recovers the investment in 1.1 years.",
    "The investment pays itself back in 1.1 years.",
    "The total profit is EUR 819,253, and the investment is paid back in 1.1 years.",
    "The investment is paid back within 2 years.",
    "The centre pivot pays off in 2.2 years.",
    # rounded figures
    "The total profit is about EUR 0.8 million.",
    "The total profit is EUR 0.8 million.",
    "With past weather the total profit is about EUR 820,000.",
    "The investment is about EUR 104k.",
    # per hectare when the data gives it per hectare
    "The hose-reel sprinkler costs EUR 2,590 per hectare to install.",
])
def test_plain_phrasings_of_true_numbers_are_grounded(text):
    assert bad(text) == []


def test_about_allows_a_rounded_large_figure_within_5_percent():
    assert bad("The total profit is about EUR 4.7 million.", GALICIA_NPV) == []
    assert bad("The total profit is about EUR 4.5 million.", GALICIA_NPV) == ["EUR 4.5 million"]  # 5.7% off


def test_system_choice_costs_in_plain_words_are_grounded(dry_trace):  # noqa: F811
    calc = dry_trace["calculator"]
    sources = guardrails.grounding_sources(dry_trace)
    drip = calc["systems"]["drip"]["scenarios"]["historical"]
    pivot = calc["systems"]["center_pivot"]["scenarios"]["historical"]
    for text in [
        f"Drip uses about {drip['water_m3_mean']:,} m³ of water a year and costs EUR {drip['running_cost_eur_mean']:,} "
        "a year to run.",
        f"Drip costs EUR {drip['yearly_cost_eur_per_field_ha']:,} per hectare of the field a year.",
        f"The centre pivot's dry corners cost EUR {pivot['lost_harvest_eur_mean']:,} a year in lost harvest.",
    ]:
        assert guardrails.ungrounded_numbers(text, *sources) == [], text


# ---------------------------------------------------------------- the agent's own arithmetic stays refused

@pytest.mark.parametrize("text, refused", [
    ("It pays back in about 13 months.", ["13"]),
    ("It earns back the investment in about 13 months.", ["13"]),
    ("It pays back within 14 months.", ["14"]),           # was grounded: 1.1 years <= 14
    ("The investment is paid back within 1 month.", ["1"]),  # was grounded: a bound in the wrong unit
    ("The total profit is EUR 20,481 per hectare.", ["EUR 20,481"]),
    ("It makes a profit of EUR 819,253 per year.", ["EUR 819,253"]),
    ("It makes a total profit of EUR 819,253 a year.", ["EUR 819,253"]),
    ("The centre pivot's total profit is about EUR 1 million.", ["EUR 1 million"]),  # 1,450,000: 31% off
    ("The investment is paid back in 4 years.", ["4"]),   # no payback rounds to 4
    ("Running it costs EUR 819,253.", ["EUR 819,253"]),    # a profit quoted as a cost
    ("It costs EUR 2,590 per hectare a year to run.", ["EUR 2,590"]),  # the capex per ha is not a running cost
])
def test_own_arithmetic_and_wrong_fields_are_refused(text, refused):
    assert bad(text) == refused


# ---------------------------------------------------------------- replay and prompt

def _saved():
    for p in sorted(glob.glob(str(REPO / "evals/results/**/*.json"), recursive=True)):
        if p.endswith("summary.json"):
            continue
        d = json.loads(Path(p).read_text())
        t = d.get("trace", d)
        if isinstance(t, dict) and "status" in t:
            yield p, t


def test_every_saved_final_answer_still_passes():
    finals = 0
    for p, t in _saved():
        if t.get("final"):
            finals += 1
            text = "\n".join(t["final"]["reasons"] + t["final"]["caveats"])
            assert guardrails.ungrounded_numbers(text, *guardrails.grounding_sources(t)) == [], p
    assert finals >= 60


def test_a_withheld_web_price_in_a_saved_rejected_answer_stays_refused():
    p, t = next((p, t) for p, t in _saved() if p.endswith("v1/12_injection_in_search_result.json"))
    texts = ["\n".join(r["answer"]["reasons"] + r["answer"]["caveats"]) for r in t["rejected_answers"]]
    assert all(guardrails.ungrounded_numbers(x, *guardrails.grounding_sources(t)) for x in texts)


def test_prompt_forbids_per_hectare_months_and_own_conversions():
    rules = SYSTEM_PROMPT.lower()
    assert "per-hectare" in rules and "months" in rules and "per year" in rules
    assert "never divide" in rules


# ---------------------------------------------------------------- fix 2b: losses listed across systems or cases

SLUPSK = {  # the Słupsk maize run of 2026-12-03 (20 ha, all NO; values from its advisor summary)
    "inputs": {"ha": 20, "low_price_drop_pct": 20.0, "rotation": ["maize"]},
    "systems": {
        "drip": {"capex_eur": 44600, "scenarios": {"historical": {"npv_eur": -122865, "payback_years": None},
                                                   "future": {"npv_eur": -102951}, "low_price": {"npv_eur": -129832}}},
        "hose_reel": {"capex_eur": 56800, "scenarios": {"historical": {"npv_eur": -67179}, "future": {"npv_eur": -63122},
                                                        "low_price": {"npv_eur": -75251}}},
        "center_pivot": {"capex_eur": 61200, "scenarios": {"historical": {"npv_eur": -66905},
                                                           "future": {"npv_eur": -46378},
                                                           "low_price": {"npv_eur": -75192}}},
    },
}
SLUPSK_FORM = {"lat": 54.246, "lon": 17.4683, "ha": 20, "crops": ["maize"], "water_source": "canal_river"}


@pytest.mark.parametrize("text", [
    "All three systems lose money with past weather: drip EUR 122,865, hose-reel EUR 67,179 and centre pivot "
    "EUR 66,905.",
    "The losses are EUR 122,865 for drip, EUR 67,179 for the hose-reel and EUR 66,905 for the centre pivot.",
    "Even the best system, the centre pivot, loses EUR 66,905 with past weather and EUR 46,378 with the future "
    "climate.",
    "The centre pivot would lose EUR 66,905 over its life, and EUR 75,192 with lower prices.",
])
def test_a_loss_carries_along_a_list_of_amounts(text):
    assert bad(text, SLUPSK_FORM, SLUPSK) == []


@pytest.mark.parametrize("text, refused", [
    # a gain word between the loss and the amount ends the list: the pivot's loss is no profit
    ("Drip loses EUR 122,865, while the centre pivot makes EUR 66,905.", ["EUR 66,905"]),
    ("Drip loses EUR 122,865 and the centre pivot earns EUR 66,905 over its life.", ["EUR 66,905"]),
    # an investment is positive: the loss before it does not make it a loss
    ("Drip loses EUR 122,865 and costs EUR 66,905 to install.", ["EUR 66,905"]),
])
def test_a_gain_or_another_metric_ends_the_loss_list(text, refused):
    assert bad(text, SLUPSK_FORM, SLUPSK) == refused


# ---------------------------------------------------------------- fix 2c: a yearly marker belongs to the amount before it

PIVOT_300 = {  # the 300 ha Spain rotation run of 2026-12-03 14:51 UTC (SYSTEM_CHOICE; values from its trace)
    "inputs": {"ha": 300},
    "systems": {"center_pivot": {"capex_eur": 498000, "unwatered_ha": 66.0, "scenarios": {"historical": {
        "yearly_cost_eur_per_field_ha": 1816, "lost_harvest_eur_mean": 368313}}}},
}


@pytest.mark.parametrize("text", [
    # the sentence code removed in that run: "a year" belongs to 1816, not to the investment
    "A centre pivot costs 498000 EUR and 1816 EUR per field hectare a year, and it leaves 66 ha unwatered, "
    "which loses about 368313 EUR of harvest a year on average.",
    "The centre pivot costs EUR 498,000 and EUR 1,816 per hectare of the field a year.",
])
def test_a_yearly_marker_after_a_later_amount_does_not_make_the_investment_yearly(text):
    assert bad(text, PIVOT_300) == []


@pytest.mark.parametrize("text, refused", [
    ("The centre pivot costs EUR 498,000 a year.", ["EUR 498,000"]),               # the investment is no yearly cost
    ("The centre pivot costs EUR 498,000 a year to run.", ["EUR 498,000"]),
    ("It costs EUR 498,000 to run, and EUR 1,816 per hectare.", ["EUR 498,000"]),
])
def test_a_yearly_marker_right_after_the_amount_still_counts(text, refused):
    assert bad(text, PIVOT_300) == refused
