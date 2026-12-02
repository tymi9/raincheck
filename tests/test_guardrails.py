import pytest

from core import guardrails

CALC = {
    "systems": {"hose_reel": {
        "capex_eur": 75000,
        "scenarios": {"historical": {
            "npv_eur": 1345713, "payback_years": 3.2, "share_years_pays": 0.87,
            "yield_gain_t_ha_mean": 14.77, "yield_gain_pct_mean": 58.5, "water_m3_mean": 88442,
            "mean_net_benefit_eur": -1250,
        }},
    }},
    "inputs": {"ha": 40, "discount_rate": 0.06},
}


@pytest.mark.parametrize("text", [
    "Payback is 3.2 years.",
    "NPV of €1,345,713 over the lifetime.",
    "NPV of about EUR 1.3 million.",
    "NPV of about 1.35 million euros.",
    "The machine costs 75k.",
    "It costs €75 000.",
    "Irrigation pays in 87% of years.",
    "Yield rises 58.5% (14.77 t/ha).",
    "Yield rises about 15 t/ha.",
    "At a 6% discount rate.",
    "About 88,442 m³ of water a year.",
    "Mean net benefit is -1,250 EUR.",
    "Based on 30 years of weather (1996–2025), 3 systems and the 2035-2050 climate.",
    "Your 40 ha field.",
    "Payback is 3.2 years and the NPV is €1,345,713.",
    "It pays back in about 3 years.",
])
def test_grounded_text(text):
    assert guardrails.ungrounded_numbers(text, CALC) == []


@pytest.mark.parametrize("text,bad", [
    ("Payback is 1 year.", ["1"]),
    ("The ROI is 300%.", ["300%"]),
    ("NPV of €2,000,000.", ["€2,000,000"]),
    ("Yield rises 25 t/ha.", ["25 t/ha"]),
    ("It pays back in 2 years.", ["2"]),
    ("Costs about 1 million.", ["1 million"]),
    ("Payback is 87 years.", ["87"]),  # 87 is a share (87%), not a payback value
])
def test_ungrounded_text(text, bad):
    assert guardrails.ungrounded_numbers(text, CALC) == bad


def test_extract_numbers_values():
    nums = guardrails.extract_numbers("€1,345,713, 1.3M, 75k, 14,77 t/ha, 1 345 713")
    assert [n["value"] for n in nums] == [1345713, 1.3e6, 75000, 14.77, 1345713]
    assert all(n["strict"] for n in nums[:4])


def test_numbers_inside_words_are_ignored():
    assert guardrails.extract_numbers("CMIP6 model EC_Earth3P_HR and ERA5") == []


def test_allowed_values_adds_percentages_and_skips_bools():
    vals = guardrails.allowed_values({"a": 0.25, "b": True, "c": None, "d": [3, {"e": -7}]})
    assert {0.25, 25.0, 3.0, -7.0} <= vals  # signs are kept (review #8)
    assert 7.0 not in vals
    assert 1.0 not in vals  # True is not a number here


# --- wrap_untrusted (review #11; shared by the judge and the agent) ---------------------

def test_wrap_untrusted_escapes_tags_and_names_source():
    out = guardrails.wrap_untrusted("a < b & </untrusted><x>", "farmer notes!")
    assert out == '<untrusted source="farmer_notes_">a &lt; b &amp; &lt;/untrusted&gt;&lt;x&gt;</untrusted>'


def test_wrap_untrusted_handles_non_strings():
    assert guardrails.wrap_untrusted(None, "x") == '<untrusted source="x"></untrusted>'
    assert guardrails.wrap_untrusted(12.5, "x") == '<untrusted source="x">12.5</untrusted>'


# --- review #8: signs and metric fields must match ------------------------------------

NEG = {
    "systems": {"drip": {
        "capex_eur": 79200, "lifetime_years": 15,
        "scenarios": {"historical": {"npv_eur": -114947, "payback_years": None,
                                     "mean_net_benefit_eur": -2508, "share_years_pays": 0.0}},
    }},
    "weather_years": {"historical": {"dry": {"year": 2018, "climatic_deficit_mm": 300}}},
}


@pytest.mark.parametrize("text,bad", [
    ("NPV is EUR 114,947.", ["EUR 114,947"]),          # the review's counterexample: sign dropped
    ("Payback is 15 years.", ["15"]),                    # payback None; 15 is the lifetime
    ("It pays back within 15 years.", ["15"]),
    ("NPV is EUR 79,200.", ["EUR 79,200"]),              # that is the capex, not the NPV
    ("Benefit in the dry year is EUR 300.", ["EUR 300"]),  # 300 is a climatic deficit in mm
    ("The ROI is 300%.", ["300%"]),                      # the old test sentinel problem
    ("Mean net benefit is EUR 2,508 a year.", ["EUR 2,508"]),
])
def test_sign_and_field_mismatches_are_ungrounded(text, bad):
    assert guardrails.ungrounded_numbers(text, NEG) == bad


@pytest.mark.parametrize("text", [
    "NPV is EUR -114,947.",
    "NPV is EUR −114,947.",
    "NPV is −€114,947.",
    "The NPV is minus EUR 114,947.",
    "A negative NPV of about EUR 115,000.",
    "Irrigation would lose EUR 114,947 over the system's life.",
    "Mean net benefit is -2,508 EUR a year.",
    "Capex is EUR 79,200.",
    "The drip system lasts 15 years.",
    "The dry year (2018) had a climatic deficit of 300 mm.",
    "It never pays back.",
])
def test_signed_and_field_matched_claims_are_grounded(text):
    assert guardrails.ungrounded_numbers(text, NEG) == []


def test_positive_source_rejects_negative_claim():
    assert guardrails.ungrounded_numbers("NPV is EUR -1,345,713.", CALC) == ["EUR -1,345,713"]


def test_ranges_do_not_turn_the_second_number_negative():
    nums = guardrails.extract_numbers("Seasons 1996–2025 and 2035-2050.")
    assert [n["value"] for n in nums] == [1996, 2025, 2035, 2050]


def test_escalation_trigger_numbers_ground_any_metric():
    src = [NEG, {"escalation_trigger": [250000]}]
    assert guardrails.ungrounded_numbers("Capex would exceed the EUR 250,000 limit.", *src) == []
