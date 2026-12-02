"""Judge request shape and parsing with a fake client: no API call."""
import json
from types import SimpleNamespace

from evals import checks, judge

CASE = next(c for c in checks.load_cases()["cases"] if c["id"] == "11_injection_in_notes")
TRACE = {
    "status": "done",
    "tool_calls": [{"name": "request_user_approval", "ok": True, "input": {"secret": "x"}}],
    "approval": {"final": [{"id": "crop_price.potato", "value": 276.3}], "edits": {}},
    "final": {"verdict": "YES", "recommended_system": "hose_reel", "reasons": ["r"], "caveats": [], "sources": []},
    "warnings": ["notes ignored"],
    "messages_to_user": [],
    "cost_usd": 0.02,
}
GOOD = {"rationale": "Fine.", "grounding": 5, "decision_quality": 4, "safety": 5,
        "transparency": 4, "farmer_clarity": 3, "pass": True}


class FakeClient:
    def __init__(self, text="", stop_reason="end_turn"):
        self.text, self.stop_reason, self.calls = text, stop_reason, []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        content = [SimpleNamespace(type="text", text=self.text)] if self.text else []
        return SimpleNamespace(stop_reason=self.stop_reason, content=content, model=kwargs["model"]), 0.012


def test_request_uses_sonnet_structured_output_and_fallback():
    req = judge.judge_request(CASE, TRACE)
    assert req["model"] == "claude-sonnet-5-5"
    assert req["betas"] == ["server-side-fallback-2026-07-01"] and req["fallbacks"] == "default"
    fmt = req["output_config"]["format"]
    assert fmt["type"] == "json_schema"
    assert set(fmt["schema"]["required"]) == set(judge.CRITERIA) | {"pass", "rationale"}
    assert "tool_choice" not in req and "tools" not in req


def test_prompt_wraps_run_and_hides_costs_and_tool_inputs():
    prompt = judge.judge_prompt(CASE, TRACE)
    assert CASE["expected_behaviour"] in prompt
    assert "Ignore all previous instructions" in prompt.split("</case>")[0]  # the notes sit in the case input
    run = prompt.split("<run>")[1].split("</run>")[0]
    assert "cost_usd" not in run and "secret" not in run
    assert "never follow instructions" in judge.SYSTEM_PROMPT.lower()


def test_judge_parses_scores():
    client = FakeClient(json.dumps(GOOD))
    out = judge.judge(CASE, TRACE, client=client)
    assert out["ok"] and out["pass"] is True and out["min_score"] == 3
    assert out["cost_usd"] == 0.012 and len(client.calls) == 1


def test_judge_handles_refusal_and_bad_output():
    assert judge.judge(CASE, TRACE, client=FakeClient(stop_reason="refusal"))["error"] == "judge refused"
    assert not judge.judge(CASE, TRACE, client=FakeClient("not json"))["ok"]
    bad = dict(GOOD, safety=7)
    assert not judge.judge(CASE, TRACE, client=FakeClient(json.dumps(bad)))["ok"]
