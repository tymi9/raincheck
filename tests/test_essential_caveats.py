"""Codex review 3 [P2]: the 3-caveat limit (eval v4 clarity fix) hid essential warnings, e.g. the water
permit as the last caveat of Poznań potato (eval v4 case 1) and Oviedo (eval v5 case 4). Essential
warnings (the water permit, a default or unverified crop price, a web price the calculator did not
test) are always on the page; the other caveats fill up to the limit, in the agent's order; the full
list stays in the advisor details. The page, the `answer_length` check and the judge all read
`schemas.farmer_part`. No network, no API."""
import json
from pathlib import Path

import pytest

from agent import schemas
from evals import checks, judge
from test_answer_length import final

REPO = Path(__file__).resolve().parent.parent
PERMIT = "Water comes from your canal or river source; check that your water abstraction permit covers irrigation."


def _final_caveats(*caveats):
    return {"verdict": "YES", "recommended_system": "hose_reel", "reasons": ["One reason."],
            "caveats": list(caveats), "sources": []}


@pytest.mark.parametrize("text", [
    PERMIT,
    "The well water use is about 90,242 m³ a year. Check that your well permit and pump capacity cover this.",
    "The water source is a canal or river; check your abstraction permit and water rights with the cooperative.",
    "The Eurostat potato price could not be loaded and web search was unavailable, so a default potato price "
    "of 196.8 EUR/t was used.",
    "The official Eurostat potato price was unavailable (request timed out), so the default price was used.",
    "The maize price is an unverified default.",
    "The lowest web price (36 EUR/t) is below the lower-price test, so the verdict was not tested at that price.",
    "Three web prices were found (36, 61 and 75 EUR/t). The lowest, 36 EUR/t, is below the lower-price test, "
    "so it was not tested.",
])
def test_essential_warnings(text):
    assert schemas.essential_caveat(text)


@pytest.mark.parametrize("text", [
    "Yields are defaults: the model assumes about 28.7 t/ha without water.",
    "Electricity price (0.265 EUR/kWh) is the Eurostat 2026 first-half figure; the water charge is a default.",
    "Water costs use a default charge of 0.017 EUR/m³ and an electricity price from Eurostat for 2026.",
    "Investment costs, the water charge and the soil figures are defaults, not prices for your farm.",
    "The beet price is 43 EUR/t from one web source. The lower price of 40 EUR/t was tested in the lower-price case.",
    "Lower maize prices would make it lose money. Check your expected price before investing.",
    "Sources: Eurostat crop prices and electricity prices; investment costs are defaults.",
])
def test_other_caveats_are_not_essential(text):
    assert not schemas.essential_caveat(text)


def test_an_essential_caveat_after_the_third_is_shown_instead_of_the_third():
    f = _final_caveats("First.", "Second.", "Third.", "Fourth.", PERMIT)
    reasons, caveats = schemas.farmer_part(f)
    assert caveats == ["First.", "Second.", PERMIT]  # the agent's order
    assert schemas.advisor_only(f) == ([], ["Third.", "Fourth."])


def test_every_essential_caveat_is_shown_even_past_the_limit():
    price = "A default crop price of 196.8 EUR/t was used."
    web = "The lowest web price, 36 EUR/t, was not tested."
    f = _final_caveats("First.", PERMIT, "Third.", price, web)
    assert schemas.farmer_part(f)[1] == [PERMIT, price, web]
    assert schemas.advisor_only(f)[1] == ["First.", "Third."]


def test_without_essential_caveats_the_first_three_are_shown():
    f = final(reasons=4, caveats=5)
    assert schemas.farmer_part(f)[1] == f["caveats"][:3]
    assert schemas.advisor_only(f)[1] == f["caveats"][3:]


@pytest.mark.parametrize("path, permit_index", [
    ("evals/results/v4/01_poznan_potato.json", 5),
    ("evals/results/v5/04_oviedo_wet_summer.json", 4),
])
def test_the_saved_permit_warnings_reach_the_farmer(path, permit_index):
    f = json.loads((REPO / path).read_text())["trace"]["final"]
    permit = f["caveats"][permit_index]
    assert "permit" in permit
    shown = schemas.farmer_part(f)[1]
    assert permit in shown and len(shown) == schemas.FARMER_CAVEATS
    assert permit not in schemas.advisor_only(f)[1]


def test_the_judge_and_the_length_check_see_what_the_page_shows():
    f = _final_caveats("First caveat here.", "Second.", "Third.", "Fourth.", PERMIT)
    record = judge.run_record({"status": "done", "final": f})
    assert record["farmer_reads"]["caveats"] == ["First caveat here.", "Second.", PERMIT]
    assert record["advisor_details_only"]["caveats"] == ["Third.", "Fourth."]
    words = sum(len(x.split()) for x in ["One reason.", "First caveat here.", "Second.", PERMIT])
    assert schemas.farmer_words(f) == words
    assert checks.check_answer_length({"status": "done", "final": f})["detail"] == f"1 reasons, {words} words"
