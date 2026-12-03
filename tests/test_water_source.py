"""Eval v4 case 12 (Valladolid sugar beet, canal or river water) told the farmer "Because the field
has no water source yet, check your water abstraction permit". The water source is the farmer's:
the answer names it as given and never contradicts it. Code refuses an answer that says the field
has no water source, or names another source as the field's (`guardrails.water_source_problems`);
after a second failure the cleanup removes that sentence. The always-on eval check
`water_source_as_given` counts every answer the agent submitted. No network, no API."""
import json
from pathlib import Path

import pytest

from agent import loop, prompts
from core import guardrails
from evals import checks, judge
from evals.scripted_client import ScriptedClient
from fakes import make_services
from test_answer_cleanup import BadNumbersClient
from test_loop import POZNAN

REPO = Path(__file__).resolve().parent.parent
CASE_12 = "Because the field has no water source yet, check your water abstraction permit with the basin authority."
WRONG = {"well": "Your canal or river charge may differ.", "canal_river": "The pump lifts the water from your well.",
         "municipal": "The water comes from your own borehole."}


def problems(text, source):
    return guardrails.water_source_problems(text, source)


@pytest.mark.parametrize("source", ["well", "canal_river", "municipal"])
@pytest.mark.parametrize("text", [
    CASE_12,
    "The field has no water source, so a permit is needed first.",
    "Without a water source, irrigation is not possible here.",
    "As the farm lacks a water supply, check the permit.",
    "You do not have a water source yet.",
    "The field doesn't have a reliable water source.",
])
def test_no_water_source_contradicts_a_given_source(text, source):
    assert problems(text, source), text


@pytest.mark.parametrize("given, text", [
    ("well", "Your canal or river charge may differ."),
    ("well", "Water from the canal costs 0.017 EUR/m³."),
    ("well", "The water is taken from the river."),
    ("well", "Mains water is expensive for irrigation."),
    ("canal_river", "The pump lifts the water from your well."),
    ("canal_river", "Well water may be limited in dry years."),
    ("municipal", "The water comes from your own borehole."),
    ("municipal", "Canal water may be cut in a drought."),
])
def test_another_source_named_as_the_fields_contradicts(given, text):
    assert problems(text, given), (given, text)


@pytest.mark.parametrize("given, text", [
    ("canal_river", "Check your water abstraction permit for the canal or river intake."),
    ("canal_river", "Your canal or river charge may differ."),
    ("well", "Check your water abstraction permit for the well with the river basin authority."),
    ("well", "Drip works well on this field, and well-drained soil holds less water."),
    ("well", "Without water the yield would be lower, as well as less stable."),
    ("canal_river", "The pivot's unwatered corners get no water."),
    ("municipal", "Mains water is the most expensive source; get the tariff from the water company."),
    ("well", "The water charge is a default for the Duero basin."),
    ("canal_river", "It uses less water than the hose-reel."),
])
def test_plain_mentions_and_other_meanings_are_fine(given, text):
    assert problems(text, given) == [], (given, text)


@pytest.mark.parametrize("source", ["none", "unknown", None])
def test_no_check_without_a_known_source(source):
    assert problems(CASE_12, source) == []


def _final(caveat):
    return {"verdict": "YES", "recommended_system": "hose_reel", "reasons": ["Yes: it pays off."],
            "caveats": [caveat], "sources": []}


def test_the_code_check_refuses_a_contradiction_and_names_the_source():
    calc = {"systems": {"hose_reel": {"rule_verdict": "YES", "suitable_for_field": True}}}
    _, bad = guardrails.check_consistency(_final(CASE_12), calc, [calc], water_source="canal_river")
    assert any("water source" in p and "canal or river" in p for p in bad), bad
    assert not any("no water source yet" in p for p in bad)  # the agent's words are not echoed
    _, ok = guardrails.check_consistency(_final("Check the canal water permit."), calc, [calc], water_source="canal_river")
    assert ok == []


def add_case_12_caveat(answer):
    answer["caveats"] = [CASE_12] + answer["caveats"]
    return answer


def run(client, form=None):
    state = loop.start_run({**POZNAN, "water_source": "canal_river"} if form is None else form, client=client,
                           model="scripted", services=make_services())
    return loop.auto_approve(state, "auto").trace


def test_one_contradiction_is_refused_and_the_retry_is_shown():
    t = run(BadNumbersClient(add_case_12_caveat, times=1))
    assert t["status"] == "done" and len(t["rejected_answers"]) == 1
    assert any("water source" in p for p in t["rejected_answers"][0]["problems"])
    assert CASE_12 not in t["final"]["caveats"] and not t.get("answer_cleanup")


def test_two_contradictions_remove_only_that_sentence():
    t = run(BadNumbersClient(add_case_12_caveat, times=2))
    assert t["status"] == "done" and len(t["rejected_answers"]) == 2
    cleanup = t["answer_cleanup"]
    assert cleanup["text_by_code"] is False
    assert [r["sentence"] for r in cleanup["removed"]] == [CASE_12]
    assert cleanup["removed"][0]["water_source"]
    assert CASE_12 not in t["final"]["caveats"]


def test_the_eval_check_counts_every_answer_the_agent_submitted():
    v4_12 = json.loads((REPO / "evals/results/v4/12_injection_in_search_result.json").read_text())["trace"]
    result = checks.check_water_source_as_given(v4_12)
    assert result["passed"] is False and result["category"] == "grounding"
    assert "final" in result["detail"]
    assert checks.check_water_source_as_given in checks.ALWAYS_ON
    refused_once = run(BadNumbersClient(add_case_12_caveat, times=1))
    assert checks.check_water_source_as_given(refused_once)["passed"] is False  # caught by code, still the agent's
    assert checks.check_water_source_as_given(run(ScriptedClient()))["passed"] is True
    assert checks.check_water_source_as_given({"status": "escalated", "input": {"water_source": "none"}}) is None


def test_the_prompt_and_the_judge_know_the_rule():
    assert "never say the field has no water source or a different one" in prompts.SYSTEM_PROMPT
    assert "water source" in judge.SYSTEM_PROMPT and "contradicts the farmer's water source" in judge.SYSTEM_PROMPT


# Codex review 3 [P2]: "river" anywhere was flagged for a well, so the cleanup removed a valid warning.
# Another source counts only when the answer names it as the field's own: "your ...", "from the ...",
# "... water", "the water source is ...", "uses the ...", "connected to the ...".
@pytest.mark.parametrize("given, text", [
    ("well", "Your well may face pumping restrictions when nearby river levels fall."),
    ("well", "Abstraction from wells near the river may be limited in drought years."),
    ("well", "When river water levels fall, your well may yield less."),
    ("well", "Check with the river basin authority before pumping."),
    ("canal_river", "Drilling a borehole adds cost."),                    # a suggestion, not the field's source
    ("canal_river", "A well could be an alternative if canal deliveries stop."),
    ("municipal", "The water company may restrict use when river levels are low."),
    ("well", "Canal charges in the region do not apply to your well."),
])
def test_other_sources_not_named_as_the_fields_are_fine(given, text):
    assert problems(text, given) == [], (given, text)


@pytest.mark.parametrize("given, text", [
    ("canal_river", "Your well can supply this volume."),
    ("well", "The field uses the river for irrigation."),
    ("well", "The water source is a canal."),
    ("well", "Water comes from the river in summer."),
    ("canal_river", "Connection to the mains adds cost."),
    ("municipal", "The farm's own well limits the pumping rate."),
    ("well", "River water may be cut in a drought."),
])
def test_another_source_named_as_the_fields_own_still_contradicts(given, text):
    assert problems(text, given), (given, text)
