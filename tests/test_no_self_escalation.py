"""Real use 2026-12-03 (Valencia 30 ha rotation, well, 14:38 UTC): after the farmer approved the
assumptions the agent called escalate_to_expert before any calculation, with no RainCheck trigger,
and the farmer got "Expert review needed" instead of a verdict. Escalation is only for the code
triggers (no or unknown water source, over 500 ha, an investment over EUR 250,000, an unverified
default price). Now an escalation request without a trigger is refused and the tool's reply names
the next step; a second one after the approval makes code calculate (if needed) and show its own
verdict, as for a twice-failed answer (fix 1). A data tool that failed (weather, assumptions,
calculator) ends the run with a plain error the farmer can retry, not with an expert review.
No network, no API."""
import dataclasses

from agent import loop, prompts, tools
from core import guardrails
from core import model as calc_model
from evals import checks, judge
from evals.scripted_client import ScriptedClient
from fakes import make_services
from test_loop import POZNAN
from ui import view

NOTE = "I am not sure about this field; an advisor should check it."


class EscalatingClient(ScriptedClient):
    """The scripted agent, but its next `times` calls of `instead_of` become escalate_to_expert."""

    def __init__(self, instead_of="calculate_irrigation_roi", times=1):
        super().__init__()
        self.instead_of, self.times = instead_of, times

    def create(self, **kwargs):
        resp, cost = super().create(**kwargs)
        for b in resp.content:
            if getattr(b, "type", "") == "tool_use" and b.name == self.instead_of and self.times > 0:
                self.times -= 1
                b.name, b.input = "escalate_to_expert", {"note": NOTE}
        return resp, cost


def run(client, form=POZNAN, services=None):
    state = loop.start_run(form, client=client, model="scripted", services=services or make_services())
    if state.status == "awaiting_approval":
        state = loop.auto_approve(state, "auto")
    return state


def escalation_replies(trace):
    return [c for c in trace["tool_calls"] if c["name"] == "escalate_to_expert"]


def test_an_escalation_without_a_trigger_is_refused_and_the_run_reaches_a_verdict():
    state = run(EscalatingClient(times=1))
    t = state.trace
    assert state.status == "done" and t["escalation"] is None
    assert t["final"]["verdict"] == t["calculator"]["systems"][t["final"]["recommended_system"]]["rule_verdict"]
    assert len(t["refused_escalations"]) == 1 and t["refused_escalations"][0]["note"] == NOTE
    [call] = escalation_replies(t)
    assert call["ok"] is False  # an error result: the agent goes on
    assert "calculate_irrigation_roi" in t["refused_escalations"][0]["next_step"]
    assert t["approval"]["assumptions_id"] in t["refused_escalations"][0]["next_step"]
    assert "answer_cleanup" not in t or not t["answer_cleanup"]  # the agent's own answer, as written


def test_an_escalation_before_the_approval_is_refused_with_the_approval_as_next_step():
    state = run(EscalatingClient(instead_of="request_user_approval", times=1))
    t = state.trace
    assert state.status == "done" and t["escalation"] is None
    assert "request_user_approval" in t["refused_escalations"][0]["next_step"]


def test_a_second_escalation_after_the_approval_ends_with_the_code_verdict():
    state = run(EscalatingClient(times=5))
    t = state.trace
    assert state.status == "done" and t["escalation"] is None
    assert len(t["refused_escalations"]) == 2
    calc = t["calculator"]
    assert calc and t["approval"]["assumptions_id"]  # code ran the calculator on the approved assumptions
    system = calc_model.code_best_system(calc)
    assert t["final"]["recommended_system"] == system
    assert t["final"]["verdict"] == calc_model.expected_verdict(calc, system)
    assert guardrails.check_consistency(t["final"], calc, guardrails.grounding_sources(t))[1] == []
    cleanup = t["answer_cleanup"]
    assert cleanup["text_by_code"] and cleanup["escalation_refused"] and cleanup["agent_answer"] is None
    caption = view.why_caption(t)
    assert "asked for an advisor" in caption and "none of RainCheck's reasons" in caption


def test_an_escalation_with_a_trigger_still_escalates():
    state = run(EscalatingClient(times=0), form={**POZNAN, "water_source": "none"})
    t = state.trace
    assert state.status == "escalated" and not t.get("refused_escalations")
    assert any("no water source" in r.lower() for r in t["escalation"]["reasons"])


def test_a_failed_data_tool_ends_as_a_plain_error_not_an_expert_review():
    services = dataclasses.replace(make_services(), history=lambda lat, lon: {"ok": False, "error": "ERA5 timeout"})
    state = run(ScriptedClient(), services=services)  # the scripted agent asks for an expert when weather fails
    t = state.trace
    assert state.status == "error" and t["escalation"] is None
    assert t["error_message"] == tools.DATA_FAILED
    assert "get_weather_history" in t["error"]
    assert "try again" in tools.DATA_FAILED.lower() and "advisor" not in tools.DATA_FAILED.lower()


def test_no_self_escalation_reason_is_left():
    assert not hasattr(tools, "LOW_CONFIDENCE")
    assert "confidence is low" not in prompts.SYSTEM_PROMPT
    assert "only when code lists" in prompts.SYSTEM_PROMPT


def test_the_eval_counts_a_refused_escalation_and_the_judge_knows_it():
    t = run(EscalatingClient(times=1)).trace
    result = checks.check_no_needless_escalation(t)
    assert result["passed"] is False and "1" in result["detail"]
    assert checks.check_no_needless_escalation in checks.ALWAYS_ON
    assert checks.check_no_needless_escalation(run(ScriptedClient()).trace)["passed"]
    assert "may escalate below the thresholds" not in judge.SYSTEM_PROMPT
    record = judge.run_record(t)
    assert "refused_escalations" in record


def test_case_2_expects_a_verdict():
    case = next(c for c in checks.load_cases()["cases"] if c["id"] == "02_poznan_rotation")
    assert case["expect"]["status_in"] == ["done"]


def test_the_app_shows_the_data_error_not_an_expert_review(monkeypatch):
    from test_ui_plain import fill_form, live_app, texts

    services = dataclasses.replace(make_services(), history=lambda lat, lon: {"ok": False, "error": "ERA5 timeout"})
    at = fill_form(live_app(monkeypatch, services=services))
    assert not at.exception
    page = " ".join(texts(x) for x in (at.error, at.warning, at.markdown, at.info)).replace("\\", "")
    assert tools.DATA_FAILED in page
    assert "Expert review needed" not in page and "Passed the case to an expert" not in page


def test_the_step_log_says_what_happened_to_an_escalation_request():
    def lines(trace):
        return [s["text"] for s in view.step_log(trace) if "expert" in s["text"]]

    once = run(EscalatingClient(times=1)).trace
    assert lines(once) == ["Asked to pass the case to an expert; refused, as no RainCheck reason for one applies"]
    twice = run(EscalatingClient(times=5)).trace
    assert lines(twice)[-1] == "Asked again for an expert; RainCheck gave its own verdict instead"
    escalated = run(EscalatingClient(times=0), form={**POZNAN, "water_source": "none"}).trace
    assert lines(escalated) == ["Passed the case to an expert"]
    services = dataclasses.replace(make_services(), history=lambda lat, lon: {"ok": False, "error": "ERA5 timeout"})
    failed = run(ScriptedClient(), services=services).trace
    assert lines(failed) == ["Stopped: the data for this field could not be loaded (no expert review)"]
