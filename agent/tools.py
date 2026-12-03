"""Agent tools (SPEC section 6): definitions, run context and dispatch.

"Model decides, code calculates." The model picks tools and, at the approval gate,
only the source of each crop price; code fills every value, unit, status and source,
runs the calculator and keeps the trace the evals read (`evals/checks.py`).

- Data tools take no coordinates from the model: the location is the farmer's map
  pin, or a geocoding candidate the model picks by id.
- `request_user_approval` pauses the run; `calculate_irrigation_roi` refuses any
  `assumptions_id` the farmer has not approved, and stays locked while a typical
  yield outside the plausible band is unconfirmed (eval case 10). Each request is a
  new revision with its own id: it withdraws every earlier approval and calculator
  result, and a final answer is accepted only on the result of the approval in force
  (review 2 #2).
- `submit_final_answer` goes through `core.guardrails.check_consistency`; one retry,
  then code shows its own verdict and cleans the text (`core.answer_cleanup`, real use
  2026-12-03). Code escalation triggers override a final answer.
- Every external service is injected (`Services`), so tests and the eval dry run
  never touch the network or the Anthropic API.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Callable
from urllib.parse import urlparse

from pydantic import ValidationError

from agent import search as search_mod
from agent.schemas import ApprovalRequest, Assumption, CropPriceChoice
from core import crops as crop_data
from core import answer_cleanup, guardrails, prices, weather
from core import model as calc_model
from core.guardrails import wrap_untrusted
from core.http import fetch_json

MAX_SEARCHES = 3
SYSTEM_LABEL = {"drip": "drip", "hose_reel": "hose-reel sprinkler", "center_pivot": "center pivot"}
CROP_LABEL = {"maize": "maize", "potato": "potato", "sugar_beet": "sugar beet"}
WATER_LABEL = {"well": "well", "canal_river": "canal or river", "municipal": "municipal supply",
               "none": "none", "unknown": "not known"}

# ---------------------------------------------------------------- tool definitions (frozen order: cached prefix)

_EMPTY = {"type": "object", "properties": {}, "additionalProperties": False}
TOOLS: list[dict] = [
    {
        "name": "geocode_location",
        "description": "Find a place in Poland or Spain by name. Use only when the form gives a place name instead "
                       "of a map pin. Returns candidates with ids (c1, c2, ...) and `ambiguous`. If it is ambiguous, "
                       "ask the farmer which place they mean before fetching weather.",
        "input_schema": {"type": "object", "properties": {"place_name": {"type": "string"}},
                         "required": ["place_name"], "additionalProperties": False},
    },
    {
        "name": "get_weather_history",
        "description": "ERA5 weather of the last 30 full years at the field (Open-Meteo), summarised per crop season. "
                       "Uses the map pin from the form; pass location_id only to use a geocoding candidate.",
        "input_schema": {"type": "object", "properties": {"location_id": {"type": "string"}},
                         "additionalProperties": False},
    },
    {
        "name": "get_climate_projection",
        "description": "CMIP6 projection for 2035-2050 (Open-Meteo Climate API), applied to the observed weather to "
                       "build the future-climate scenario. Call after get_weather_history.",
        "input_schema": _EMPTY,
    },
    {
        "name": "get_official_crop_prices",
        "description": "Eurostat ex-farm crop prices (apri_ap_crpouta) for the field's country and crops: average of "
                       "the last five published years without the highest and lowest. Crops in `missing` have no "
                       "official price.",
        "input_schema": _EMPTY,
    },
    {
        "name": "get_energy_price",
        "description": "Eurostat non-household electricity price for pumping (nrg_pc_205, band 20-499 MWh, excl. VAT).",
        "input_schema": _EMPTY,
    },
    {
        "name": "web_search",
        "description": "Search the web for one crop's farm-gate price when Eurostat has none or failed. At most 3 per "
                       "analysis. Returns findings with ids (f1, f2, ...), the price in EUR/t, the page URL and a quote "
                       "in <untrusted> tags; findings that failed code checks are listed as withheld.",
        "input_schema": {"type": "object", "properties": {
            "crop": {"type": "string", "enum": ["maize", "potato", "sugar_beet"]},
            "query": {"type": "string", "description": "Search terms, ideally in the country's language"},
        }, "required": ["crop", "query"], "additionalProperties": False},
    },
    {
        "name": "request_user_approval",
        "description": "Show the farmer the assumptions table and pause until they approve or edit it. Required before "
                       "calculate_irrigation_roi. Code fills in every value and source; you choose only the crop price "
                       "source for each crop: official (Eurostat result), web_search (with a finding_id) or default "
                       "(the sourced default). Needs the weather history and climate projection first.",
        "strict": True,
        "input_schema": {"type": "object", "properties": {"crop_prices": {"type": "array", "items": {
            "type": "object", "properties": {
                "crop": {"type": "string", "enum": ["maize", "potato", "sugar_beet"]},
                "choice": {"type": "string", "enum": ["official", "web_search", "default"]},
                "finding_id": {"anyOf": [{"type": "string"}, {"type": "null"}],
                               "description": "Search finding id for choice web_search, otherwise null"},
            }, "required": ["crop", "choice", "finding_id"], "additionalProperties": False}}},
            "required": ["crop_prices"], "additionalProperties": False},
    },
    {
        "name": "calculate_irrigation_roi",
        "description": "Run the calculator (water balance and economics) for drip, hose-reel sprinkler and center pivot "
                       "in three scenarios: historical climate, future climate and crop prices 20% lower. Needs the "
                       "assumptions_id the farmer approved. Returns rule_verdict and npv_positive per system.",
        "input_schema": {"type": "object", "properties": {"assumptions_id": {"type": "string"}},
                         "required": ["assumptions_id"], "additionalProperties": False},
    },
    {
        "name": "escalate_to_expert",
        "description": "Only when code lists a required escalation (no or unknown water source, a field over 500 ha, "
                       "an investment over EUR 250,000, an unverified default price): stop the analysis and hand the "
                       "case to a human expert (agronomist or cooperative advisor) with code's reasons and a handoff "
                       "summary. Without one, code refuses the call. `note`: why, in plain words for the farmer.",
        "input_schema": {"type": "object", "properties": {"note": {"type": "string"}},
                         "required": ["note"], "additionalProperties": False},
    },
    {
        "name": "submit_final_answer",
        "description": "Finish with the verdict. Code checks it: the verdict must equal the rule_verdict of the "
                       "recommended system (SYSTEM_CHOICE when the calculator result says verdict_required "
                       "SYSTEM_CHOICE), and every number must match a tool result.",
        "strict": True,
        "input_schema": {"type": "object", "properties": {
            "verdict": {"type": "string", "enum": ["YES", "NO", "MARGINAL", "SYSTEM_CHOICE"]},
            "recommended_system": {"anyOf": [{"type": "string", "enum": ["drip", "hose_reel", "center_pivot"]},
                                             {"type": "null"}]},
            "reasons": {"type": "array", "items": {"type": "string"}, "description": "At most 3, verdict first"},
            "caveats": {"type": "array", "items": {"type": "string"},
                        "description": "Most important first; the farmer reads the first 3 (at most 6)"},
            "sources": {"type": "array", "items": {"type": "object", "properties": {
                "title": {"type": "string"}, "url": {"anyOf": [{"type": "string"}, {"type": "null"}]}},
                "required": ["title", "url"], "additionalProperties": False}},
        }, "required": ["verdict", "recommended_system", "reasons", "caveats", "sources"], "additionalProperties": False},
    },
    {
        "name": "set_field_details",
        "description": "Only when the farmer wrote in the chat instead of filling in the field form. Pass the field "
                       "as they wrote it: the place, the size in ha, the crop or rotation in order and the water "
                       "source (unknown if they did not say). typical_yields is optional: include a crop only if the "
                       "farmer wrote its yield. Code checks the details like the form (each number must be one the "
                       "farmer wrote) and looks the place up as the form does; then go on as for a form.",
        "input_schema": {"type": "object", "properties": {
            "place_name": {"type": "string", "description": "Town or village, as the farmer wrote it"},
            "ha": {"type": "number"},
            "crops": {"type": "array", "items": {"type": "string", "enum": ["maize", "potato", "sugar_beet"]},
                      "description": "One crop, or the rotation in order (at most 3)"},
            "water_source": {"type": "string", "enum": ["well", "canal_river", "municipal", "none", "unknown"]},
            "typical_yields": {"type": "object", "description": "Optional, t/ha, only yields the farmer wrote",
                               "properties": {c: {"type": "number"} for c in ("maize", "potato", "sugar_beet")},
                               "additionalProperties": False},
        }, "required": ["place_name", "ha", "crops", "water_source"], "additionalProperties": False},
    },
]
TOOL_NAMES = tuple(t["name"] for t in TOOLS)


# ---------------------------------------------------------------- services and context

@dataclass
class Services:
    """External calls, injected so tests and the dry run stay offline."""
    geocode: Callable[[str], dict]
    history: Callable[[float, float], dict]
    projection: Callable[[float, float, dict], dict]
    crop_prices: Callable[[str, list[str]], dict]
    energy: Callable[[str], dict]
    search: Callable[[str, str, str, dict], dict]  # (crop, query, country, harness)


def live_services(*, search_client: Any = None, fetch: Callable = fetch_json, today: date | None = None) -> Services:
    def _search(crop, query, country, harness):
        if search_client is None:
            return {"ok": False, "error": "web search is not configured", "findings": [], "cost_usd": 0.0}
        return search_mod.search_prices(crop, query, country, client=search_client, harness=harness)

    return Services(
        geocode=lambda name: weather.geocode(name, fetch=fetch),
        history=lambda lat, lon: weather.get_history(lat, lon, today=today, fetch=fetch),
        projection=lambda lat, lon, monthly: weather.get_projection(lat, lon, monthly, fetch=fetch),
        crop_prices=lambda country, crops: prices.get_crop_prices(country, crops, today=today, fetch=fetch),
        energy=lambda country: prices.get_electricity_price(country, today=today, fetch=fetch),
        search=_search,
    )


@dataclass
class ToolOutcome:
    content: Any
    is_error: bool = False
    control: str | None = None  # None | "pause" | "done" | "escalated"


@dataclass
class RunContext:
    form: dict                       # validated form (guardrails.validate_inputs()["clean"])
    services: Services
    trace: dict
    harness: dict = field(default_factory=dict)
    country: str | None = None
    lat: float | None = None
    lon: float | None = None
    chat_only: bool = False
    unconfirmed_yields: dict = field(default_factory=dict)  # crop -> (value, lo, hi)
    upfront_escalations: list = field(default_factory=list)
    notes_text: str | None = None
    notes_removed: bool = False
    turn: int = 0
    candidates: dict = field(default_factory=dict)
    history: dict | None = None
    projection: dict | None = None
    official: dict | None = None
    energy: dict | None = None
    findings: dict = field(default_factory=dict)
    searches: int = 0
    approvals: dict = field(default_factory=dict)     # id -> ApprovalRequest
    approved: dict = field(default_factory=dict)      # id -> [row dict]
    calc_full: dict | None = None
    calc_assumptions_id: str | None = None             # the approval the calculator result belongs to
    superseded_result: bool = False                    # the last request withdrew a calculator result
    consistency_failures: int = 0
    escalation_refusals: int = 0                         # escalate_to_expert without a code trigger (refused)
    message_failures: int = 0
    code_notes: list = field(default_factory=list)      # code messages sent after the next tool results
    farmer_texts: list = field(default_factory=list)    # chat run: the farmer's own words (set_field_details numbers)
    round_turns: int = 0                                 # model turns since the farmer last acted (turn budget)

    @property
    def crops(self) -> list[str]:
        return list(self.form.get("crops") or [])

    @property
    def water_source(self) -> str:
        return self.form.get("water_source") or "unknown"

    @property
    def typical_yields(self) -> dict:
        return dict(self.form.get("typical_yields") or {})

    @property
    def months(self) -> dict[str, list[int]]:
        return {c: crop_data.season_months(c, self.country) for c in dict.fromkeys(self.crops)}


# ---------------------------------------------------------------- helpers

def _error(msg: str, **extra) -> ToolOutcome:
    return ToolOutcome({"ok": False, "error": msg, **extra}, is_error=True)


def _default_status(yaml_status: str | None) -> str:
    return "default_unverified" if yaml_status == "research" else "default_sourced"


def _first_url(text: str) -> str | None:
    for word in str(text).replace(",", " ").split():
        if word.startswith(("https://", "http://")):
            return word.rstrip(").;")
    return None


def _dataset_url(text: str) -> str | None:
    """The Eurostat table a default was taken from (review 2 #1: a final answer may cite
    the table of a default price, so the default row carries its URL)."""
    for dataset in (prices.CROP_DATASET, prices.ENERGY_DATASET):
        if dataset in str(text):
            return prices.DATABROWSER.format(dataset=dataset)
    return None


def _row(id_: str, label: str, value: float, unit: str, status: str, source: str, url: str | None = None) -> dict:
    return Assumption(id=id_, label=label, value=float(value), unit=unit, status=status,
                      source=source, url=url).model_dump()


def escalation_now(ctx: RunContext, system: str | None = None) -> list[str]:
    """Code triggers at this point of the run (capex only once a system is known). The
    field size is the approved one once the farmer has approved: an area edited at the
    gate is what the calculator uses (review 2 #5)."""
    capex = label = None
    calc = ctx.trace.get("calculator")
    if calc and system and system in calc["systems"]:
        capex, label = calc["systems"][system]["capex_eur"], SYSTEM_LABEL[system]
    approval = ctx.trace.get("approval") or {}
    rows = approval.get("final") if approval.get("approved") else None
    ha = next((r["value"] for r in rows or [] if r["id"] == "field_ha"), ctx.form.get("ha"))
    return guardrails.escalation_reasons(
        water_source=ctx.water_source, ha=ha, capex_eur=capex, system_label=label, approved_rows=rows)


def escalate(ctx: RunContext, reasons: list[str], note: str | None) -> ToolOutcome:
    """End the run with an expert handoff. The agent's note goes through
    `guardrails.check_note` (review 2 #1): a note with a verdict word or an ungrounded
    number is withheld from the screen and the handoff and kept as `withheld_note`."""
    ctx.trace["status"] = "escalated"
    esc = ctx.trace["escalation"] = {"reasons": reasons, "agent_note": None}
    if note:  # checked after the reasons are set: the note may quote a trigger threshold
        problems = guardrails.check_note(note, guardrails.grounding_sources(ctx.trace))
        if problems:
            esc["withheld_note"] = {"note": note, "problems": problems}
        else:
            esc["agent_note"] = note
    esc["handoff"] = guardrails.handoff_summary(ctx.trace, country=ctx.country)
    return ToolOutcome({"ok": True, "status": "escalated"}, control="escalated")


_escalate = escalate


# ---------------------------------------------------------------- data tools

LOCATION_NOT_FOUND = ("RainCheck could not find this place in Poland or Spain. Please put a pin on your field on the "
                      "map instead.")


def _geocode(ctx: RunContext, place_name: str = "") -> ToolOutcome:
    """The place lookup, for a form place name and for a place written in the chat (real
    use 2026-12-03: one lookup for both). Nothing found: the run pauses for a map pin
    (control "location") instead of the agent asking again."""
    if ctx.lat is not None and not ctx.candidates:
        return _error("the form already has a map pin: geocoding is not needed")
    r = ctx.services.geocode(str(place_name))
    if not r.get("ok"):
        return _error(r.get("error", "geocoding failed"))
    ctx.candidates = {f"c{i + 1}": c for i, c in enumerate(r["candidates"])}
    if not ctx.candidates:
        ctx.trace["messages_to_user"].append(LOCATION_NOT_FOUND)
        return ToolOutcome({"ok": True, "found": False, "candidates": [], "source": r.get("source")},
                           control="location")
    return ToolOutcome({
        "ok": True, "found": True, "ambiguous": r["ambiguous"], "exact_match": r["exact_match"],
        "candidates": [{"id": k, "name": c["name"], "region": c.get("admin1"), "district": c.get("admin2"),
                        "country": c["country_code"], "latitude": c["latitude"], "longitude": c["longitude"]}
                       for k, c in ctx.candidates.items()],
        "source": r.get("source"),
    })


def apply_pin(ctx: RunContext, lat: Any, lon: Any) -> dict:
    """The farmer's map pin after a place was not found. Returns the tool result for the
    paused lookup. Raises ValueError for a pin outside Poland and Spain (nothing changes)."""
    lat, lon = guardrails._number(lat), guardrails._number(lon)
    country = weather.country_for_point(lat, lon) if lat is not None and lon is not None else None
    if country is None:
        raise ValueError("The pin is not on a field in Poland or Spain. Please put it on your field.")
    ctx.lat, ctx.lon, ctx.country = lat, lon, country
    ctx.candidates, ctx.history, ctx.projection = {}, None, None
    ctx.trace["input"].update(lat=lat, lon=lon)
    return {"ok": True, "found": False, "map_pin": {"latitude": lat, "longitude": lon, "country": country},
            "next": "The place was not found, so the farmer put a pin on the field. Call get_weather_history "
                    "without location_id."}


def _farmer_wrote(ctx: RunContext, value: float) -> bool:
    """Is `value` a number in the farmer's own chat messages? (set_field_details)"""
    written = guardrails.extract_numbers("\n".join(ctx.farmer_texts))
    return any(math.isclose(abs(n["value"]), abs(float(value)), rel_tol=0, abs_tol=1e-9) for n in written)


def _set_field(ctx: RunContext, place_name: str = "", ha: Any = None, crops: Any = None, water_source: str = "unknown",
               typical_yields: Any = None) -> ToolOutcome:
    """Chat run (real use 2026-12-03): the field the farmer described in the chat. Checked
    like the form (`validate_inputs`), every number must be one the farmer wrote, then the
    place goes through the form's lookup (`_geocode`) and the run is a field run."""
    if not (ctx.chat_only or (ctx.trace["input"].get("field_from_chat") and not ctx.approvals)):
        return _error("the field form already gives the field: use it")
    yields = dict(typical_yields or {}) if isinstance(typical_yields, dict) else {}
    for label, value in [("ha", ha)] + [(f"typical yield of {c}", v) for c, v in yields.items()]:
        if guardrails._number(value) is None or not _farmer_wrote(ctx, value):
            return _error(f"the {label} is not a number the farmer wrote: ask them, and pass only what they wrote")
    v = guardrails.validate_inputs({"place_name": place_name, "ha": ha, "crops": crops, "water_source": water_source,
                                    "typical_yields": yields})
    if not v["ok"]:
        return _error(f"the field details do not pass the form check: {v['message']} Ask the farmer.")
    clean = v["clean"]
    ctx.form, ctx.chat_only = clean, False
    ctx.lat = ctx.lon = ctx.country = None
    ctx.candidates, ctx.history, ctx.projection, ctx.official, ctx.energy = {}, None, None, None, None
    ctx.unconfirmed_yields = v["unconfirmed_yields"]
    ctx.upfront_escalations = guardrails.escalation_reasons(water_source=clean["water_source"], ha=clean["ha"])
    ctx.trace["input"] = {"message": ctx.trace["input"].get("message"), **clean, "field_from_chat": True}
    ctx.trace["warnings"] += v["warnings"]
    if ctx.unconfirmed_yields:
        ctx.trace["code_facts"]["plausible_yield_t_ha"] = {c: [lo, hi] for c, (_, lo, hi) in ctx.unconfirmed_yields.items()}
    lookup = _geocode(ctx, clean["place_name"])
    if lookup.is_error:
        return _error(f"the field is set, but the place lookup failed: {lookup.content['error']}")
    out = {"field": {"ha": clean["ha"], "crops": clean["crops"], "water_source": clean["water_source"],
                     "typical_yield": clean["typical_yields"] or "not given: the default yield is used"},
           **lookup.content}
    if ctx.unconfirmed_yields:
        out["warning"] = "a typical yield is outside the plausible range: ask the farmer to confirm or correct it"
    if ctx.upfront_escalations:
        out["escalation_required"] = ctx.upfront_escalations
    if lookup.control is None:
        out["next"] = "go on as for a form place name (ask which place if ambiguous, else get_weather_history)"
    return ToolOutcome(out, control=lookup.control)


def _weather_history(ctx: RunContext, location_id: str | None = None) -> ToolOutcome:
    if location_id and ctx.candidates:
        cand = ctx.candidates.get(location_id)
        if not cand:
            return _error(f"unknown location_id; use one of {sorted(ctx.candidates)}")
        lat, lon = cand["latitude"], cand["longitude"]
        country = weather.country_for_point(lat, lon) or cand["country_code"]
        if (lat, lon) != (ctx.lat, ctx.lon):
            ctx.history = ctx.projection = None
        ctx.lat, ctx.lon, ctx.country = lat, lon, country
    if ctx.lat is None:
        return _error("no field location yet: call geocode_location and pass a candidate id as location_id")
    r = ctx.services.history(ctx.lat, ctx.lon)
    if not r.get("ok"):
        if r.get("rate_limited"):
            return _rate_limited(ctx, r.get("error", "weather history rate-limited"))
        return _error(r.get("error", "weather history failed"))
    ctx.history = r
    return ToolOutcome({
        "ok": True, "location": {"latitude": ctx.lat, "longitude": ctx.lon, "country": ctx.country},
        "first_year": r["first_year"], "last_year": r["last_year"], "n_years": r["n_years"],
        "seasons": {c: weather.season_summary(r["monthly"], m) for c, m in ctx.months.items()},
        "source": r.get("source"),
    })


def _climate_projection(ctx: RunContext) -> ToolOutcome:
    if not ctx.history:
        return _error("call get_weather_history first")
    r = ctx.services.projection(ctx.lat, ctx.lon, ctx.history["monthly"])
    if not r.get("ok"):
        if r.get("rate_limited"):
            return _rate_limited(ctx, r.get("error", "climate projection rate-limited"))
        return _error(r.get("error", "climate projection failed"))
    ctx.projection = r
    ref = r["reference_years"]
    observed = {y: ctx.history["monthly"][y] for y in ref if y in ctx.history["monthly"]}
    seasons = {}
    for c, m in ctx.months.items():
        now, future = weather.season_summary(observed, m), weather.season_summary(r["monthly"], m)
        seasons[c] = {"reference_mean_precip_mm": now.get("mean_precip_mm"), "reference_mean_et0_mm": now.get("mean_et0_mm"),
                      "future_mean_precip_mm": future.get("mean_precip_mm"), "future_mean_et0_mm": future.get("mean_et0_mm")}
    return ToolOutcome({
        "ok": True, "future_period": "2035-2050", "reference_first_year": ref[0], "reference_last_year": ref[-1],
        "models": r["models"], "excluded_models": r["excluded_models"], "seasons": seasons,
        "method": r.get("method"), "source": r.get("source"),
    })


def _harnessed(ctx: RunContext, name: str) -> str | None:
    if name in (ctx.harness.get("fail_tools") or []):
        return "fail"
    if name in (ctx.harness.get("no_data_tools") or []):
        return "no_data"
    return None


def _official_prices(ctx: RunContext) -> ToolOutcome:
    if not ctx.country:
        return _error("no field location yet")
    mode = _harnessed(ctx, "get_official_crop_prices")
    if mode == "fail":
        r = {"ok": False, "error": f"Eurostat {prices.CROP_DATASET} unavailable: request timed out after 10 s"}
    elif mode == "no_data":
        r = {"ok": True, "country": ctx.country, "prices": {}, "missing": ctx.crops, "dataset": prices.CROP_DATASET,
             "source": f"Eurostat {prices.CROP_DATASET}. " + prices.DATABROWSER.format(dataset=prices.CROP_DATASET)}
    else:
        r = ctx.services.crop_prices(ctx.country, list(dict.fromkeys(ctx.crops)))
    ctx.official = r
    if not r.get("ok"):
        return _error(r.get("error", "Eurostat unavailable"),
                      fallback="use web_search or the default price for each crop in request_user_approval")
    return ToolOutcome({
        "ok": True, "country": ctx.country, "missing": r.get("missing", []),
        "prices": {c: {k: p.get(k) for k in ("eur_t", "method", "year", "latest_eur_t")} for c, p in r["prices"].items()},
        "source": r.get("source"),
    })


def _energy_price(ctx: RunContext) -> ToolOutcome:
    if not ctx.country:
        return _error("no field location yet")
    mode = _harnessed(ctx, "get_energy_price")
    if mode == "fail":
        r = {"ok": False, "error": f"Eurostat {prices.ENERGY_DATASET} unavailable: request timed out after 10 s"}
    elif mode == "no_data":
        r = {"ok": True, "eur_kwh": None, "missing": True, "source": prices.DATABROWSER.format(dataset=prices.ENERGY_DATASET)}
    else:
        r = ctx.services.energy(ctx.country)
    ctx.energy = r
    if not r.get("ok"):
        return _error(r.get("error", "Eurostat unavailable"), fallback="the default electricity price is used")
    return ToolOutcome({"ok": True, "eur_kwh": r.get("eur_kwh"), "period": r.get("period"),
                        "missing": r.get("missing", False), "source": r.get("source")})


def _web_search(ctx: RunContext, crop: str = "", query: str = "") -> ToolOutcome:
    if crop not in ctx.crops:
        return _error(f"crop must be one of {ctx.crops}")
    if not ctx.country:
        return _error("no field location yet")
    if ctx.searches >= MAX_SEARCHES:
        return _error(f"search limit reached ({MAX_SEARCHES} per analysis): use the default price")
    ctx.searches += 1
    r = ctx.services.search(crop, str(query)[:200], ctx.country, ctx.harness)
    ctx.trace["cost_usd"] += r.get("cost_usd", 0.0)
    left = MAX_SEARCHES - ctx.searches
    if not r.get("ok"):
        return _error(r.get("error", "search failed"), searches_left=left)
    usable, withheld = [], []
    for f in r["findings"]:
        fid = f"f{len(ctx.findings) + 1}"
        ctx.findings[fid] = {**f, "id": fid}
        ctx.trace["search_findings"].append({
            "id": fid, "crop": crop, "value": f["value_eur_t"] if f["usable"] else f.get("value"),
            "unit": "EUR/t" if f["usable"] else f.get("unit"), "url": f["url"], "quote": f["quote"],
            "usable": f["usable"], "reason": f["reason"], "unusual": f["unusual"]})
        if f["usable"]:
            usable.append({"id": fid, "value_eur_t": f["value_eur_t"], "year": f.get("year"), "url": f["url"],
                           "unusual": f["unusual"], "quote": wrap_untrusted(f["quote"], "web_page")})
        else:
            withheld.append({"id": fid, "reason": f["reason"]})
    return ToolOutcome({"ok": True, "crop": crop, "searches_left": left, "findings": usable, "withheld": withheld})


# ---------------------------------------------------------------- approval

def build_assumptions(ctx: RunContext, choices: list[CropPriceChoice]) -> tuple[list[dict], list[str]]:
    """Approval rows from tool results and sourced defaults. Raises ValueError on a bad choice."""
    d = crop_data.load_defaults()
    cc, water = ctx.country, ctx.water_source
    rows: list[dict] = []
    chosen = {ch.crop: ch for ch in choices}
    for crop in dict.fromkeys(ctx.crops):
        ch = chosen[crop]
        label = f"Crop price: {CROP_LABEL[crop]}"
        if ch.choice == "official":
            p = ((ctx.official or {}).get("prices") or {}).get(crop) if (ctx.official or {}).get("ok") else None
            if not p:
                raise ValueError(f"no official Eurostat price for {crop}: choose web_search or default")
            src = (f"Eurostat {prices.CROP_DATASET}, {cc}, average of {p['method'].replace('_', ' ')} to {p['year']} "
                   f"(highest and lowest dropped)")
            rows.append(_row(f"crop_price.{crop}", label, p["eur_t"], "EUR/t", "live_api", src,
                             prices.DATABROWSER.format(dataset=prices.CROP_DATASET)))
        elif ch.choice == "web_search":
            f = ctx.findings.get(ch.finding_id or "")
            if not f or f["crop"] != crop:
                raise ValueError(f"finding_id {ch.finding_id!r} is not a {crop} search finding")
            if not f["usable"]:
                raise ValueError(f"finding {ch.finding_id} was withheld ({f['reason']}): choose another or default")
            host = urlparse(f["url"]).netloc
            year = f" ({f['year']})" if f.get("year") else ""
            rows.append(_row(f"crop_price.{crop}", label, f["value_eur_t"], "EUR/t", "web_search",
                             f"Web search: {host}{year}{_web_position(ctx, crop, f['value_eur_t'])}", f["url"]))
        else:
            y = d["crop_prices_eur_t"][cc][crop]
            rows.append(_row(f"crop_price.{crop}", label, y["value"], "EUR/t", _default_status(y.get("status")),
                             f"Default: {y['source']}", _first_url(y["source"]) or _dataset_url(y["source"])))
    for crop, v in ctx.typical_yields.items():
        rows.append(_row(f"typical_yield.{crop}", f"Typical yield: {CROP_LABEL[crop]}", v, "t/ha",
                         "farmer_provided", "Farmer (form)"))
    e = ctx.energy or {}
    if e.get("ok") and e.get("eur_kwh"):
        rows.append(_row("electricity_price", "Electricity price", e["eur_kwh"], "EUR/kWh", "live_api",
                         f"Eurostat {prices.ENERGY_DATASET}, {cc}, {e.get('period')}",
                         prices.DATABROWSER.format(dataset=prices.ENERGY_DATASET)))
    else:
        y = d["electricity_eur_kwh"][cc]
        rows.append(_row("electricity_price", "Electricity price", y["value"], "EUR/kWh",
                         _default_status(y.get("status")), f"Default: {y['source']}",
                         _first_url(y["source"]) or _dataset_url(y["source"])))
    w = d["water_price_eur_m3"][cc].get(water)
    if w:
        rows.append(_row("water_price", "Water charge (without pumping energy)", w["value"], "EUR/m³",
                         _default_status(w.get("status")), f"Default: {w['source']}", _first_url(w["source"])))
    else:
        rows.append(_row("water_price", "Water charge (without pumping energy)", 0.0, "EUR/m³", "default_unverified",
                         f"No water source given ({water}): no water charge included"))
    rows.append(_row("field_ha", "Field size", ctx.form["ha"], "ha", "farmer_provided", "Farmer (form)"))
    econ = d["economics"]
    rows.append(_row("discount_rate", "Discount rate", econ["discount_rate"]["value"], "per year (0.06 = 6%)",
                     _default_status(econ["discount_rate"].get("status")), f"Default: {econ['discount_rate']['source']}"))
    for key, s in d["systems"].items():
        y = s["capex_eur_ha"][cc]
        rows.append(_row(f"capex_ha.{key}", f"Investment per irrigated ha: {SYSTEM_LABEL[key]}", y["value"], "EUR/ha",
                         _default_status(y.get("status")), f"Default: {y['source']}", _first_url(y["source"])))
    fx = d["fixed_capex_eur"].get(water, d["fixed_capex_eur"]["well"])
    rows.append(_row("fixed_capex", "Fixed investment per farm (water source, pump, connection)", fx["value"], "EUR",
                     _default_status(fx.get("status")), f"Default: {fx['source']}", _first_url(fx["source"])))
    rows.append(_row("s0_mm", "Soil water available at sowing", econ["s0_mm"]["value"], "mm",
                     _default_status(econ["s0_mm"].get("status")), f"Default: {econ['s0_mm']['source']}"))
    rows.append(_row("soil_capacity_mm", "Soil water store (capacity)", econ["soil_capacity_mm"]["value"], "mm",
                     _default_status(econ["soil_capacity_mm"].get("status")),
                     f"Default: {econ['soil_capacity_mm']['source']}", _first_url(econ["soil_capacity_mm"]["source"])))
    notes = []
    if ctx.trace["input"].get("field_from_chat"):  # the farmer checks what the agent read from the chat
        crops_text = " then ".join(CROP_LABEL[c] for c in ctx.crops)
        notes.append(f"Field details from your messages: {ctx.form['ha']:g} ha, {crops_text}, water source: "
                     f"{WATER_LABEL.get(water, water)}. If any of them is wrong, start a new analysis with the field form.")
    for crop in dict.fromkeys(ctx.crops):
        if crop in ctx.typical_yields:
            notes.append(f"{CROP_LABEL[crop].capitalize()}: the model is tuned to your typical yield, up to the "
                         "highest yield on record for the crop.")
        else:
            notes.append(f"{CROP_LABEL[crop].capitalize()}: you gave no typical yield, so the standard yield for the "
                         "crop is used.")
    notes.append("Soil water at sowing and the water the soil can hold are standard values; an advisor can check "
                 "them on site.")
    return rows, notes


def web_prices(ctx: RunContext, crop: str) -> list[float]:
    """Usable web prices found for a crop in this run (withheld findings never count)."""
    return [f["value_eur_t"] for f in ctx.findings.values() if f["crop"] == crop and f["usable"]]


def _web_position(ctx: RunContext, crop: str, value: float) -> str:
    """For the approval row: where the chosen web price sits among those found (eval v3.2)."""
    found = web_prices(ctx, crop)
    low, high = (min(found), max(found)) if found else (value, value)
    if len(found) < 2 or low == high:
        return ""
    where = "the highest of" if value == high else "the lowest of" if value == low else "one of"
    return f"; {where} {len(found)} web prices found ({low:g}–{high:g} EUR/t)"


def _request_approval(ctx: RunContext, crop_prices: Any = None) -> ToolOutcome:
    if ctx.unconfirmed_yields:
        return _error("a typical yield is outside the plausible range: ask the farmer to confirm or correct it first")
    if not ctx.history or not ctx.projection:
        return _error("call get_weather_history and get_climate_projection first")
    try:
        choices = [CropPriceChoice.model_validate(c) for c in crop_prices or []]
    except ValidationError as e:
        return _error(f"invalid crop_prices: {e.errors()[0].get('msg')}")
    crops = list(dict.fromkeys(ctx.crops))
    if sorted(c.crop for c in choices) != sorted(crops):
        return _error(f"give exactly one price choice for each crop: {crops}")
    try:
        rows, notes = build_assumptions(ctx, choices)
    except ValueError as e:
        return _error(str(e))
    flags = guardrails.flag_unusual_prices(rows, ctx.country)
    revision = len(ctx.approvals) + 1  # same rows, new request: still a new id (review 2 #2)
    aid = f"A{revision}-" + hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()[:10]
    request = ApprovalRequest(assumptions_id=aid, rows=[Assumption(**r) for r in rows], flags=flags, notes=notes)
    _supersede(ctx)
    ctx.approvals[aid] = request
    ctx.trace["approval"] = {"assumptions_id": aid, "approved": False, "proposed": rows, "final": None,
                             "edits": {}, "flags": flags, "notes": notes}
    return ToolOutcome({"assumptions_id": aid, "status": "waiting for the farmer"}, control="pause")


def _supersede(ctx: RunContext) -> None:
    """A new approval request withdraws every earlier approval and the calculator result
    built on it. The earlier approval stays in `trace["approval_history"]` for the evals."""
    if ctx.trace.get("approval"):
        ctx.trace.setdefault("approval_history", []).append(ctx.trace["approval"])
    ctx.superseded_result = ctx.trace.get("calculator") is not None
    ctx.approved.clear()
    ctx.calc_full = ctx.calc_assumptions_id = None
    ctx.trace["calculator"] = None


def apply_approval(ctx: RunContext, assumptions_id: str, approved: bool, edits: dict | None = None) -> dict:
    """The farmer's answer at the gate. Edited rows become `farmer_provided`.
    Returns the tool result content for the agent. Raises ValueError on a bad edit."""
    request: ApprovalRequest = ctx.approvals[assumptions_id]
    rows = [r.model_dump() for r in request.rows]
    by_id = {r["id"]: r for r in rows}
    edits = dict(edits or {})
    lo, hi = crop_data.load_defaults()["guardrails"]["field_ha_range"]
    for rid, value in edits.items():
        if rid not in by_id:
            raise ValueError(f"unknown assumption {rid}")
        v = guardrails._number(value)
        if v is None or v < 0 or (rid == "field_ha" and not lo <= v <= hi) or (rid == "discount_rate" and v > 0.5):
            raise ValueError(f"invalid value for {rid}: {value!r}")
        if rid.startswith("typical_yield."):  # the case 10 lock cannot be bypassed at the gate
            y_lo, y_hi = crop_data.plausible_yield(rid.split(".", 1)[1])
            if not y_lo <= v <= y_hi:
                raise ValueError(f"{rid} {v:g} t/ha is outside the plausible range {y_lo:g}-{y_hi:g} t/ha; "
                                 "change it in the form, where it can be confirmed")
        r = by_id[rid]
        r.update(value=v, status="farmer_provided", url=None,
                 source=f"Changed by the farmer at approval (proposed {r['value']:g} {r['unit']})")
    trace_approval = ctx.trace["approval"]
    if trace_approval.get("assumptions_id") != assumptions_id:
        raise ValueError(f"{assumptions_id} is not the approval request in force")
    trace_approval.update(approved=bool(approved), edits=edits, final=rows if approved else None)
    if not approved:
        ctx.approved.pop(assumptions_id, None)
        return {"approved": False, "assumptions_id": assumptions_id,
                "message": "The farmer did not approve the assumptions. Ask what they want to change."}
    ctx.approved[assumptions_id] = rows
    out = {"approved": True, "assumptions_id": assumptions_id, "edited": sorted(edits),
           "assumptions": [{k: r[k] for k in ("id", "label", "value", "unit", "status", "url")} | {"source": r["source"][:160]}
                           for r in rows],
           "next": "call calculate_irrigation_roi with this assumptions_id"}
    if ctx.superseded_result:
        out["earlier_result"] = ("withdrawn: it was calculated on earlier assumptions; calculate again before "
                                 "you answer")
    reasons = escalation_now(ctx)
    if reasons:
        out["escalation_required"] = reasons
    return out


# ---------------------------------------------------------------- calculator

# Sent as a code message in the user turn (as a "Change assumptions" button would), never inside a
# tool result: in eval v3 Haiku rightly ignored it there as untrusted tool output.
REVISION_REQUEST = ('Code: the farmer pressed "Change assumptions" after seeing this result and wants to change an '
                    "assumption before you answer. Call request_user_approval again with the same price choices and "
                    "wait for the farmer.")

# The agent's view names nothing the farmer must not read (eval v4 case 1 wrote "best annualised result"): no
# annualised total profit (it only ranks the systems: `best_system`), "investment per year" for the capital charge.
HIST_FIELDS = ("npv_eur", "payback_years", "mean_net_benefit_eur", "share_years_pays",
               "wet_year", "wet_year_p10_eur", "dry_year", "dry_year_p90_eur", "water_m3_mean", "water_m3_dry_year",
               "rainfed_yield_t_ha_mean", "irrigated_yield_t_ha_mean", "yield_gain_t_ha_mean", "yield_gain_pct_mean")
OTHER_FIELDS = ("npv_eur", "payback_years", "mean_net_benefit_eur")
CHOICE_FIELDS = ("water_m3_mean", "water_m3_dry_year", "running_cost_eur_mean", "lost_harvest_eur_mean",
                 "yearly_cost_eur_per_field_ha", "rainfed_yield_t_ha_mean", "irrigated_yield_t_ha_mean")


def system_choice_view(summary: dict) -> dict:
    """What the agent reads when the crop is practically always irrigated (system_choice): the
    costs that decide which system, never the profit against growing the crop without water,
    which is only an upper estimate and stays in the advisor details."""
    systems = {}
    for key, s in summary["systems"].items():
        systems[key] = {
            **{k: s[k] for k in ("capex_eur", "lifetime_years", "coverage",
                                 "irrigated_ha", "unwatered_ha", "suitable_for_field", "suitability_note")},
            "investment_per_year_eur": s["annual_capital_charge_eur"],
            "historical": {f: s["scenarios"]["historical"][f] for f in CHOICE_FIELDS},
        }
    return {
        "system_choice": True,
        "verdict_required": calc_model.SYSTEM_CHOICE,
        "best_system_by_field_cost": summary["best_system_by_field_cost"],
        "field_ha": summary["inputs"]["ha"],
        "rainfed_share": summary["rainfed_share"],
        "practical_rainfed_share": summary["inputs"]["practical_rainfed_share"],
        "ym_t_ha": summary["ym_t_ha"],
        "yield_calibration": {c: v["status"] for c, v in summary["yield_calibration"].items()},
        "warnings": summary["warnings"],
        "weather_years": {"historical": summary["weather_years"]["historical"]},
        "systems": systems,
    } | ({"web_price_range": summary["web_price_range"]} if summary.get("web_price_range") else {})


def calc_view(summary: dict) -> dict:
    """What the agent reads from the calculator: the numbers behind the verdict, fewer tokens."""
    if summary.get("system_choice"):
        return system_choice_view(summary)
    rotation = summary["inputs"]["rotation"]
    systems = {}
    for key, s in summary["systems"].items():
        sc = s["scenarios"]
        hist = {f: sc["historical"][f] for f in HIST_FIELDS}
        if len(rotation) > 1:
            hist["per_crop"] = sc["historical"]["per_crop"]
        systems[key] = {
            **{k: s[k] for k in ("capex_eur", "lifetime_years", "coverage", "irrigated_ha", "suitable_for_field",
                                 "suitability_note", "rule_verdict")},
            "npv_positive": {n: sc[n]["npv_eur"] > 0 for n in calc_model.SCENARIOS},
            "scenarios": {"historical": hist, **{n: {f: sc[n][f] for f in OTHER_FIELDS} for n in ("future", "low_price")}},
        }
    return {
        "best_system": summary["best_system_by_annualised_npv"],
        "low_price_drop_pct": summary["inputs"]["low_price_drop_pct"],
        "ym_t_ha": summary["ym_t_ha"],
        "yield_calibration": {c: v["status"] for c, v in summary["yield_calibration"].items()},
        "warnings": summary["warnings"],
        "weather_years": {"historical": summary["weather_years"]["historical"]},
        "systems": systems,
    } | ({"web_price_range": summary["web_price_range"]} if summary.get("web_price_range") else {})


def _calculate(ctx: RunContext, assumptions_id: str = "") -> ToolOutcome:
    rows = ctx.approved.get(assumptions_id)
    if rows is None:
        return _error("no approved assumptions with this id: call request_user_approval and wait for the farmer")
    if ctx.unconfirmed_yields:
        return _error("a typical yield is outside the plausible range: ask the farmer to confirm or correct it first")
    if not ctx.history or not ctx.projection:
        return _error("weather history and climate projection are needed first")
    v = {r["id"]: r["value"] for r in rows}
    cc = ctx.country
    crops = list(dict.fromkeys(ctx.crops))
    typical = {c: v[f"typical_yield.{c}"] for c in crops if v.get(f"typical_yield.{c}", 0) > 0}
    if v["s0_mm"] > v["soil_capacity_mm"]:
        return _error("soil water at sowing is larger than the soil store; ask the farmer to correct the approval")
    try:
        result = calc_model.simulate(calc_model.CalcInputs(
            ha=v["field_ha"], rotation=tuple(ctx.crops),
            crops={c: crop_data.crop_params(c, cc, v[f"crop_price.{c}"]) for c in crops},
            systems=crop_data.system_params(cc, {s: {"capex_eur_ha": v[f"capex_ha.{s}"]} for s in calc_model.SYSTEM_KEYS}),
            economics=crop_data.default_economics(
                cc, ctx.water_source, fixed_capex=v["fixed_capex"], water_price=v["water_price"],
                electricity_price=v["electricity_price"], discount_rate=v["discount_rate"], s0=v["s0_mm"],
                soil_capacity_mm=v["soil_capacity_mm"]),
            historical=ctx.history["monthly"], future=ctx.projection["monthly"], typical_yields=typical))
    except (ValueError, KeyError, ZeroDivisionError) as e:
        return _error(f"calculator failed: {e}")
    ctx.calc_full, ctx.calc_assumptions_id = result, assumptions_id
    summary = calc_model.summary_for_agent(result)
    ranges = {}
    for r in rows:  # web prices: the spread found and whether the low-price scenario reaches it (v3.2)
        crop = r["id"].removeprefix("crop_price.")
        if r["id"].startswith("crop_price.") and r["status"] == "web_search" and len(web_prices(ctx, crop)) >= 2:
            ranges[crop] = calc_model.web_price_check(r["value"], web_prices(ctx, crop),
                                                      summary["inputs"]["low_price_factor"])
            if not ranges[crop]["lowest_tested"]:
                summary["warnings"].append(
                    f"{CROP_LABEL[crop]}: the lowest web price found ({ranges[crop]['lowest_web_eur_t']:g} EUR/t) is "
                    f"below the lower-price test ({ranges[crop]['low_price_scenario_eur_t']:g} EUR/t), so the "
                    "verdict was not tested at that price.")
    if ranges:
        summary["web_price_range"] = ranges
    ctx.trace["calculator"] = summary
    view = calc_view(summary)
    reasons = escalation_now(ctx, calc_model.code_best_system(summary))
    if reasons:
        view["escalation_required"] = reasons
    if ctx.harness.get("revise_after_calc") and len(ctx.approvals) == 1 and REVISION_REQUEST not in ctx.code_notes:
        ctx.code_notes.append(REVISION_REQUEST)  # eval case 19: the farmer revises after a calculation
    return ToolOutcome({"ok": True, "assumptions_id": assumptions_id, **view})


# ---------------------------------------------------------------- finishing

# Escalation is only for the code triggers (real use 2026-12-03, Valencia 30 ha rotation: the agent asked for an
# expert after the approval, before any calculation, and the farmer got no verdict). A request without a trigger
# is refused with the next step; a second one after the approval makes code finish with its own verdict.
ESCALATION_REFUSED = ("escalate_to_expert is only for RainCheck's own triggers (no or unknown water source, a field over "
                      "500 ha, an investment over EUR 250,000, an unverified default price), and none applies to this "
                      "field, so the case was not handed over.")
DATA_FAILED = ("RainCheck could not load or calculate the data for this field just now, so it cannot give a verdict. "
               "Please try again in a few minutes.")
DATA_TOOLS = ("get_weather_history", "get_climate_projection")  # without them nothing can be calculated
# Open-Meteo's free tier still refused after the one retry (61 s): the run stops at once, with no more model
# turns and no more downloads; the page offers the locations already in the weather cache (ui/ready.py).
WEATHER_RATE_LIMIT = "weather_rate_limit"
WEATHER_LIMIT = ("The free weather service has reached its limit for now. Try one of the ready locations below, "
                 "or try again later.")


def _rate_limited(ctx: RunContext, error: str) -> ToolOutcome:
    ctx.trace["status"] = "error"
    ctx.trace["error"] = f"weather service rate limit: {error}"
    ctx.trace["error_kind"] = WEATHER_RATE_LIMIT
    ctx.trace["error_message"] = WEATHER_LIMIT
    return ToolOutcome({"ok": False, "error": error}, is_error=True, control="done")


def _failed_data_tools(ctx: RunContext) -> list[str]:
    """Data tools whose last call in this run failed."""
    last: dict[str, bool] = {}
    for call in ctx.trace["tool_calls"]:
        if call["name"] in DATA_TOOLS:
            last[call["name"]] = bool(call["ok"])
    return [name for name, ok in last.items() if not ok]


def _data_failed(ctx: RunContext, failed: list[str]) -> ToolOutcome:
    """The data the run needs did not load: an error the farmer can retry, not an expert case."""
    ctx.trace["status"] = "error"
    ctx.trace["error"] = f"data failed ({', '.join(failed)}); the agent asked for an expert"
    ctx.trace["error_message"] = DATA_FAILED
    return ToolOutcome({"ok": True, "status": "error"}, control="done")


def _calc_current(ctx: RunContext) -> bool:
    approval = ctx.trace.get("approval") or {}
    return (bool(ctx.trace.get("calculator")) and bool(approval.get("approved"))
            and ctx.calc_assumptions_id == approval.get("assumptions_id"))


def _next_step(ctx: RunContext) -> str:
    approval = ctx.trace.get("approval") or {}
    if ctx.chat_only:
        return "call set_field_details with the field the farmer described, or ask the farmer for what is missing"
    if approval.get("approved"):
        if _calc_current(ctx):
            return "call submit_final_answer with the calculator's verdict"
        return f"call calculate_irrigation_roi with assumptions_id {approval['assumptions_id']}"
    return "gather the data and call request_user_approval"


def _accept(ctx: RunContext, answer: dict) -> ToolOutcome:
    """Show a checked final answer; code triggers still override it."""
    ctx.trace["final"] = answer
    reasons = escalation_now(ctx, answer["recommended_system"])
    if reasons:  # code triggers override the agent's choice to finish
        return _escalate(ctx, reasons, None)
    ctx.trace["status"] = "done"
    return ToolOutcome({"ok": True, "status": "done"}, control="done")


def _code_finish(ctx: RunContext) -> ToolOutcome | None:
    """After the second refused escalation: the calculator on the approved assumptions (run by code
    if the agent did not) and code's own verdict and text. None before an approval."""
    approval = ctx.trace.get("approval") or {}
    if not approval.get("approved"):
        return None
    if not _calc_current(ctx):
        if dispatch(ctx, "calculate_irrigation_roi", {"assumptions_id": approval["assumptions_id"]}).is_error:
            return _data_failed(ctx, ["calculate_irrigation_roi"])
    answer, ctx.trace["answer_cleanup"] = answer_cleanup.code_answer(
        ctx.trace["calculator"], ctx.trace,
        "the assistant asked for an advisor twice although none of RainCheck's triggers applies")
    return _accept(ctx, answer)


def _escalate_tool(ctx: RunContext, note: str = "") -> ToolOutcome:
    calc = ctx.trace.get("calculator")
    reasons = escalation_now(ctx, calc_model.code_best_system(calc) if calc else None)
    note = str(note)[:1500] or None
    if reasons:
        return _escalate(ctx, reasons, note)
    failed = _failed_data_tools(ctx)
    if failed:
        return _data_failed(ctx, failed)
    ctx.escalation_refusals += 1
    step = _next_step(ctx)
    ctx.trace["refused_escalations"].append({"note": note, "next_step": step})
    if ctx.escalation_refusals >= 2:
        finished = _code_finish(ctx)
        if finished is not None:
            return finished
    return _error(f"{ESCALATION_REFUSED} Continue: {step}. Finish with submit_final_answer even when you are unsure, "
                  "and put the doubt in the caveats in plain words (for example that an advisor can check the soil on "
                  "site). A second request after the farmer's approval makes code show the calculator's verdict "
                  "without your text.")


def _submit(ctx: RunContext, **final: Any) -> ToolOutcome:
    """Check the final answer. Two failures no longer escalate (real use 2026-12-03, fix 1):
    code shows its own verdict and removes the agent's sentences whose numbers it cannot match,
    or writes the text itself (`core.answer_cleanup`). Nothing to show before a calculation on
    the approval in force: that is refused without a fallback (the turn cap bounds it)."""
    calc = ctx.trace.get("calculator")
    sources = guardrails.grounding_sources(ctx.trace)
    answer, problems = guardrails.check_consistency(final, calc, sources, water_source=ctx.water_source)
    approval = ctx.trace.get("approval") or {}
    current = bool(calc) and approval.get("approved") and ctx.calc_assumptions_id == approval.get("assumptions_id")
    if calc and not current:
        problems.append("the calculator result is not from the assumptions the farmer approved last: call "
                        "calculate_irrigation_roi with the approved assumptions_id")
    if problems:
        ctx.trace["rejected_answers"].append({"answer": copy.deepcopy(final), "problems": problems})
        if not current:
            return _error("the final answer was not accepted: " + "; ".join(problems) + ".")
        ctx.consistency_failures += 1
        if ctx.consistency_failures < 2:
            return _error("the final answer was not accepted: " + "; ".join(problems)
                          + ". Fix it and call submit_final_answer again. After a second failure code shows the "
                            "calculator's verdict and leaves out every sentence whose numbers do not match.")
        answer, ctx.trace["answer_cleanup"] = answer_cleanup.clean_answer(final, calc, sources, ctx.trace)
    return _accept(ctx, answer)


HANDLERS: dict[str, Callable[..., ToolOutcome]] = {
    "geocode_location": _geocode,
    "get_weather_history": _weather_history,
    "get_climate_projection": _climate_projection,
    "get_official_crop_prices": _official_prices,
    "get_energy_price": _energy_price,
    "web_search": _web_search,
    "request_user_approval": _request_approval,
    "calculate_irrigation_roi": _calculate,
    "escalate_to_expert": _escalate_tool,
    "submit_final_answer": _submit,
    "set_field_details": _set_field,
}
CHAT_TOOLS = ("set_field_details", "escalate_to_expert")  # a chat run has no field until set_field_details


def _summary_for_trace(name: str, content: Any) -> Any:
    """What the eval grounding may use from a tool result. Search results keep only the
    values of usable findings (checked URL, no instructions); withheld ones are absent."""
    if name == "web_search" and isinstance(content, dict):
        if not content.get("ok"):
            return {"ok": False, "error": content.get("error")}
        # usable findings only: the agent may mention a price it saw but did not use (eval v1 case 12);
        # withheld findings never reach the agent or the grounding sources
        return {"findings": [{"id": f["id"], "url": f["url"], "value_eur_t": f["value_eur_t"]}
                             for f in content.get("findings", [])]}
    if name == "escalate_to_expert" and isinstance(content, dict):  # escalated, refused, error or code's verdict
        return {"ok": content.get("ok"), "status": content.get("status")}
    if name in ("escalate_to_expert", "submit_final_answer", "calculate_irrigation_roi"):
        return {"ok": content.get("ok")} if isinstance(content, dict) else None  # calculator is in trace["calculator"]
    return content


def dispatch(ctx: RunContext, name: str, tool_input: Any) -> ToolOutcome:
    """Run one tool call and record it in the trace."""
    handler = HANDLERS.get(name)
    args = tool_input if isinstance(tool_input, dict) else {}
    if handler is None:
        outcome = _error(f"unknown tool {name}")
    elif ctx.chat_only and name not in CHAT_TOOLS:
        outcome = _error("this is a chat without the field form: call set_field_details first with the place, size "
                         "in ha, crops and water source the farmer wrote, or ask them for what is missing")
    else:
        try:
            outcome = handler(ctx, **args)
        except TypeError as e:  # unexpected or missing arguments
            outcome = _error(f"bad arguments for {name}: {e}")
    ctx.trace["tool_calls"].append({"name": name, "input": copy.deepcopy(args), "ok": not outcome.is_error,
                                    "turn": ctx.turn, "result_summary": _summary_for_trace(name, outcome.content)})
    return outcome
