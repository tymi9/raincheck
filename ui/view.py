"""Trace → what the screen shows (plan Block 4). Pure functions, no Streamlit.

Every number here is read from the calculator JSON (`trace["calculator"]`), the
approval rows or the tool results; the agent's text is shown as text only, escaped
with `md_escape` (after `strip_markdown`: markdown the agent writes is removed, not shown
literally). Review 2: the page shows agent text only through the checks the
runtime applies (`question`, `agent_note`, `final_problems`), so even a saved trace
from before the fixes cannot show what the fixed runtime would block, and the step
log never repeats what the model typed (ids, tool names, crops).
"""
from __future__ import annotations

import math
import re
from typing import Any

from core import guardrails
from core import model as calc_model

SYSTEM_NAMES = {"drip": "Drip", "hose_reel": "Hose-reel sprinkler", "center_pivot": "Centre pivot"}
CROP_NAMES = {"maize": "Maize", "potato": "Potato", "sugar_beet": "Sugar beet"}
STATUS_NAMES = {"live_api": "Official data", "web_search": "Web search", "farmer_provided": "Your value",
                "default_sourced": "Default (sourced)", "default_unverified": "Default (not verified)"}
VERDICT_TEXT = {"YES": "Irrigation pays off", "MARGINAL": "Marginal: it pays only in some scenarios",
                "NO": "Irrigation does not pay off", "SYSTEM_CHOICE": calc_model.SYSTEM_CHOICE_HEADLINE}
SCENARIOS = ("historical", "future", "low_price")


def _crop(c: str) -> str:
    return CROP_NAMES.get(c, str(c).replace("_", " "))


# Tools whose errors are written by code or a data service, never echoing the model's input.
_SERVICE_ERRORS = {"get_weather_history", "get_climate_projection", "get_official_crop_prices", "get_energy_price",
                   "web_search"}


def _step_text(call: dict) -> str:
    name, inp, ok = call.get("name"), call.get("input") or {}, call.get("ok")
    summary = call.get("result_summary") if isinstance(call.get("result_summary"), dict) else {}
    if name == "geocode_location":
        return ("Looked up the place name: not found, so you were asked for a map pin"
                if summary.get("found") is False else "Looked up the place name")
    if name == "set_field_details":
        if not ok:
            return "Read your field details from the chat"
        return ("Took your field details from the chat; the place was not found, so you were asked for a map pin"
                if summary.get("found") is False else "Took your field details from the chat and looked up the place")
    if name == "get_weather_history":
        if ok and summary.get("first_year"):
            return f"Loaded the field's weather for {summary['first_year']}–{summary['last_year']} (Open-Meteo ERA5)"
        return "Loaded the field's weather history (Open-Meteo ERA5)"
    if name == "get_climate_projection":
        period = summary.get("future_period") if ok else None
        return f"Loaded climate projections for {period} (CMIP6)" if period else "Loaded climate projections (CMIP6)"
    if name == "get_official_crop_prices":
        missing = summary.get("missing") or []
        extra = f"; no official price for {', '.join(_crop(c).lower() for c in missing)}" if ok and missing else ""
        return "Checked official crop prices (Eurostat)" + extra
    if name == "get_energy_price":
        return "Checked the electricity price (Eurostat)"
    if name == "web_search":
        crop = inp.get("crop")
        return f"Searched the web for a {_crop(crop).lower()} price" if crop in CROP_NAMES else "Searched the web for a price"
    if name == "request_user_approval":
        return "Prepared the assumptions for your approval"
    if name == "calculate_irrigation_roi":
        return "Calculated every irrigation system in every scenario"
    if name == "escalate_to_expert":
        return "Passed the case to an expert"
    if name == "submit_final_answer":
        return "Wrote the answer; code checked it" if ok else "The answer failed the code check; the assistant retried"
    return "Asked for a tool that does not exist"


def step_log(trace: dict) -> list[dict]:
    """One line per tool call: {ok, text, error}."""
    out = []
    for call in trace.get("tool_calls") or []:
        summary = call.get("result_summary") if isinstance(call.get("result_summary"), dict) else {}
        error = None
        if not call.get("ok") or summary.get("ok") is False:
            error = (str(summary.get("error") or "failed")[:200] if call.get("name") in _SERVICE_ERRORS
                     else "refused by code; the assistant was told why")
        out.append({"ok": error is None, "text": _step_text(call), "error": error})
    return out


# ---------------------------------------------------------------- approval

def approval_rows(trace: dict) -> list[dict]:
    """The approval table: proposed rows (or the approved ones, once approved) with flags."""
    approval = trace.get("approval") or {}
    rows = approval.get("final") or approval.get("proposed") or []
    flags = approval.get("flags") or {}
    return [{"id": r["id"], "Assumption": r["label"], "Value": r["value"], "Unit": r["unit"],
             "Status": STATUS_NAMES.get(r["status"], r["status"]), "Source": r["source"], "Link": r.get("url"),
             "Check": flags.get(r["id"], "")} for r in rows]


def edits_from_table(proposed: list[dict], edited: dict[str, Any]) -> dict[str, float]:
    """{id: new value} for the rows whose value changed. `edited` maps id -> value from
    the editor. An empty or non-numeric cell is an error, not a silent default."""
    edits = {}
    for row in proposed:
        rid = row["id"]
        if rid not in edited:
            continue
        value = edited[rid]
        if value is None or (isinstance(value, float) and math.isnan(value)) or value == "":
            raise ValueError(f"{row['label']}: enter a value")
        try:
            value = float(value)
        except (TypeError, ValueError):
            raise ValueError(f"{row['label']}: {value!r} is not a number") from None
        if not math.isclose(value, float(row["value"]), rel_tol=1e-9, abs_tol=1e-12):
            edits[rid] = value
    return edits


# ---------------------------------------------------------------- results

def shown_system(trace: dict) -> str | None:
    """The system the result is about: the agent's recommendation, else the best one."""
    final = trace.get("final") or {}
    calc = trace.get("calculator") or {}
    return final.get("recommended_system") or calc_model.code_best_system(calc)


def headline(trace: dict) -> dict | None:
    """Key numbers for the shown system, straight from the calculator. None when there
    is no calculator result or no suitable system."""
    calc = trace.get("calculator")
    key = shown_system(trace)
    if not calc or key not in (calc.get("systems") or {}):
        return None
    s = calc["systems"][key]
    hist = s["scenarios"]["historical"]
    return {
        "system": key, "system_name": SYSTEM_NAMES.get(key, key), "rule_verdict": s["rule_verdict"],
        "capex_eur": s["capex_eur"], "lifetime_years": s["lifetime_years"],
        "npv_eur": hist["npv_eur"], "payback_years": hist["payback_years"],
        "mean_net_benefit_eur": hist["mean_net_benefit_eur"], "share_years_pays": hist["share_years_pays"],
        "water_m3_mean": hist["water_m3_mean"], "water_m3_dry_year": hist["water_m3_dry_year"],
        "rainfed_yield_t_ha": hist["rainfed_yield_t_ha_mean"], "irrigated_yield_t_ha": hist["irrigated_yield_t_ha_mean"],
        "yield_gain_t_ha": hist["yield_gain_t_ha_mean"], "yield_gain_pct": hist["yield_gain_pct_mean"],
        "irrigated_ha": s["irrigated_ha"], "coverage": s["coverage"],
        "first_year": hist["first_year"], "last_year": hist["last_year"],
        # system choice (2026-12-03); absent in runs saved before it
        "field_ha": (calc.get("inputs") or {}).get("ha"), "unwatered_ha": s.get("unwatered_ha"),
        "running_cost_eur": hist.get("running_cost_eur_mean"), "lost_harvest_eur": hist.get("lost_harvest_eur_mean"),
        "yearly_cost_eur_per_field_ha": hist.get("yearly_cost_eur_per_field_ha"),
    }


def waters_text(irrigated_ha: float, field_ha: float, coverage: float) -> str:
    """'23.4 of 30 ha (78%)': how much of the field a system waters."""
    return f"{irrigated_ha:g} of {field_ha:g} ha ({coverage:.0%})"


def system_choice_table(calc: dict) -> list[dict]:
    """Where the crop is practically always irrigated: the systems by what they cost a year per
    hectare of the whole field (capital, running cost, harvest lost on unwatered area), cheapest
    first. No profit here: it is an upper estimate, in the advisor details."""
    ha = calc["inputs"]["ha"]
    rows = []
    for key, s in sorted(calc["systems"].items(),
                         key=lambda kv: kv[1]["scenarios"]["historical"]["yearly_cost_eur_per_field_ha"]):
        h = s["scenarios"]["historical"]
        rows.append({"System": SYSTEM_NAMES.get(key, key), "Up-front investment (EUR)": s["capex_eur"],
                     "Waters": waters_text(s["irrigated_ha"], ha, s["coverage"]),
                     "Water per year (m³)": h["water_m3_mean"], "Water in a dry year (m³)": h["water_m3_dry_year"],
                     "Running cost per year (EUR)": h["running_cost_eur_mean"],
                     "Harvest lost on unwatered area per year (EUR)": h["lost_harvest_eur_mean"],
                     "Capital cost per year (EUR)": s["annual_capital_charge_eur"],
                     "Yearly cost per ha of field (EUR)": h["yearly_cost_eur_per_field_ha"],
                     "Fits the field": "yes" if s["suitable_for_field"] else (s.get("suitability_note") or "no")})
    return rows


def upper_estimate_note(calc: dict, system: str) -> str:
    """Why the profit is only an upper estimate, with the calculator's yields."""
    hist = calc["systems"][system]["scenarios"]["historical"]
    crops = " and ".join(_crop(c).lower() for c in dict.fromkeys(calc["inputs"]["rotation"]))
    return (f"These profits compare irrigation with growing {crops} without water, which almost nobody does in "
            f"this climate: the model gives {hist['rainfed_yield_t_ha_mean']:g} t/ha without water against "
            f"{hist['irrigated_yield_t_ha_mean']:g} t/ha with it. The real gain depends on what the field would "
            "grow otherwise, so read them as an upper estimate.")


def eur(x: float | None) -> str:
    if x is None:
        return "–"
    return f"EUR {x:,.0f}".replace("EUR -", "EUR −")


def payback_text(x: float | None, lifetime: int | None = None) -> str:
    if x is None:
        return "never"
    if lifetime is not None and x > lifetime:
        return f"not within its {lifetime}-year life"
    return f"{x:g} years"


def scenario_names(calc: dict) -> dict[str, str]:
    any_system = next(iter(calc["systems"].values()))
    sc = any_system["scenarios"]
    drop = calc.get("inputs", {}).get("low_price_drop_pct")
    return {
        "historical": f"Historical climate ({sc['historical']['first_year']}–{sc['historical']['last_year']})",
        "future": f"Future climate ({sc['future']['first_year']}–{sc['future']['last_year']})",
        "low_price": f"Crop prices {drop:g}% lower" if drop is not None else "Lower crop prices",
    }


SHORT_SCENARIO = {"historical": "historical climate", "future": "future climate", "low_price": "lower prices"}


def scenario_table(calc: dict) -> list[dict]:
    """Short column names; the page explains the scenarios (`scenario_names`) above it."""
    rows = []
    for key, s in calc["systems"].items():
        sc = s["scenarios"]
        rows.append({"System": SYSTEM_NAMES.get(key, key), "Up-front cost (EUR)": s["capex_eur"],
                     **{f"NPV, {SHORT_SCENARIO[n]} (EUR)": sc[n]["npv_eur"] for n in SCENARIOS},
                     "Payback (years)": sc["historical"]["payback_years"],
                     "Life (years)": s["lifetime_years"], "Verdict": s["rule_verdict"],
                     "Fits the field": "yes" if s["suitable_for_field"] else (s.get("suitability_note") or "no")})
    return rows


def per_crop_table(calc: dict, system: str) -> list[dict]:
    """Which crops carry the benefit; empty for a single crop."""
    if len(calc.get("inputs", {}).get("rotation") or []) < 2 or system not in calc["systems"]:
        return []
    per_crop = calc["systems"][system]["scenarios"]["historical"].get("per_crop") or {}
    return [{"Crop": _crop(c), "Seasons": v["n_seasons"], "Mean net benefit per season (EUR)": v["mean_net_benefit_eur"],
             "Share of total benefit": None if v["share_of_total_benefit"] is None else v["share_of_total_benefit"],
             "Yield gain (t/ha)": v["yield_gain_t_ha_mean"]}
            for c, v in per_crop.items()]


# ---------------------------------------------------------------- sources and untrusted text

def known_urls(trace: dict) -> set[str]:
    """URLs that came from code or checked data (`core.guardrails.known_urls`): approval
    rows, tool results and usable search findings. Model-written URLs not in it are not linked."""
    return guardrails.known_urls(trace)


def sources(trace: dict) -> list[dict]:
    """Sources of the final answer: {title, url or None, linked}. De-duplicated by URL."""
    known = known_urls(trace)
    out, seen = [], set()
    for src in (trace.get("final") or {}).get("sources") or []:
        url = src.get("url")
        key = url or src.get("title")
        if key in seen:
            continue
        seen.add(key)
        out.append({"title": src.get("title") or url, "url": url, "linked": bool(url and url in known)})
    return out


_MD_SPECIAL = re.compile(r"([\\`*_{}\[\]()#+\-.!|<>$~:])")


def md_escape(text: Any) -> str:
    """Show untrusted or model text literally in st.markdown: no images (which would
    load outside URLs), links, maths, colour directives or headings."""
    s = _MD_SPECIAL.sub(r"\\\1", str(text or ""))
    return s.replace("\n", "  \n")


_MD_STRIP = (
    (re.compile(r"!\[([^\]]*)\]\([^)]*\)"), r"\1"),                       # image: its alt text, nothing loads
    (re.compile(r"\[([^\]]+)\]\([^)]*\)"), r"\1"),                        # link: its text, no URL
    (re.compile(r"`([^`]*)`"), r"\1"),                                       # inline code
    (re.compile(r"(\*\*\*|___)(?=\S)(.+?)(?<=\S)\1"), r"\2"),                 # bold italic
    (re.compile(r"(\*\*|__)(?=\S)(.+?)(?<=\S)\1"), r"\2"),                     # bold
    (re.compile(r"(?<![\w*])\*(?=\S)(.+?)(?<=\S)\*(?![\w*])"), r"\1"),           # italic *x*
    (re.compile(r"(?<![\w_])_(?=\S)(.+?)(?<=\S)_(?![\w_])"), r"\1"),              # italic _x_ (not snake_case)
    (re.compile(r"^[ \t]{0,3}#{1,6}[ \t]+", re.M), ""),                         # heading marks
    (re.compile(r"^([ \t]*)[-*+][ \t]+", re.M), r"\1• "),                         # bullets
    (re.compile(r"\*\*|__"), ""),                                             # unbalanced bold marks
)


def strip_markdown(text: Any) -> str:
    """Markdown the agent wrote (real use 2026-12-03: "**" showed literally once escaped):
    emphasis, code, headings and links become plain text, bullets become "•"."""
    s = str(text or "")
    for pattern, repl in _MD_STRIP:
        s = pattern.sub(repl, s)
    return s


def agent_markdown(text: Any) -> str:
    """Agent text for st.markdown: markdown stripped, then escaped (`md_escape`) for safety."""
    return md_escape(strip_markdown(text))


def question(trace: dict) -> str | None:
    """The agent's last message to the farmer, if it passes the check the runtime
    applies before showing it (`guardrails.check_message`); None otherwise."""
    msgs = trace.get("messages_to_user") or []
    if not msgs:
        return None
    return msgs[-1] if not guardrails.check_message(msgs[-1], guardrails.grounding_sources(trace)) else None


def agent_note(trace: dict) -> str | None:
    """The escalation note, if it passes `guardrails.check_note`; None otherwise."""
    note = (trace.get("escalation") or {}).get("agent_note")
    if not note:
        return None
    return note if not guardrails.check_note(note, guardrails.grounding_sources(trace)) else None


def final_problems(trace: dict) -> list[str]:
    """What the runtime's final-answer check says about this answer today ([] = show it)."""
    _, problems = guardrails.check_consistency(trace.get("final"), trace.get("calculator"),
                                               guardrails.grounding_sources(trace))
    return problems


def place_candidates(trace: dict) -> list[dict]:
    """Candidates of the last place-name lookup (the form's place name or a place written in
    the chat, one lookup for both), for 'which place do you mean?' buttons."""
    for call in reversed(trace.get("tool_calls") or []):
        if call.get("name") in ("geocode_location", "set_field_details") and call.get("ok"):
            return list((call.get("result_summary") or {}).get("candidates") or [])
    return []


GENERIC_ERROR = "The analysis stopped before it finished. Please start a new analysis."
_LEGACY_ERRORS = (("turn limit", "turn_limit"), ("budget cap", "budget"), ("model call failed", "model_call"),
                  ("max_tokens", "too_long"))


def error_text(trace: dict) -> str:
    """What the farmer reads when a run stopped: the plain message the loop wrote, or for a
    saved trace from before (real use 2026-12-03) one chosen from the technical cause."""
    if trace.get("error_message"):
        return trace["error_message"]
    from agent.loop import PLAIN_ERRORS  # the loop owns the texts; imported late (ui must load without it)
    error = str(trace.get("error") or "")
    return next((PLAIN_ERRORS[kind] for needle, kind in _LEGACY_ERRORS if needle in error), GENERIC_ERROR)
