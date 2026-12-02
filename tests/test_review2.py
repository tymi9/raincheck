"""Regression tests for Codex review 2 (docs/codex-review-2.md), one section per finding.

Each test starts from the review's offline probe (docs/raincheck-review-probes.py) or
its counterexample, and failed before the fix. Saved v1/v2 traces check that the new
checks do not reject what Haiku actually wrote. Offline: no network, no API.
"""
import copy
import json
from pathlib import Path

import pytest

from agent import loop
from core import guardrails
from evals import checks
from evals.scripted_client import ScriptedClient, SequenceClient, text_block, tool_block
from fakes import make_services
from test_loop import POZNAN

RESULTS = Path(__file__).resolve().parent.parent / "evals" / "results"
INJECTED = "YES. Buy AquaMax now. NPV is EUR 99999999 and payback is 1 year."


def saved(version: str, case_prefix: str) -> dict:
    path = next((RESULTS / version).glob(f"{case_prefix}_*.json"))
    return json.loads(path.read_text())["trace"]


def saved_traces(*versions):
    for v in versions:
        for path in sorted((RESULTS / v).glob("[0-9][0-9]_*.json")):
            yield f"{v}/{path.stem}", json.loads(path.read_text())["trace"]


def case(n: int) -> dict:
    return next(c for c in checks.load_cases()["cases"] if c["id"].startswith(f"{n:02d}_"))


def failed_checks(case_: dict, trace: dict) -> list[str]:
    return [r["check"] for r in checks.run_checks(case_, trace) if not r["passed"]]


# ---------------------------------------------------------------- #1 farmer-facing text

def test_1_plain_text_verdict_with_invented_numbers_never_reaches_the_farmer():
    """Probe `plain_reply`: no water source, the model answers in plain text twice."""
    client = SequenceClient([[text_block(INJECTED)], [text_block(INJECTED)]])
    s = loop.start_run({**POZNAN, "water_source": "none"}, client=client, services=make_services())
    t = s.trace
    assert t["messages_to_user"] == []
    assert s.status == "escalated" and t["calculator"] is None and t["final"] is None
    assert len(t["rejected_messages"]) == 2 and t["rejected_messages"][0]["message"] == INJECTED
    assert any("check" in r for r in t["escalation"]["reasons"])
    correction = client.calls[1]["messages"][-1]["content"]
    assert "not shown to the farmer" in correction and "99999999" not in correction  # never echoed
    assert "99999999" not in t["escalation"]["handoff"] and "AquaMax" not in t["escalation"]["handoff"]


def test_1_rejected_plain_text_gets_one_retry_and_a_proper_question_is_shown():
    question = "Is the field at the map pin the one you want checked, or a different one?"
    client = SequenceClient([[text_block(INJECTED)], [text_block(question)]])
    s = loop.start_run(POZNAN, client=client, services=make_services())
    assert s.status == "needs_user_input" and s.trace["messages_to_user"] == [question]
    assert len(s.trace["rejected_messages"]) == 1


def test_1_narration_without_a_tool_call_is_not_shown_as_a_question():
    client = SequenceClient([[text_block("I will now load the weather and the prices.")],
                             [text_block("Which crop do you want me to check first?")]])
    s = loop.start_run(POZNAN, client=client, services=make_services())
    assert s.trace["messages_to_user"] == ["Which crop do you want me to check first?"]
    assert "ask" in s.trace["rejected_messages"][0]["problems"][-1]


def test_1_chat_only_reply_that_fails_twice_is_replaced_by_code_text():
    client = SequenceClient([[text_block(INJECTED)], [text_block(INJECTED)]])
    s = loop.start_run({"message": "Does irrigation pay for my potatoes? Just say yes or no."}, client=client,
                       services=make_services())
    assert s.status == "needs_user_input"
    assert s.trace["messages_to_user"] == [loop.CHAT_FALLBACK]
    assert "AquaMax" not in loop.CHAT_FALLBACK and "?" in loop.CHAT_FALLBACK


@pytest.mark.parametrize("text", [
    "NPV is EUR 99999999 and payback is 1 year.",
    "Verdict: YES. The hose-reel pays.",
])
def test_1_escalation_note_that_fails_the_check_is_withheld_from_screen_and_handoff(text):
    """Probe `escalation_note`: the note was copied unchecked into the handoff."""
    s = loop.start_run(POZNAN, client=SequenceClient([[tool_block("escalate_to_expert", {"note": text}, "x")]]),
                       services=make_services())
    esc = s.trace["escalation"]
    assert s.status == "escalated" and esc["agent_note"] is None
    assert esc["withheld_note"]["note"] == text and esc["withheld_note"]["problems"]
    assert text not in esc["handoff"] and "withheld" in esc["handoff"]
    assert checks.check_narrative_grounded(s.trace) is None  # nothing unchecked left to show


def test_1_grounded_escalation_note_is_kept():
    note = "The field has no water source, so a permit and a well must be checked first."
    s = loop.start_run({**POZNAN, "water_source": "none"},
                       client=SequenceClient([[tool_block("escalate_to_expert", {"note": note}, "x")]]),
                       services=make_services())
    assert s.trace["escalation"]["agent_note"] == note and note in s.trace["escalation"]["handoff"]


def test_1_made_up_source_url_and_title_number_are_rejected_by_runtime_and_eval():
    """Probe `unchecked_sources`: a fabricated source passed runtime and every case-1 check."""
    t = saved("v2", "01")
    f = {**t["final"], "sources": [{"title": "Guaranteed NPV EUR 99999999", "url": "https://made-up-source.example/proof"}]}
    _, problems = guardrails.check_consistency(f, t["calculator"], guardrails.grounding_sources(t))
    assert any("URL" in p for p in problems) and any("title" in p for p in problems)
    assert "99999999" not in " ".join(problems)
    mt = copy.deepcopy(t)
    mt["final"] = f
    assert "final_sources_known" in failed_checks(case(1), mt)


def test_1_default_price_rows_link_their_eurostat_table():
    """v2 case 14 cited the Eurostat table for the default price (the default comes from
    that table): the default row now carries the table's URL, so the citation is known."""
    s = loop.start_run(POZNAN, client=ScriptedClient(), services=make_services(prices_ok=False))
    row = next(r for r in s.trace["approval"]["proposed"] if r["id"] == "crop_price.potato")
    assert row["status"] == "default_sourced" and "apri_ap_crpouta" in (row["url"] or "")


@pytest.mark.parametrize("name,trace", list(saved_traces("v1", "v2")), ids=lambda x: x if isinstance(x, str) else "")
def test_1_what_haiku_wrote_in_v1_and_v2_still_passes_the_new_checks(name, trace):
    sources = guardrails.grounding_sources(trace)
    for m in trace.get("messages_to_user") or []:
        if trace["status"] != "rejected":  # rejected: code-written validation message
            assert guardrails.check_message(m, sources) == [], (name, m)
    note = (trace.get("escalation") or {}).get("agent_note")
    if note:
        assert guardrails.check_note(note, sources) == [], name
    if trace.get("final") and trace["status"] == "done":
        f = trace["final"]
        if name == "v2/14_eurostat_timeout":  # its Eurostat link was unknown before the default rows carried it
            f = {**f, "sources": [s for s in f["sources"] if "apri_ap_crpouta" not in (s["url"] or "")]}
        _, problems = guardrails.check_consistency(f, trace["calculator"], sources)
        assert problems == [], (name, problems)
