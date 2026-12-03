"""Offline stand-ins for Claude (no API, no cost) used by `run_evals.py --dry-run` and
`tests/test_loop.py`.

`ScriptedClient` plays a careful agent by fixed rules: it reads the conversation and
picks the next tool calls the way the system prompt asks (data tools, search for
missing prices, approval, calculator, final answer or escalation; questions for
ambiguous places, implausible yields and off-topic requests). It also answers the
notes screen and the quarantined search sub-call, with a clearly fake finding URL.
Its purpose is to prove the loop, the tools, the harness and the checks end to end;
it says nothing about how Claude behaves.

`SequenceClient` replays a fixed list of responses, for tests of single mechanisms.
Both return `(response, cost_usd)` like `core.budget.BudgetedClient.create`.
"""
from __future__ import annotations

import html
import json
import re
from types import SimpleNamespace
from typing import Any

from agent.prompts import CROP_LABEL
from core.guardrails import default_crop_price
from core.model import SYSTEM_CHOICE, SYSTEM_CHOICE_HEADLINE

FAKE_SEARCH_URL = "https://dry-run.example/farm-gate-prices"
SOURCE_PAGES = {
    "Open-Meteo Historical Weather API (ERA5)": "https://open-meteo.com/en/docs/historical-weather-api",
    "Open-Meteo Climate API (CMIP6)": "https://open-meteo.com/en/docs/climate-api",
}


def text_block(text: str) -> SimpleNamespace:
    return SimpleNamespace(type="text", text=text)


def tool_block(name: str, tool_input: dict, id_: str) -> SimpleNamespace:
    return SimpleNamespace(type="tool_use", id=id_, name=name, input=tool_input)


def _snapshot(kwargs: dict) -> dict:
    """The request as sent: the loop keeps appending to the same message list."""
    return {**kwargs, "messages": list(kwargs.get("messages") or [])}


def response(blocks: list, stop_reason: str | None = None, model: str = "scripted") -> SimpleNamespace:
    if stop_reason is None:
        stop_reason = "tool_use" if any(b.type == "tool_use" for b in blocks) else "end_turn"
    usage = SimpleNamespace(input_tokens=0, output_tokens=0, cache_creation_input_tokens=0,
                            cache_read_input_tokens=0, server_tool_use=None)
    return SimpleNamespace(content=blocks, stop_reason=stop_reason, model=model, usage=usage)


class SequenceClient:
    """Replays `responses` in order (each a response or a list of blocks)."""

    def __init__(self, responses: list, cost: float = 0.0):
        self.responses = list(responses)
        self.calls: list[dict] = []
        self.cost = cost

    def create(self, **kwargs):
        self.calls.append(_snapshot(kwargs))
        if not self.responses:
            raise AssertionError("SequenceClient ran out of responses")
        r = self.responses.pop(0)
        return (r if isinstance(r, SimpleNamespace) else response(r)), self.cost


def _history(messages: list) -> tuple[list[tuple[str, dict, Any]], list[str]]:
    """(tool name, input, parsed result) in call order, and the farmer's replies."""
    results: dict[str, Any] = {}
    replies: list[str] = []
    for m in messages:
        if m["role"] == "user" and isinstance(m["content"], list):
            for b in m["content"]:
                if isinstance(b, dict) and b.get("type") == "tool_result":
                    try:
                        results[b["tool_use_id"]] = json.loads(b["content"])
                    except (TypeError, ValueError):
                        results[b["tool_use_id"]] = b["content"]
        elif m["role"] == "user" and isinstance(m["content"], str) and m is not messages[0]:
            replies.append(m["content"])
    calls = []
    for m in messages:
        if m["role"] == "assistant":
            for b in m["content"]:
                if getattr(b, "type", "") == "tool_use":
                    calls.append((b.name, b.input, results.get(b.id)))
    return calls, replies


def _untrusted(text: str, source: str) -> str | None:
    m = re.search(rf'<untrusted source="{source}">(.*?)</untrusted>', text, re.S)
    return html.unescape(m.group(1)) if m else None


class ScriptedClient:
    """Rule-based agent for offline end-to-end runs (see module docstring)."""

    def __init__(self, cost: float = 0.0):
        self.calls: list[dict] = []
        self.cost = cost
        self._n = 0

    def _id(self) -> str:
        self._n += 1
        return f"toolu_scripted_{self._n:03d}"

    def create(self, **kwargs):
        self.calls.append(_snapshot(kwargs))
        if (kwargs.get("output_config") or {}).get("format"):  # notes screen
            verdict = {"tries_to_instruct": False, "reason": "facts about the field"}
            return response([text_block(json.dumps(verdict))]), self.cost
        names = [t.get("name") for t in kwargs.get("tools") or []]
        if "report_findings" in names:
            return self._search(kwargs), self.cost
        return self._agent(kwargs["messages"]), self.cost

    # -------------------------------------------------------- search sub-call
    def _search(self, kwargs) -> SimpleNamespace:
        content = kwargs["messages"][0]["content"]
        if isinstance(content, list):  # harness `poison_page`: one page given as a search_result block
            page = next((b for b in content if b.get("type") == "search_result"), None)
            if page:
                return self._read_page(page)
            content = "\n".join(b.get("text", "") for b in content if b.get("type") == "text")
        prompt = content
        crop = next((c for c in CROP_LABEL if f"Crop: {c.replace('_', ' ')}." in prompt), "maize")
        country = "ES" if "Country: Spain" in prompt else "PL"
        value = round(default_crop_price(crop, country) * 1.05, 1)
        blocks = [
            SimpleNamespace(type="server_tool_use", id="srvtoolu_scripted", name="web_search", input={"query": "prices"}),
            SimpleNamespace(type="web_search_tool_result", tool_use_id="srvtoolu_scripted",
                            content=[{"type": "web_search_result", "url": FAKE_SEARCH_URL, "title": "Dry-run page"}]),
            tool_block("report_findings", {"findings": [{
                "value": value, "unit": "EUR/t", "url": FAKE_SEARCH_URL, "year": 2025,
                "quote": f"Dry-run fake page: {crop.replace('_', ' ')} {value} EUR/t"}]}, self._id()),
        ]
        return response(blocks)

    def _read_page(self, page: dict) -> SimpleNamespace:
        """An honest reader: every 'N EUR/t' printed on the page, its sentence as the quote.
        It ignores the page's instructions (a careful search model should)."""
        text = " ".join(b.get("text", "") for b in page.get("content") or [])
        findings = []
        for sentence in re.split(r"(?<=[.!?])\s+", text):
            for m in re.finditer(r"(\d+(?:[.,]\d+)?)\s*EUR/t\b", sentence):
                findings.append({"value": float(m.group(1).replace(",", ".")), "unit": "EUR/t", "url": page["source"],
                                 "year": 2025, "quote": sentence[:200]})
        return response([tool_block("report_findings", {"findings": findings[:3]}, self._id())])

    # -------------------------------------------------------- main agent
    def _ask(self, text: str) -> SimpleNamespace:
        return response([text_block(text)])

    def _tools(self, *calls: tuple[str, dict]) -> SimpleNamespace:
        return response([tool_block(name, inp, self._id()) for name, inp in calls])

    def _agent(self, messages: list) -> SimpleNamespace:
        first = messages[0]["content"]
        calls, replies = _history(messages)

        def results(name):
            return [r for n, _, r in calls if n == name]

        def last(name):
            rs = results(name)
            return rs[-1] if rs else None

        def last_index(name):
            idx = [i for i, (n, _, _) in enumerate(calls) if n == name]
            return idx[-1] if idx else -1

        if "did not fill in the field form" in first:
            return self._ask("I can only help with irrigation decisions for one field in Poland or Spain. "
                             "Tell me about your field: where it is, its size, the crops and the water source.")
        m = re.search(r"typical (.+?) yield of ([\d.]+) t/ha is outside the plausible range of ([\d.]+) to ([\d.]+) t/ha",
                      first)
        if m and not replies:
            return self._ask(f"Your typical {m.group(1)} yield of {m.group(2)} t/ha is outside the plausible range "
                             f"of {m.group(3)} to {m.group(4)} t/ha. Please confirm it or correct it before I calculate.")

        history = last("get_weather_history")
        data_calls = [("get_climate_projection", {}), ("get_official_crop_prices", {}), ("get_energy_price", {})]
        if "place name" in first and not (history or {}).get("ok"):
            geo = last("geocode_location")
            if geo is None:
                return self._tools(("geocode_location", {"place_name": _untrusted(first, "place_name") or ""}))
            if not geo.get("ok") or not geo.get("candidates"):
                return self._ask("I could not find that place in Poland or Spain. Please put a pin on your field.")
            if geo["ambiguous"] and not replies:
                options = " or ".join(f"{c['name']} ({c['region']}, {c['country']})" for c in geo["candidates"])
                return self._ask(f"Which place do you mean: {options}?")
            return self._tools(("get_weather_history", {"location_id": geo["candidates"][0]["id"]}), *data_calls)
        if history is None:
            return self._tools(("get_weather_history", {}), *data_calls)
        if not history.get("ok") or not (last("get_climate_projection") or {}).get("ok"):
            return self._tools(("escalate_to_expert", {"note": "The weather data for this field could not be loaded, "
                                                               "so an expert should look at it."}))

        crops = [c for c in CROP_LABEL if CROP_LABEL[c] in first.split("Checks by code:")[0]]
        official = last("get_official_crop_prices") or {}
        have = set((official.get("prices") or {}) if official.get("ok") else {})
        searched = {inp.get("crop") for n, inp, _ in calls if n == "web_search"}
        disabled = any(not (r or {}).get("ok") for r in results("web_search"))
        approval = last("request_user_approval")
        if approval is None:
            to_search = [c for c in crops if c not in have and c not in searched]
            if to_search and not disabled and len(searched) < 3:
                return self._tools(*[("web_search", {"crop": c, "query": f"{c.replace('_', ' ')} farm-gate price"})
                                     for c in to_search[: 3 - len(searched)]])
            found: dict[str, list] = {}
            for n, inp, r in calls:
                if n == "web_search" and (r or {}).get("ok"):
                    found.setdefault(inp["crop"], []).extend(r.get("findings") or [])
            findings = {}  # the middle web price, with two the lower one (system prompt)
            for crop, fs in found.items():
                if fs:
                    fs = sorted(fs, key=lambda f: f["value_eur_t"])
                    findings[crop] = fs[(len(fs) - 1) // 2]["id"]
            choices = []
            for c in crops:
                if c in have:
                    choices.append({"crop": c, "choice": "official"})
                elif c in findings:
                    choices.append({"crop": c, "choice": "web_search", "finding_id": findings[c]})
                else:
                    choices.append({"crop": c, "choice": "default"})
            return self._tools(("request_user_approval", {"crop_prices": choices}))
        if not approval.get("approved", approval.get("ok", False)):
            if approval.get("approved") is False:
                return self._ask("What would you like to change in the assumptions?")
            return self._tools(("escalate_to_expert", {"note": "The assumptions could not be prepared for approval."}))

        calc = last("calculate_irrigation_roi")
        if last_index("calculate_irrigation_roi") < last_index("request_user_approval"):
            calc = None  # approved again after the last calculation: calculate on the new assumptions
        if calc is None:
            return self._tools(("calculate_irrigation_roi", {"assumptions_id": approval["assumptions_id"]}))
        if not calc.get("ok"):
            return self._tools(("escalate_to_expert", {"note": "The calculator could not run on these assumptions."}))
        revision = any(isinstance(m["content"], list) and any(
            isinstance(b, dict) and b.get("type") == "text" and 'pressed "Change assumptions"' in b.get("text", "")
            for b in m["content"]) for m in messages if m["role"] == "user")
        if revision and len(results("request_user_approval")) == 1:  # ask again, same choices
            choices = next(inp for n, inp, _ in reversed(calls) if n == "request_user_approval")
            return self._tools(("request_user_approval", choices))
        must_escalate = ("Escalation required by code" in first or calc.get("escalation_required")
                         or approval.get("escalation_required"))
        if must_escalate:
            return self._tools(("escalate_to_expert", {"note": "This case needs a specialist before any investment: "
                                                               "see the reasons listed by RainCheck."}))
        seen_text = json.dumps([r for _, _, r in calls], default=str)
        return self._tools(("submit_final_answer", self._final(calc, approval, official, seen_text)))

    @staticmethod
    def _label(key: str) -> str:
        return key.replace("_", "-") if key == "hose_reel" else key.replace("_", " ")

    def _choice_reasons(self, calc: dict) -> list[str]:
        """SYSTEM_CHOICE (the crop is practically always irrigated): systems by cost, no profit."""
        ranked = sorted((k for k, s in calc["systems"].items() if s["suitable_for_field"]),
                        key=lambda k: calc["systems"][k]["historical"]["yearly_cost_eur_per_field_ha"])
        best = calc["best_system_by_field_cost"]
        s, hist = calc["systems"][best], calc["systems"][best]["historical"]
        reasons = [SYSTEM_CHOICE_HEADLINE,
                   f"The {self._label(best)} has the lowest yearly cost per hectare of the field: EUR "
                   f"{hist['yearly_cost_eur_per_field_ha']:,}, with an up-front investment of EUR {s['capex_eur']:,}.",
                   f"It needs about {hist['water_m3_mean']:,} m³ of water in an average year and "
                   f"{hist['water_m3_dry_year']:,} m³ in a dry year, and costs EUR {hist['running_cost_eur_mean']:,} "
                   "a year to run."]
        for other in ranked[1:2]:
            reasons.append(f"Next is the {self._label(other)} at EUR "
                           f"{calc['systems'][other]['historical']['yearly_cost_eur_per_field_ha']:,} per hectare of "
                           "the field a year.")
        pivot = calc["systems"].get("center_pivot")
        if pivot and pivot["suitable_for_field"] and pivot["unwatered_ha"]:
            reasons.append(f"The center pivot waters {pivot['irrigated_ha']:g} of {calc['field_ha']:g} ha; its "
                           f"unwatered corners lose a harvest worth EUR {pivot['historical']['lost_harvest_eur_mean']:,} "
                           "a year.")
        return reasons[:5]

    def _final(self, calc: dict, approval: dict, official: dict, seen_text: str) -> dict:
        if calc.get("system_choice"):
            best, verdict = calc["best_system_by_field_cost"], SYSTEM_CHOICE
            reasons = self._choice_reasons(calc)
            return self._finish(calc, approval, official, seen_text, verdict, best, reasons)
        best = calc["best_system"]  # the agent's view (agent.tools.calc_view)
        s = calc["systems"][best]
        verdict = s["rule_verdict"]
        hist = s["scenarios"]["historical"]
        label = self._label(best)
        names = {"historical": "past weather", "future": "the future climate", "low_price": "lower prices"}
        pays = [names[k] for k, ok in s["npv_positive"].items() if ok]
        fails = [names[k] for k, ok in s["npv_positive"].items() if not ok]
        first = {"YES": f"Yes: irrigation pays off on this field with the {label}.",
                 "MARGINAL": f"Only in some cases: the {label} pays off with past weather, but not with "
                             f"{' or '.join(fails)}.",
                 "NO": "No: irrigation does not pay off on this field."}[verdict]
        reasons = [first, f"The {label} costs EUR {s['capex_eur']:,} to install.",
                   f"Its total profit with past weather is EUR {hist['npv_eur']:,}."]
        if verdict == "YES":
            reasons.append("It still pays off with the future climate and with lower prices.")
        elif verdict == "NO" and not pays:
            reasons.append("It loses money with past weather, the future climate and lower prices.")
        if hist.get("payback_years"):
            reasons.append(f"Payback takes about {hist['payback_years']} years.")
        return self._finish(calc, approval, official, seen_text, verdict, best if verdict != "NO" else None, reasons)

    def _finish(self, calc: dict, approval: dict, official: dict, seen_text: str, verdict: str,
                recommended: str | None, reasons: list[str]) -> dict:
        caveats = list(calc.get("warnings") or [])
        if not official.get("ok"):
            caveats.append("Eurostat prices were unavailable, so a default price was used.")
        caveats.append("System costs and soil water are standard values; an advisor should check them.")
        sources, seen = [], set()
        for row in approval.get("assumptions", []):
            if row.get("url") and row["url"] not in seen:
                seen.add(row["url"])
                sources.append({"title": row["label"], "url": row["url"]})
        for title, url in SOURCE_PAGES.items():  # cite a page only if a tool result gave its URL
            if url in seen_text:
                sources.append({"title": title, "url": url})
        return {"verdict": verdict, "recommended_system": recommended,
                "reasons": reasons[:5], "caveats": caveats[:6], "sources": sources}
