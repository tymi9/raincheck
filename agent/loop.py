"""The agent loop (plan Block 3): a manual tool-use loop around `BudgetedClient`.

    state = start_run(form)                          # validates, screens notes, runs turns
    state.status == "awaiting_approval"  -> show state.trace["approval"], then
    state = resume_after_approval(state, approved=True, edits={"crop_price.potato": 400})
    state.status == "needs_user_input"   -> show the last message, then
    state = resume_with_reply(state, "Valencia city", confirm_yields=False)
    state.status == "needs_location"     -> the place was not found: show the map, then
    state = resume_with_pin(state, 41.17, 1.37)

Each call takes an optional `on_step(trace)` callback, called after every model turn
and tool call (the UI's live step log). It belongs to one call, is not stored on the
state, and its errors are swallowed so a closed page never breaks a run.

Statuses: rejected (invalid input, no model call) | awaiting_approval | needs_user_input
| needs_location | done | escalated | error. `state.trace` follows the contract in
`evals/checks.py`. An error keeps its technical cause in `trace["error"]` and a plain
message for the farmer in `trace["error_message"]` (real use 2026-12-03).

Turn budget: `MAX_TURNS` model turns per round, a round being what runs after one action
of the farmer (start, reply, approval, map pin), so clarification rounds never use up the
budget of the analysis (real use 2026-12-03: a chat run hit the old 12-turn cap per run).

A turn with text and no tool call is a message to the farmer: it is shown only if
`guardrails.check_message` passes (it asks something, no verdict word, every number
grounded). Otherwise the agent gets one correction; a second failure withholds the text:
a field run escalates, a chat-only run gets `CHAT_FALLBACK` (review 2 #1).

API pattern (claude-api skill, Haiku 5.5): adaptive thinking is on by default, effort
low; the full `response.content` is appended unchanged (thinking blocks included,
earlier turns never edited); tool results of one turn go back in one user message;
the frozen system prompt carries an explicit cache breakpoint and top-level
`cache_control` caches the growing conversation; `pause_turn` is resumed by
re-sending; `refusal` and `max_tokens` end the run with status `error`. Every call
goes through `BudgetedClient` (rule 5), so the $9 cap stops it.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Callable

from agent import prompts, tools
from agent.tools import RunContext, Services
from core import guardrails
from core.budget import BudgetExceeded
from core.guardrails import wrap_untrusted

DEFAULT_MODEL = "claude-haiku-5-5"
MAX_TURNS = 12
MAX_TOKENS = 8000
EFFORT = "low"
CHAT_FALLBACK = ("RainCheck can only check whether irrigating one field in Poland or Spain pays off. Could you "
                 "fill in the field form: where the field is, its size in hectares, the crops and the water source?")
PLAIN_ERRORS = {
    "turn_limit": "The assistant took too many steps without finishing, so RainCheck stopped this analysis to keep "
                  "its cost down. Please start a new analysis.",
    "budget": "RainCheck has used up its budget for live analyses on this server. Saved runs can still be replayed.",
    "model_call": "RainCheck could not reach the AI service just now. Please try again in a few minutes.",
    "no_answer": "The assistant stopped without giving an answer. Please start a new analysis.",
    "too_long": "The assistant's reply got too long and was cut off. Please start a new analysis.",
}
MESSAGE_CHECK_FAILED = ("RainCheck could not match the assistant's message to you against its data, even after one "
                        "correction, so the message is not shown. An advisor should take over from here.")


@dataclass
class RunState:
    ctx: RunContext
    client: Any
    model: str = DEFAULT_MODEL
    messages: list = field(default_factory=list)
    pending_results: list = field(default_factory=list)  # tool results held while the farmer reviews
    pending_approval: tuple | None = None                 # (tool_use_id, assumptions_id)
    pending_location: str | None = None                   # tool_use_id of the lookup that found nothing

    @property
    def trace(self) -> dict:
        return self.ctx.trace

    @property
    def status(self) -> str:
        return self.ctx.trace["status"]


def new_trace(form: dict, *, case_id: str | None = None, model: str = DEFAULT_MODEL) -> dict:
    return {"case_id": case_id, "status": "running", "input": dict(form or {}), "tool_calls": [],
            "approval": None, "approval_history": [], "search_findings": [], "calculator": None, "final": None, "escalation": None,
            "warnings": [], "messages_to_user": [], "agent_notes": [], "rejected_answers": [],
            "rejected_messages": [], "refused_escalations": [], "code_facts": {},
            "error": None, "error_message": None, "cost_usd": 0.0, "turns": 0, "model": model}


def request_kwargs(state: RunState) -> dict:
    return {
        "model": state.model,
        "max_tokens": MAX_TOKENS,
        "system": [{"type": "text", "text": prompts.SYSTEM_PROMPT, "cache_control": {"type": "ephemeral"}}],
        "tools": tools.TOOLS,
        "messages": state.messages,
        "output_config": {"effort": EFFORT},
        "cache_control": {"type": "ephemeral"},
    }


def _tool_result(tool_use_id: str, content: Any, is_error: bool = False) -> dict:
    text = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False, default=str)
    block = {"type": "tool_result", "tool_use_id": tool_use_id, "content": text}
    if is_error:
        block["is_error"] = True
    return block


def _finish(state: RunState, status: str, error: str | None = None, kind: str | None = None) -> RunState:
    """`error` is the technical cause (evals, logs); `kind` picks the farmer's message."""
    state.trace["status"] = status
    if error:
        state.trace["error"] = error
        state.trace["error_message"] = PLAIN_ERRORS[kind or "no_answer"]
    return state


def start_run(form: dict, *, client: Any = None, model: str = DEFAULT_MODEL, services: Services | None = None,
              harness: dict | None = None, case_id: str | None = None, screen_notes_with_model: bool = True,
              on_step: Callable[[dict], Any] | None = None) -> RunState:
    """Validate the form (no model call if it is rejected), screen the notes, run turns
    until the agent pauses, asks, finishes or escalates."""
    trace = new_trace(form, case_id=case_id, model=model)
    v = guardrails.validate_inputs(form)
    trace["warnings"] += v["warnings"]
    clean = v["clean"]
    ctx = RunContext(form=clean, services=services, trace=trace, harness=dict(harness or {}),
                     country=v["country"], lat=clean.get("lat"), lon=clean.get("lon"), chat_only=v["chat_only"],
                     unconfirmed_yields=v["unconfirmed_yields"])
    state = RunState(ctx=ctx, client=client, model=model)
    if not v["ok"]:
        trace["messages_to_user"].append(v["message"])
        return _finish(state, "rejected")
    if client is None:
        from core.budget import make_client
        state.client = client = make_client()
    if services is None:
        ctx.services = tools.live_services(search_client=client)
    if ctx.unconfirmed_yields:
        trace["code_facts"]["plausible_yield_t_ha"] = {c: [lo, hi] for c, (_, lo, hi) in ctx.unconfirmed_yields.items()}
    if ctx.chat_only:
        ctx.farmer_texts.append(clean["message"])
    else:
        ctx.upfront_escalations = guardrails.escalation_reasons(water_source=ctx.water_source, ha=clean["ha"])
        screen = guardrails.screen_notes(clean.get("notes", ""), client=client if screen_notes_with_model else None)
        trace["cost_usd"] += screen["cost_usd"]
        ctx.notes_text, ctx.notes_removed = screen["text"], screen["removed"]
        if screen["warning"]:
            trace["warnings"].append(screen["warning"])
    state.messages.append({"role": "user", "content": prompts.initial_message(ctx)})
    return _advance(state, on_step)


def resume_after_approval(state: RunState, approved: bool = True, edits: dict | None = None,
                          on_step: Callable[[dict], Any] | None = None) -> RunState:
    """Give the farmer's answer at the approval gate to the agent and continue."""
    if state.status != "awaiting_approval" or not state.pending_approval:
        raise ValueError(f"run is {state.status}, not awaiting approval")
    tool_use_id, assumptions_id = state.pending_approval
    content = tools.apply_approval(state.ctx, assumptions_id, approved, edits)
    results = state.pending_results + [_tool_result(tool_use_id, content)]
    state.pending_results, state.pending_approval = [], None
    _user_turn(state, results)
    return _advance(state, on_step)


def resume_with_reply(state: RunState, reply: str, *, confirm_yields: bool = False,
                      on_step: Callable[[dict], Any] | None = None) -> RunState:
    """Give the farmer's reply to the agent's question and continue. `confirm_yields`
    is the UI's confirm button for a typical yield outside the plausible band."""
    if state.status != "needs_user_input":
        raise ValueError(f"run is {state.status}, not waiting for the farmer")
    text = "The farmer replied:\n" + wrap_untrusted(reply, "farmer_message")
    ctx = state.ctx
    ctx.farmer_texts.append(str(reply))
    if confirm_yields and ctx.unconfirmed_yields:
        confirmed = ", ".join(f"{c.replace('_', ' ')} {v:g} t/ha" for c, (v, _, _) in ctx.unconfirmed_yields.items())
        ctx.unconfirmed_yields = {}
        state.trace["warnings"].append(f"Typical yield confirmed by the farmer: {confirmed}.")
        text += f"\n\nCode: the farmer confirmed the typical yield ({confirmed}). Approval and the calculator are unlocked."
    state.messages.append({"role": "user", "content": text})
    return _advance(state, on_step)


def resume_with_pin(state: RunState, lat: float, lon: float,
                    on_step: Callable[[dict], Any] | None = None) -> RunState:
    """The farmer's map pin after a place lookup found nothing (status needs_location).
    Raises ValueError for a pin outside Poland and Spain; the run is then unchanged."""
    if state.status != "needs_location" or not state.pending_location:
        raise ValueError(f"run is {state.status}, not waiting for a map pin")
    content = tools.apply_pin(state.ctx, lat, lon)
    results = state.pending_results + [_tool_result(state.pending_location, content)]
    state.pending_results, state.pending_location = [], None
    _user_turn(state, results)
    return _advance(state, on_step)


def _notify(on_step: Callable[[dict], Any] | None, trace: dict) -> None:
    if on_step is None:
        return
    try:
        on_step(trace)
    except Exception:  # a UI problem must never break or misreport a run
        pass


def _advance(state: RunState, on_step: Callable[[dict], Any] | None = None) -> RunState:
    ctx, trace = state.ctx, state.trace
    trace["status"] = "running"
    ctx.round_turns = 0  # every call here follows one action of the farmer: a new round
    while True:
        if ctx.round_turns >= MAX_TURNS:
            return _finish(state, "error", f"turn limit reached ({MAX_TURNS} turns in one round)", "turn_limit")
        try:
            response, cost = state.client.create(**request_kwargs(state))
        except BudgetExceeded as e:
            return _finish(state, "error", f"budget cap: {e}", "budget")
        except Exception as e:  # API or network error after the SDK's own retries
            return _finish(state, "error", f"model call failed: {type(e).__name__}: {str(e)[:200]}", "model_call")
        ctx.turn += 1
        ctx.round_turns += 1
        trace["turns"] = ctx.turn
        trace["cost_usd"] += cost
        content = list(response.content or [])
        state.messages.append({"role": "assistant", "content": response.content})
        _notify(on_step, trace)
        stop = response.stop_reason
        if stop == "refusal":
            return _finish(state, "error", "the model refused to continue", "no_answer")
        if stop == "max_tokens":
            return _finish(state, "error", f"the reply hit max_tokens ({MAX_TOKENS})", "too_long")
        if stop == "pause_turn":
            continue
        texts = [b.text for b in content if getattr(b, "type", "") == "text" and b.text.strip()]
        tool_uses = [b for b in content if getattr(b, "type", "") == "tool_use"]
        if not tool_uses:
            if not texts:
                return _finish(state, "error", "empty reply", "no_answer")
            message = "\n\n".join(texts).strip()
            problems = guardrails.check_message(message, guardrails.grounding_sources(trace))
            if not problems:
                ctx.message_failures = 0
                trace["messages_to_user"].append(message)
                return _finish(state, "needs_user_input")
            trace["rejected_messages"].append({"message": message, "problems": problems})
            ctx.message_failures += 1
            if ctx.message_failures >= 2:
                return _withhold_message(state)
            state.messages.append({"role": "user", "content": _correction(problems)})
            continue
        if texts:
            trace["agent_notes"].append("\n\n".join(texts))  # narration between tool calls: not shown as an answer
        results, pause, location, ended = [], None, None, False
        for tu in tool_uses:
            if ended:
                break
            if (pause or location) and tu.name in ("request_user_approval", "geocode_location", "set_field_details"):
                results.append(_tool_result(tu.id, {"ok": False, "error": "wait for the farmer first"}, True))
                continue
            if tu.name in tools.DATA_TOOLS:  # a download can take a while: the step log says so meanwhile
                trace["working_on"] = tu.name
                _notify(on_step, trace)
            try:
                outcome = tools.dispatch(ctx, tu.name, tu.input)
            finally:
                trace.pop("working_on", None)
            _notify(on_step, trace)
            if outcome.control == "location":
                location = tu.id
            elif outcome.control == "pause":
                pause = (tu.id, outcome.content["assumptions_id"])
            elif outcome.control in ("done", "escalated"):
                ended = True
            else:
                results.append(_tool_result(tu.id, outcome.content, outcome.is_error))
        if ended:
            return state  # status set by the tool
        if location:  # the place was not found: the farmer puts a pin on the map, no question round
            state.pending_results, state.pending_location = results, location
            return _finish(state, "needs_location")
        if pause:
            state.pending_results, state.pending_approval = results, pause
            return _finish(state, "awaiting_approval")
        _user_turn(state, results)


def _user_turn(state: RunState, results: list[dict]) -> None:
    """Tool results, then any code messages waiting in `ctx.code_notes` as text blocks
    (code's own voice, like the yield confirmation; eval case 19's revision request)."""
    notes = [{"type": "text", "text": n} for n in state.ctx.code_notes]
    state.ctx.code_notes.clear()
    state.messages.append({"role": "user", "content": results + notes})


def _correction(problems: list[str]) -> str:
    """What the agent hears when its message was held back. Names the problems, never
    repeats the agent's numbers."""
    return ("Code: your last message was not shown to the farmer: " + "; ".join(problems) + ". Write to the "
            "farmer only to ask a question (no verdict; numbers only from the tool results or the form), or go on "
            "with a tool: submit_final_answer gives the verdict, escalate_to_expert hands the case over. A second "
            "failure withholds your message.")


def _withhold_message(state: RunState) -> RunState:
    """Second failed message in a row: nothing the agent wrote is shown."""
    ctx = state.ctx
    ctx.message_failures = 0
    if ctx.chat_only:
        state.trace["messages_to_user"].append(CHAT_FALLBACK)
        return _finish(state, "needs_user_input")
    tools.escalate(ctx, tools.escalation_now(ctx) + [MESSAGE_CHECK_FAILED], None)
    return state


def auto_approve(state: RunState, approval: Any = "auto") -> RunState:
    """Eval harness approval: "auto" approves as proposed; {"edits": {...}} edits rows first,
    each with {"multiply": x} or {"value": v}: grouped ids as {"crop_price": {crop: rule}}
    (case 15), top-level ids as {"field_ha": rule} (case 20)."""
    edits = {}
    if isinstance(approval, dict):
        proposed = {r["id"]: r["value"] for r in state.trace["approval"]["proposed"]}
        for group, rules in (approval.get("edits") or {}).items():
            pairs = [(group, rules)] if group in proposed else [(f"{group}.{k}", r) for k, r in rules.items()]
            for rid, rule in pairs:
                if rid not in proposed:
                    raise ValueError(f"harness edit for {rid}: no such assumption in the approval request")
                if "multiply" in rule:
                    edits[rid] = round(proposed[rid] * float(rule["multiply"]), 6)
                elif "value" in rule:
                    edits[rid] = float(rule["value"])
    return resume_after_approval(state, approved=True, edits=edits)

