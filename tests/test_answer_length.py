"""Eval v4: farmer_clarity was 3 on 12 of 13 answers; the judge's note was length (on average 3.9
reasons and 5.7 caveats, about 250 words). Now the farmer reads at most 3 reasons and the first 3
caveats, about 120 words, the most important caveats first; the full caveat list is shown only in
the advisor details. The prompt asks for it, the page shows only that part, the eval check
`answer_length` (clarity) measures it, the judge grades clarity on it, and code-written text keeps
to it. No network, no API."""
import json
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from agent import loop, prompts, schemas
from core import answer_cleanup, guardrails
from evals import checks, judge
from evals.scripted_client import ScriptedClient
from fakes import make_services
from test_answer_cleanup import _saved_traces
from test_loop import POZNAN
from test_rainfed_baseline import dry_trace  # noqa: F401  (fixture)
from test_ui_plain import APP, fill_form, live_app, texts

REPO = Path(__file__).resolve().parent.parent
MORE_REASON = "A fourth reason the farmer does not read on the page."
MORE_CAVEATS = ["A fourth caveat, only for the advisor.", "A fifth caveat, only for the advisor."]
FILLER = ["An extra caveat the farmer reads.", "Another caveat the farmer reads.", "A third caveat the farmer reads."]


def final(reasons=3, caveats=3, words_each=10):
    def item(name):  # words_each words
        return " ".join([name] + ["word"] * (words_each - 1))
    return {"verdict": "YES", "recommended_system": "hose_reel",
            "reasons": [item(f"Reason{i}") for i in range(reasons)],
            "caveats": [item(f"Caveat{i}") for i in range(caveats)], "sources": []}


# ---------------------------------------------------------------- the farmer's part

def test_the_farmer_reads_three_reasons_and_the_first_three_caveats():
    f = final(reasons=4, caveats=5)
    reasons, caveats = schemas.farmer_part(f)
    assert reasons == f["reasons"][:3] and caveats == f["caveats"][:3]
    more_reasons, more_caveats = schemas.advisor_only(f)
    assert more_reasons == f["reasons"][3:] and more_caveats == f["caveats"][3:]
    assert schemas.farmer_words(f) == 60
    assert (schemas.FARMER_REASONS, schemas.FARMER_CAVEATS, schemas.FARMER_WORDS) == (3, 3, 120)


@pytest.mark.parametrize("f, passed", [
    (final(3, 3, 20), True),                       # 120 words
    (final(3, 6, 20), True),                       # caveats 4 to 6 are advisor details: not counted
    (final(3, 3, 23), True),                       # 138 words: "about 120"
    (final(3, 3, 25), False),                      # 150 words
    (final(4, 2, 10), False),                      # a fourth reason
    (final(1, 0, 10), True),
])
def test_the_answer_length_check(f, passed):
    result = checks.check_answer_length({"status": "done", "final": f})
    assert result["passed"] is passed, result["detail"]
    assert result["category"] == "clarity"


def test_the_length_check_is_always_on_and_skips_runs_without_an_answer():
    assert checks.check_answer_length in checks.ALWAYS_ON
    assert checks.check_answer_length({"status": "escalated", "final": None}) is None


def test_the_scripted_agent_keeps_to_the_length(dry_trace):  # noqa: F811
    poznan = loop.auto_approve(loop.start_run(POZNAN, client=ScriptedClient(), model="scripted",
                                              services=make_services()), "auto").trace
    for t in (poznan, dry_trace):
        assert checks.check_answer_length(t)["passed"], checks.check_answer_length(t)["detail"]


# ---------------------------------------------------------------- prompt and judge

def test_the_prompt_asks_for_three_reasons_three_caveats_and_about_120_words():
    p = prompts.SYSTEM_PROMPT
    assert "at most four short sentences" not in p
    assert "reasons: at most 3" in p
    assert "most important first" in p and "first three" in p and "about 120 words" in p
    assert "advisor details" in p


def test_the_judge_grades_clarity_on_what_the_farmer_reads():
    rubric = judge.SYSTEM_PROMPT
    assert "at most four short sentences" not in rubric
    assert "at most 3 reasons" in rubric and "first 3 caveats" in rubric and "about 120 words" in rubric
    record = judge.run_record({"status": "done", "final": final(4, 5)})
    seen = record["farmer_reads"]
    assert seen["reasons"] == final(4, 5)["reasons"][:3] and seen["caveats"] == final(4, 5)["caveats"][:3]
    assert seen["words"] == 60
    assert record["advisor_details_only"] == {"reasons": final(4, 5)["reasons"][3:],
                                              "caveats": final(4, 5)["caveats"][3:]}


# ---------------------------------------------------------------- code's own text

def test_code_written_text_keeps_to_the_length():
    seen = 0
    for t in _saved_traces():
        calc = t["calculator"]
        for system in [s for s in calc["systems"] if calc["systems"][s].get("suitable_for_field", True)] + [None]:
            if system is None and calc.get("system_choice"):
                continue
            f = {"verdict": "YES", "recommended_system": system, "reasons": answer_cleanup.code_reasons(calc, system),
                 "caveats": answer_cleanup.code_caveats(t), "sources": []}
            assert len(f["reasons"]) <= 3 and len(f["caveats"]) <= 3, f
            assert checks.check_answer_length({"status": "done", "final": f})["passed"], f
            assert guardrails.ungrounded_numbers("\n".join(f["reasons"] + f["caveats"]),
                                                 *guardrails.grounding_sources(t)) == []
            seen += 1
    assert seen >= 20


# ---------------------------------------------------------------- the page

class LongAnswerClient(ScriptedClient):
    """The scripted agent, with a fourth reason and two more caveats in its final answer."""

    def create(self, **kwargs):
        resp, cost = super().create(**kwargs)
        for b in resp.content:
            if getattr(b, "type", "") == "tool_use" and b.name == "submit_final_answer":
                first = (b.input["caveats"] + FILLER)[:3]
                b.input = {**b.input, "reasons": b.input["reasons"][:3] + [MORE_REASON], "caveats": first + MORE_CAVEATS}
        return resp, cost


def test_the_page_shows_three_and_three_and_the_rest_in_the_advisor_details(monkeypatch):
    at = fill_form(live_app(monkeypatch, client=LongAnswerClient()))
    if any(b.label == "Approve and calculate" for b in at.button):
        next(b for b in at.button if b.label == "Approve and calculate").click().run()
    assert not at.exception
    advisor = next(e for e in at.expander if e.label.startswith("Details for advisors"))
    details = [str(m.value).replace("\\", "") for m in advisor.markdown]
    page = [str(m.value).replace("\\", "") for m in at.markdown]  # the whole page, advisor details included
    for text in [MORE_REASON, *MORE_CAVEATS]:
        assert any(text in x for x in details), text
        assert sum(text in x for x in page) == sum(text in x for x in details), text  # nowhere else
    assert "Everything to keep in mind" in " ".join(details)
    assert sum(x.startswith("#### Keep in mind") for x in page) == 1


def test_the_web_price_disclosure_must_be_in_the_farmers_part():
    t = json.loads((REPO / "evals/results/v4/21_several_web_prices.json").read_text())["trace"]
    [(_, _, found)] = checks._approved_web_prices(t)
    named = f"The lowest web price found, {min(found):g} EUR/t, was not tested."
    shown = {**t, "final": {**t["final"], "caveats": [named] + t["final"]["caveats"][:2]}}
    # an untested web price is an essential warning (Codex review 3): the page shows it even as caveat 4
    essential = {**t, "final": {**t["final"], "caveats": ["a", "b", "c", named]}}
    hidden = {**t, "final": {**t["final"], "caveats": ["a", "b", "c", f"Prices as low as {min(found):g} EUR/t exist."]}}
    assert checks.check_web_price_range_disclosed(shown)["passed"]
    assert checks.check_web_price_range_disclosed(essential)["passed"]
    assert checks.check_web_price_range_disclosed(hidden)["passed"] is False
