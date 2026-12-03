"""Real use 2026-12-03, fix 1: a final answer that fails the code check twice no longer
escalates. Code shows its own verdict (rule_verdict or SYSTEM_CHOICE) and the calculator
numbers as usual; from the agent's text it removes only the sentences with a number it
cannot match. When the verdict sentence goes, or more than half the text, or the agent's
verdict or system was not the code's, code writes a short plain explanation from the
calculator result instead. The trace logs what was removed (`answer_cleanup`). Escalation
stays for the real triggers only. No network, no API."""
import copy
import glob
import json
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from agent import loop, tools
from core import answer_cleanup, guardrails
from core import model as calc_model
from evals import checks, judge
from evals.scripted_client import ScriptedClient
from fakes import make_services
from test_loop import POZNAN, _answer, _to_final, tool_results, turn
from test_rainfed_baseline import dry_trace  # noqa: F401  (fixture)
from test_ui_plain import fill_form, live_app

REPO = Path(__file__).resolve().parent.parent
BAD = "It also saves EUR 3,717 a year on fertiliser."  # a number no tool gave


class BadNumbersClient(ScriptedClient):
    """The scripted agent, but its first `times` final answers are edited by `edit(answer)`."""

    def __init__(self, edit, times=2):
        super().__init__()
        self.edit, self.times = edit, times

    def create(self, **kwargs):
        resp, cost = super().create(**kwargs)
        for b in resp.content:
            if getattr(b, "type", "") == "tool_use" and b.name == "submit_final_answer" and self.times > 0:
                self.times -= 1
                b.input = self.edit(copy.deepcopy(b.input))
        return resp, cost


def add_bad_sentence(answer):
    answer["reasons"] = answer["reasons"][:4] + [BAD]
    return answer


def run_poznan(client):
    state = loop.start_run(POZNAN, client=client, model="scripted", services=make_services())
    assert state.status == "awaiting_approval"
    return loop.auto_approve(state, "auto")


# ---------------------------------------------------------------- two failures: no escalation

def test_two_failures_keep_the_verdict_and_drop_only_the_bad_sentence():
    state = run_poznan(BadNumbersClient(add_bad_sentence))
    t = state.trace
    assert state.status == "done" and t["escalation"] is None
    assert len(t["rejected_answers"]) == 2
    calc, final = t["calculator"], t["final"]
    system = final["recommended_system"]
    assert final["verdict"] == calc["systems"][system]["rule_verdict"]
    assert BAD not in final["reasons"] and final["reasons"] == t["rejected_answers"][1]["answer"]["reasons"][:-1]
    cleanup = t["answer_cleanup"]
    assert cleanup["text_by_code"] is False
    assert [r["sentence"] for r in cleanup["removed"]] == [BAD]
    assert cleanup["removed"][0]["field"] == "reasons" and cleanup["removed"][0]["numbers"] == ["EUR 3,717"]
    assert cleanup["agent_answer"]["reasons"][-1] == BAD
    assert guardrails.check_consistency(final, calc, guardrails.grounding_sources(t))[1] == []


def test_one_failure_still_gets_a_retry_and_the_retry_is_used_as_written():
    state = run_poznan(BadNumbersClient(add_bad_sentence, times=1))
    t = state.trace
    assert state.status == "done" and len(t["rejected_answers"]) == 1
    assert "answer_cleanup" not in t and BAD not in t["final"]["reasons"]


def test_the_retry_message_no_longer_threatens_an_expert():
    state, client = _to_final([turn(("submit_final_answer", _answer("YES", reasons=["Payback is 37 years."])),
                                    prefix="f"),
                               turn(("submit_final_answer", _answer("YES", reasons=["Payback is 37 years."])),
                                    prefix="g")])
    first = tool_results(client.calls[4])[0]["content"]
    assert first.count("37") == 0 and "expert" not in first
    assert "second failure" in first and "sentence" in first


def test_wrong_verdict_twice_shows_the_code_verdict_with_code_text():
    state, _ = _to_final([turn(("submit_final_answer", _answer("NO", reasons=["No: irrigation does not pay."])),
                               prefix="f"),
                          turn(("submit_final_answer", _answer("NO", reasons=["No: irrigation does not pay."])),
                               prefix="g")])
    t = state.trace
    rule = t["calculator"]["systems"]["hose_reel"]["rule_verdict"]
    assert rule != "NO"
    assert state.status == "done" and t["escalation"] is None
    assert t["final"]["verdict"] == rule and t["final"]["recommended_system"] == "hose_reel"
    assert t["answer_cleanup"]["text_by_code"] is True
    assert "No: irrigation does not pay." not in t["final"]["reasons"]  # the agent's text argued the wrong verdict
    assert t["final"]["reasons"][0].startswith("Yes" if rule == "YES" else "Only in some cases")
    assert guardrails.check_consistency(t["final"], t["calculator"], guardrails.grounding_sources(t))[1] == []


def test_removing_the_verdict_sentence_means_code_text():
    def bad_first(answer):
        # into the first sentence (the verdict sentence) of the first reason
        answer["reasons"][0] = answer["reasons"][0].replace(".", ", worth EUR 3,717 a year in fertiliser.", 1)
        return answer

    t = run_poznan(BadNumbersClient(bad_first)).trace
    assert t["status"] == "done" and t["answer_cleanup"]["text_by_code"] is True
    assert "first reason" in t["answer_cleanup"]["why"]
    assert t["final"]["reasons"] == answer_cleanup.code_reasons(t["calculator"], t["final"]["recommended_system"])


def test_removing_more_than_half_the_text_means_code_text():
    def mostly_bad(answer):
        answer["reasons"] = answer["reasons"][:1] + [f"It saves EUR {3717 + i} a year on fertiliser and EUR "
                                                     f"{6123 + i} on labour." for i in range(4)]
        answer["caveats"] = [f"Soil checks cost EUR {1234 + i}." for i in range(3)]
        return answer

    t = run_poznan(BadNumbersClient(mostly_bad)).trace
    cleanup = t["answer_cleanup"]
    assert t["status"] == "done" and cleanup["text_by_code"] is True and "half" in cleanup["why"]
    assert len(cleanup["removed"]) == 7 and cleanup["removed_share"] > 0.5


def test_a_bad_caveat_is_removed_and_the_rest_kept():
    def bad_caveat(answer):
        answer["caveats"] = ["Get a soil test first: it costs EUR 1,234."] + answer["caveats"]
        return answer

    t = run_poznan(BadNumbersClient(bad_caveat)).trace
    removed = t["answer_cleanup"]["removed"]
    assert [(r["field"], r["item"]) for r in removed] == [("caveats", 0)]
    assert t["final"]["caveats"] == t["answer_cleanup"]["agent_answer"]["caveats"][1:]
    assert t["final"]["reasons"] == t["answer_cleanup"]["agent_answer"]["reasons"]


def test_only_the_bad_sentence_of_a_reason_goes():
    def two_sentences(answer):
        answer["reasons"][1] = answer["reasons"][1] + " " + BAD
        return answer

    t = run_poznan(BadNumbersClient(two_sentences)).trace
    kept = t["answer_cleanup"]["agent_answer"]["reasons"][1].replace(" " + BAD, "")
    assert t["final"]["reasons"][1] == kept
    assert t["answer_cleanup"]["removed"][0]["sentence"] == BAD


def test_a_source_with_an_unknown_url_is_dropped_not_escalated():
    def bad_source(answer):
        answer["sources"] = answer["sources"] + [{"title": "Price list", "url": "https://example.com/made-up"}]
        return answer

    t = run_poznan(BadNumbersClient(bad_source)).trace
    assert t["status"] == "done"
    assert all(s["url"] != "https://example.com/made-up" for s in t["final"]["sources"])
    assert t["answer_cleanup"]["removed_sources"] == [{"title": "Price list", "url": "https://example.com/made-up"}]
    assert t["final"]["reasons"] == t["answer_cleanup"]["agent_answer"]["reasons"]


def test_a_real_trigger_still_escalates_after_the_cleanup():
    form = {**POZNAN, "water_source": "none"}
    state, _ = _to_final([turn(("submit_final_answer", _answer("YES", reasons=["Payback is 37 years."])), prefix="f"),
                          turn(("submit_final_answer", _answer("YES", reasons=["Payback is 37 years."])), prefix="g")],
                         form=form)
    t = state.trace
    assert state.status == "escalated" and t["final"] is not None and "answer_cleanup" in t
    assert any("no water source" in r.lower() for r in t["escalation"]["reasons"])
    assert not any("could not match" in r for r in t["escalation"]["reasons"])


def test_submitting_before_any_calculation_is_refused_without_a_fallback():
    state = loop.start_run(POZNAN, client=_sequence([
        turn(("submit_final_answer", _answer("YES")), prefix="a"),
        turn(("submit_final_answer", _answer("YES")), prefix="b"),
        turn(("submit_final_answer", _answer("YES")), prefix="c"),
    ]), services=make_services())
    t = state.trace
    assert t["final"] is None and "answer_cleanup" not in t and t["escalation"] is None
    assert len(t["rejected_answers"]) == 3
    assert all("calculat" in "; ".join(r["problems"]) for r in t["rejected_answers"])


def _sequence(turns):
    from evals.scripted_client import SequenceClient, text_block
    return SequenceClient(turns + [[text_block("Which field do you mean?")]])


def test_escalation_reasons_have_no_answer_check_trigger():
    assert not hasattr(guardrails, "ANSWER_CHECK_FAILED")
    with pytest.raises(TypeError):
        guardrails.escalation_reasons(water_source="well", consistency_failures=2)
    assert guardrails.escalation_reasons(water_source="well", ha=40) == []


# ---------------------------------------------------------------- the code explanation

def _saved_traces():
    out = []
    for p in sorted(glob.glob(str(REPO / "evals/results/**/*.json"), recursive=True)):
        if p.endswith("summary.json"):
            continue
        d = json.loads(Path(p).read_text())
        t = d.get("trace", d)
        if isinstance(t, dict) and (t.get("calculator") or {}).get("systems"):
            out.append(t)
    return out


def test_code_text_is_grounded_plain_and_verdict_first_on_every_saved_calculator(dry_trace):  # noqa: F811
    traces = _saved_traces() + [dry_trace]
    seen = set()
    for t in traces:
        calc = t["calculator"]
        sources = guardrails.grounding_sources(t)
        for system, info in calc["systems"].items():
            if not info.get("suitable_for_field", True):
                continue
            verdict = calc_model.expected_verdict(calc, system)
            seen.add(verdict)
            final = {"verdict": verdict, "recommended_system": system,
                     "reasons": answer_cleanup.code_reasons(calc, system),
                     "caveats": answer_cleanup.code_caveats(t), "sources": []}
            assert guardrails.check_consistency(final, calc, sources)[1] == [], (system, final["reasons"])
            assert checks.check_plain_language({"final": final})["passed"], final
            assert 2 <= len(final["reasons"]) <= 5
            first = final["reasons"][0]
            assert first.startswith({"YES": "Yes", "MARGINAL": "Only in some cases", "NO": "No",
                                     "SYSTEM_CHOICE": calc_model.SYSTEM_CHOICE_HEADLINE}[verdict])
    assert seen == {"YES", "MARGINAL", "NO", "SYSTEM_CHOICE"}


def test_code_text_for_marginal_names_the_failing_case():
    calc = next(t["calculator"] for t in _saved_traces()
                if any(s["rule_verdict"] == "MARGINAL" for s in t["calculator"]["systems"].values()))
    system = next(k for k, s in calc["systems"].items() if s["rule_verdict"] == "MARGINAL")
    first = answer_cleanup.code_reasons(calc, system)[0]
    sc = calc["systems"][system]["scenarios"]
    if sc["future"]["npv_eur"] <= 0:
        assert "future climate" in first
    if sc["low_price"]["npv_eur"] <= 0:
        assert "lower prices" in first


def test_sentence_split_keeps_decimals_and_amounts_together():
    parts = answer_cleanup.split_sentences("It costs EUR 103,600. It pays back in 1.1 years! Next: drip.")
    assert parts == ["It costs EUR 103,600.", "It pays back in 1.1 years!", "Next: drip."]


# ---------------------------------------------------------------- what the farmer sees

def test_result_screen_shows_the_verdict_and_says_what_code_did(monkeypatch):
    at = fill_form(live_app(monkeypatch, client=BadNumbersClient(add_bad_sentence)))
    next(b for b in at.button if b.label == "Approve and calculate").click().run()
    t = at.session_state.run.trace
    assert t["status"] == "done" and "answer_cleanup" in t
    assert not any("Expert review" in str(e.value) for e in at.error)
    shown = " ".join(str(m.value) for m in at.markdown)
    assert "3,717" not in shown and "3\\,717" not in shown
    captions = " ".join(c.value for c in at.caption)
    assert "left out 1 sentence" in captions


def test_why_caption_names_who_wrote_the_text():
    from ui import view
    assert "checked every number" in view.why_caption({})
    assert "left out 2 sentences" in view.why_caption({"answer_cleanup": {"text_by_code": False, "removed": [{}, {}]}})
    by_code = view.why_caption({"answer_cleanup": {"text_by_code": True, "removed": [{}]}})
    assert "Written by RainCheck from the calculator" in by_code


# ---------------------------------------------------------------- evals, judge, spec

def test_eval_check_flags_a_cleaned_answer():
    t = run_poznan(BadNumbersClient(add_bad_sentence)).trace
    results = {r["check"]: r for r in (f(t) for f in checks.ALWAYS_ON) if r}
    assert results["answer_used_as_written"]["passed"] is False
    assert "1 sentence" in results["answer_used_as_written"]["detail"]
    assert results["narrative_grounded"]["passed"] is True
    clean = run_poznan(ScriptedClient()).trace
    assert checks.check_answer_used_as_written(clean) is None


def test_judge_sees_the_cleanup_and_knows_it_is_not_an_escalation():
    t = run_poznan(BadNumbersClient(add_bad_sentence)).trace
    record = judge.run_record(t)
    assert record["answer_cleanup"]["text_by_code"] is False
    assert record["answer_cleanup"]["removed"][0]["sentence"].startswith('<untrusted source="removed_sentence">')
    assert "fails the consistency check twice" not in judge.SYSTEM_PROMPT
    assert "answer_cleanup" in judge.SYSTEM_PROMPT and "not an escalation" in judge.SYSTEM_PROMPT


def test_spec_section_8_describes_the_cleanup():
    spec = (REPO / "SPEC.md").read_text()
    sec8 = spec[spec.index("## 8. Guardrails"):spec.index("## 9. Evaluation")]
    assert "consistency check failed twice;" not in sec8
    assert "answer_cleanup" in sec8 and "more than half" in sec8
