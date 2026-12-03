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
                "default_sourced": "Standard value", "default_unverified": "Rough value, not checked"}
VERDICT_TITLE = {"YES": "Yes", "MARGINAL": "Only in some cases", "NO": "No",
                 "SYSTEM_CHOICE": "Which system, not whether"}
VERDICT_TEXT = {"YES": "irrigation pays off on this field",
                "MARGINAL": "irrigation pays off with past weather, but not if the climate changes or prices fall",
                "NO": "irrigation does not pay off on this field",
                "SYSTEM_CHOICE": calc_model.SYSTEM_CHOICE_HEADLINE}
PAYS_OFF = {"YES": "Yes", "MARGINAL": "Not in every case", "NO": "No"}
SCENARIOS = ("historical", "future", "low_price")
TOTAL_PROFIT_HELP = "Over the system's life, in today's money: what it earns after paying for itself."

# Scroll the page to the top when a calculation starts, so the live step log is in view (real use
# 2026-12-03: after "Check my field" the farmer stayed at the bottom of the form). Runs in a
# components.html iframe, which shares the page's origin.
SCROLL_TOP_HTML = """<script>
const d = window.parent.document;
for (const sel of ['[data-testid="stMain"]', '[data-testid="stAppViewContainer"]', 'section.main', '.main']) {
  const el = d.querySelector(sel);
  if (el) { el.scrollTo({top: 0, behavior: 'instant'}); }
}
window.parent.scrollTo({top: 0, behavior: 'instant'});
</script>"""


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
        return "Calculated the three irrigation systems with past weather, the future climate and lower prices"
    if name == "escalate_to_expert":  # only code triggers escalate (real use 2026-12-03)
        status = summary.get("status")
        if not ok:
            return "Asked to pass the case to an expert; refused, as no RainCheck reason for one applies"
        if status == "error":
            return "Stopped: the data for this field could not be loaded (no expert review)"
        if status == "done":
            return "Asked again for an expert; RainCheck gave its own verdict instead"
        return "Passed the case to an expert"
    if name == "submit_final_answer":
        return "Wrote the answer; code checked it" if ok else "The answer failed the code check; the assistant retried"
    return "Asked for a tool that does not exist"


# The line shown while a download runs (the loop sets `working_on` only for the call in progress).
WORKING_ON = {"get_weather_history": "Downloading 30 years of weather for your field…",
              "get_climate_projection": "Downloading the climate projections to 2050 for your field…"}


def step_log(trace: dict) -> list[dict]:
    """One line per tool call: {ok, text, error}; while a download runs, a last line with `pending`."""
    out = []
    for call in trace.get("tool_calls") or []:
        summary = call.get("result_summary") if isinstance(call.get("result_summary"), dict) else {}
        error = None
        if not call.get("ok") or summary.get("ok") is False:
            error = (str(summary.get("error") or "failed")[:200] if call.get("name") in _SERVICE_ERRORS
                     else "refused by code; the assistant was told why")
        out.append({"ok": error is None, "text": _step_text(call), "error": error})
    if trace.get("working_on") in WORKING_ON:
        out.append({"ok": True, "pending": True, "text": WORKING_ON[trace["working_on"]], "error": None})
    return out


# ---------------------------------------------------------------- approval

_PLAIN_IDS = {"electricity_price": "Electricity price", "water_price": "Water charge", "field_ha": "Field size",
              "discount_rate": "Interest rate", "fixed_capex": "Pump and water connection",
              "s0_mm": "Soil water at sowing", "soil_capacity_mm": "Water the soil can hold"}


def plain_label(row: dict) -> str:
    """A short everyday name for an approval row (the stored label stays for the advisor)."""
    rid = row["id"]
    kind, _, key = rid.partition(".")
    if kind == "crop_price":
        return f"{_crop(key)} price"
    if kind == "typical_yield":
        return f"Your {_crop(key).lower()} yield"
    if kind == "capex_ha":
        return f"{SYSTEM_NAMES.get(key, key)}: cost per ha"
    return _PLAIN_IDS.get(rid, row["label"])


def _approval_list(trace: dict) -> list[dict]:
    approval = trace.get("approval") or {}
    return approval.get("final") or approval.get("proposed") or []


def approval_rows(trace: dict) -> list[dict]:
    """The approval table: proposed rows (or the approved ones, once approved) with flags,
    in plain words. Where each value comes from is in `approval_sources` (advisor details)."""
    flags = (trace.get("approval") or {}).get("flags") or {}
    return [{"id": r["id"], "What": plain_label(r), "Value": r["value"], "Unit": r["unit"],
             "From": STATUS_NAMES.get(r["status"], r["status"]), "Check": flags.get(r["id"], "")}
            for r in _approval_list(trace)]


def approval_sources(trace: dict) -> list[dict]:
    """Source text and link of every assumption, for the advisor details."""
    return [{"What": plain_label(r), "Assumption (technical)": r["label"], "Source": r["source"],
             "Link": r.get("url")} for r in _approval_list(trace)]


def flag_lines(trace: dict) -> list[str]:
    """The approval flags ("unusual price" ...) with the plain name of the value."""
    by_id = {r["id"]: r for r in _approval_list(trace)}
    flags = (trace.get("approval") or {}).get("flags") or {}
    return [f"{plain_label(by_id[rid]) if rid in by_id else rid}: {flag}" for rid, flag in flags.items()]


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
            raise ValueError(f"{plain_label(row)}: enter a value")
        try:
            value = float(value)
        except (TypeError, ValueError):
            raise ValueError(f"{plain_label(row)}: {value!r} is not a number") from None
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
        rows.append({"System": SYSTEM_NAMES.get(key, key), "Investment (EUR)": s["capex_eur"],
                     "Area watered": waters_text(s["irrigated_ha"], ha, s["coverage"]),
                     "Water per year (m³)": h["water_m3_mean"], "Water in a dry year (m³)": h["water_m3_dry_year"],
                     "Running cost per year (EUR)": h["running_cost_eur_mean"],
                     "Harvest lost on unwatered area per year (EUR)": h["lost_harvest_eur_mean"],
                     "Investment spread over its life, per year (EUR)": s["annual_capital_charge_eur"],
                     "Yearly cost per hectare (EUR)": h["yearly_cost_eur_per_field_ha"],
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


def payback_years(x: float | None, lifetime: int | None = None) -> str:
    """The payback metric's value under the label "Payback (years)": the number alone."""
    if x is None:
        return "never"
    if lifetime is not None and x > lifetime:
        return f"over {lifetime} (its life)"
    return f"{x:g}"


def payback_text(x: float | None, lifetime: int | None = None) -> str:
    if x is None:
        return "never"
    if lifetime is not None and x > lifetime:
        return f"not within its {lifetime}-year life"
    return f"{x:g} years"


def _cell(label: str, value: Any, lifetime: Any = None) -> tuple[str, str]:
    """One value of a systems table as text, with the unit moved from the label into the value."""
    if label.startswith("Payback"):
        return label, payback_years(value, lifetime)  # None: it never pays back
    if value is None:
        return label.replace(" (EUR)", "").replace(" (m³)", ""), "–"
    if label.endswith(" (EUR)"):
        return label[:-6], eur(value)
    if label.endswith(" (EUR/yr)"):
        return label[:-9], f"{eur(value)} a year"
    if label.endswith(" (m³)"):
        return label[:-5], f"{value:,.0f} m³"
    if label.startswith("Share") and isinstance(value, (int, float)):
        return label, f"{value:.0%}"
    if isinstance(value, float):
        return label, f"{value:g}"
    return label, str(value)


def side_by_side(rows: list[dict]) -> dict[str, dict[str, str]]:
    """A systems table turned round: {system: {measure: text}}, so the systems are columns and each
    measure a row. Real use 2026-12-03: with a column per measure the table scrolled sideways and
    hid "Pays off?" and the payback."""
    out: dict[str, dict[str, str]] = {}
    for r in rows:
        lifetime = r.get("Lasts (years)") or r.get("Life (years)")
        out[r["System"]] = dict(_cell(k, v, lifetime) for k, v in r.items() if k != "System")
    return out


def scenario_names(calc: dict) -> dict[str, str]:
    """The three cases in plain words (the chart's switch and the page text)."""
    any_system = next(iter(calc["systems"].values()))
    sc = any_system["scenarios"]
    drop = calc.get("inputs", {}).get("low_price_drop_pct")
    return {
        "historical": f"Past weather ({sc['historical']['first_year']}–{sc['historical']['last_year']})",
        "future": f"Future climate ({sc['future']['first_year']}–{sc['future']['last_year']})",
        "low_price": f"Prices {drop:g}% lower" if drop is not None else "Lower prices",
    }


def _profit_columns(calc: dict) -> dict[str, str]:
    drop = calc.get("inputs", {}).get("low_price_drop_pct")
    return {"historical": "Total profit, past weather (EUR)", "future": "Total profit, future climate (EUR)",
            "low_price": f"Total profit if prices fall {drop:g}% (EUR)" if drop is not None
            else "Total profit if prices fall (EUR)"}


def scenario_table(calc: dict) -> list[dict]:
    """The three systems in plain words; the technical version is `advisor_table`."""
    cols = _profit_columns(calc)
    rows = []
    for key, s in calc["systems"].items():
        sc = s["scenarios"]
        rows.append({"System": SYSTEM_NAMES.get(key, key), "Investment (EUR)": s["capex_eur"],
                     **{cols[n]: sc[n]["npv_eur"] for n in SCENARIOS},
                     "Payback (years)": sc["historical"]["payback_years"],
                     "Lasts (years)": s["lifetime_years"], "Pays off?": PAYS_OFF.get(s["rule_verdict"], s["rule_verdict"]),
                     "Fits the field": "yes" if s["suitable_for_field"] else (s.get("suitability_note") or "no")})
    return rows


def advisor_table(calc: dict) -> list[dict]:
    """Every system with the technical terms, for the advisor details."""
    rows = []
    for key, s in calc["systems"].items():
        sc = s["scenarios"]
        h = sc["historical"]
        rows.append({"System": SYSTEM_NAMES.get(key, key), "Capex (EUR)": s["capex_eur"],
                     "NPV historical (EUR)": h["npv_eur"], "NPV future (EUR)": sc["future"]["npv_eur"],
                     "NPV low price (EUR)": sc["low_price"]["npv_eur"],
                     "Annualised NPV (EUR/yr)": h["annualised_npv_eur"],
                     "Capital charge (EUR/yr)": s["annual_capital_charge_eur"],
                     "Mean net benefit (EUR/yr)": h["mean_net_benefit_eur"],
                     f"Wet year P10, {h['wet_year']} (EUR)": h["wet_year_p10_eur"],
                     f"Dry year P90, {h['dry_year']} (EUR)": h["dry_year_p90_eur"],
                     "Share of years it pays": h["share_years_pays"],
                     "Payback (years)": h["payback_years"],
                     "Rainfed / irrigated yield (t/ha)": f"{h['rainfed_yield_t_ha_mean']:g} / "
                                                        f"{h['irrigated_yield_t_ha_mean']:g}",
                     "Life (years)": s["lifetime_years"], "Rule verdict": s["rule_verdict"]})
    return rows


def advisor_notes(calc: dict) -> list[str]:
    """Model facts for an advisor, read from the calculator result."""
    inputs = calc.get("inputs") or {}
    sc = next(iter(calc["systems"].values()))["scenarios"]
    wy = (calc.get("weather_years") or {}).get("historical") or {}
    notes = [f"Weather: ERA5 reanalysis (Open-Meteo), seasons {sc['historical']['first_year']}–"
             f"{sc['historical']['last_year']}; future climate: CMIP6 change for {sc['future']['first_year']}–"
             f"{sc['future']['last_year']} applied to those seasons (delta method).",
             "Water balance: monthly FAO-56 bucket (ET0 × Kc, effective rain, soil store); yield response "
             "FAO-33 (Ky); NPV at the discount rate over each system's life; verdict rule YES = NPV > 0 in all "
             "three scenarios, MARGINAL = historical only."]
    if wy:
        notes.append(f"Representative years: wet {wy.get('wet', {}).get('year')}, dry {wy.get('dry', {}).get('year')} "
                     "(P10 / P90 of the seasonal ET0 − rain deficit).")
    if inputs:
        notes.append(f"Soil: water at sowing {inputs.get('s0_mm')} mm, store {inputs.get('soil_capacity_mm')} mm; "
                     f"discount rate {inputs.get('discount_rate')}; O&M {inputs.get('om_rate')} of capex a year.")
    for c, cal in (calc.get("yield_calibration") or {}).items():
        notes.append(f"Ym {_crop(c).lower()}: {calc.get('ym_t_ha', {}).get(c)} t/ha ({cal.get('status')}).")
    if calc.get("rainfed_share"):
        shares = ", ".join(f"{_crop(c).lower()} {v:.0%}" for c, v in calc["rainfed_share"].items())
        notes.append(f"Rainfed yield as a share of irrigated: {shares} (threshold "
                     f"{inputs.get('practical_rainfed_share', 0.4):.0%}, MAPA secano vs regadío).")
    notes += [f"Calculator warning: {w}" for w in calc.get("warnings") or []]
    return notes


def per_crop_table(calc: dict, system: str) -> list[dict]:
    """Which crops carry the benefit; empty for a single crop."""
    if len(calc.get("inputs", {}).get("rotation") or []) < 2 or system not in calc["systems"]:
        return []
    per_crop = calc["systems"][system]["scenarios"]["historical"].get("per_crop") or {}
    return [{"Crop": _crop(c), "Seasons": v["n_seasons"], "Profit from watering per season (EUR)": v["mean_net_benefit_eur"],
             "Share of the profit": None if v["share_of_total_benefit"] is None else v["share_of_total_benefit"],
             "Extra harvest (t/ha)": v["yield_gain_t_ha_mean"]}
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


def _plain_line(text: str) -> str:
    return strip_markdown(text).replace("**", "").replace("`", "").replace("|", "/")


def _plain_table(block: list[str]) -> list[str]:
    """A markdown table as columns aligned with spaces, a dashes rule under the header."""
    rows = [[_plain_line(c.strip()) for c in r.strip().strip("|").split("|")] for r in block]
    rows = [r for r in rows if not all(re.fullmatch(r":?-{2,}:?", c) for c in r)]  # the |---| separator
    n = max(len(r) for r in rows)
    rows = [r + [""] * (n - len(r)) for r in rows]
    widths = [max(len(r[k]) for r in rows) for k in range(n)]
    line = (lambda r: "  ".join(c.ljust(widths[k]) for k, c in enumerate(r)).rstrip())
    return [line(rows[0]), "  ".join("-" * w for w in widths), *(line(r) for r in rows[1:])]


# The advisor summary download (real use 2026-12-03, fix 3). Streamlit's media route sends
# `Content-Disposition: attachment; filename="raincheck-summary.txt"` and, for a text/ type,
# "text/plain; charset=utf-8" (Starlette adds the charset). The charset is not put in the mime
# itself: Streamlit could not map "text/plain; charset=utf-8" to ".txt", and the file's URL would
# lose its extension, the fallback name for a client that ignores the header.
SUMMARY_FILE_NAME = "raincheck-summary.txt"
SUMMARY_MIME = "text/plain"


def summary_text(trace: dict) -> str:
    """The advisor summary of an escalated run as plain text (the download)."""
    handoff = (trace.get("escalation") or {}).get("handoff")
    return plain_text(handoff) if handoff else ""


def plain_text(md: str) -> str:
    """The expert summary as a plain .txt (real use 2026-12-03: opened in Notepad or pasted in an
    email, the Markdown showed its #, | and ** marks): the title in capitals underlined with "=",
    sections underlined with "-", tables aligned in columns, bullets as "•"."""
    out: list[str] = []
    lines = str(md or "").splitlines()
    i = 0
    while i < len(lines):
        if lines[i].lstrip().startswith("|"):
            block = []
            while i < len(lines) and lines[i].lstrip().startswith("|"):
                block.append(lines[i])
                i += 1
            out += _plain_table(block)
            continue
        heading = re.match(r"^\s{0,3}(#{1,6})\s+(.*)$", lines[i])
        if heading:
            title = _plain_line(heading.group(2)).strip()
            out += [title.upper(), "=" * len(title)] if len(heading.group(1)) == 1 else [title, "-" * len(title)]
        else:
            out.append(_plain_line(lines[i]))
        i += 1
    return "\n".join(out).rstrip() + "\n"


# Markdown on the page links bare URLs ("https://…", "www.…") even when escaped; a zero-width space
# keeps them plain text. In the summary they are cut sources (a broken link) or web pages.
_BARE_URL = re.compile(r"(?i)\b(https?|ftp)(\\?:)(?=//)|\b(www)(?=\\?\.)")


def _no_autolink(md: str) -> str:
    return _BARE_URL.sub(lambda m: (m.group(1) + m.group(2) if m.group(1) else m.group(3)) + "\u200b", md)


def _summary_text(text: str) -> str:
    return _no_autolink(md_escape(_plain_line(text).strip()))


def _md_table(block: list[str]) -> str:
    rows = [[c.strip() for c in r.strip().strip("|").split("|")] for r in block]
    rows = [r for r in rows if not all(re.fullmatch(r":?-{2,}:?", c) for c in r)]  # the |---| rule, before escaping
    rows = [[_summary_text(c) for c in r] for r in rows]
    n = max(len(r) for r in rows)
    rows = [r + [""] * (n - len(r)) for r in rows]
    line = (lambda r: "| " + " | ".join(r) + " |")
    return "\n".join([line(rows[0]), "|" + "|".join([" --- "] * n) + "|", *(line(r) for r in rows[1:])])


NOTE_NOT_SHOWN = "The assistant's note did not pass the code check, so it is not shown."


def summary_markdown(md: str, *, note_ok: bool = True) -> str:
    """The advisor summary as normal page content (follow-up 2026-12-03: the monospace box was hard
    to read): the same text as the .txt file, in the page's own font. The title is left out (the page
    has its heading "Summary for your advisor"); sections become small headings (#####), bullets stay
    bullets, tables stay tables. Every text is escaped (`md_escape`) and bare URLs are not linked
    (`_no_autolink`), since the summary carries farmer input, approved sources and the assistant's
    note, whose markdown is stripped as everywhere on the page. The note is shown only when it passes
    the page's check (`note_ok`, see `agent_note`)."""
    blocks: list[str] = []
    bullets: list[str] = []
    para: list[str] = []

    def flush() -> None:
        if bullets:
            blocks.append("\n".join(bullets))
            bullets.clear()
        if para:
            blocks.append("  \n".join(para))
            para.clear()

    lines = str(md or "").splitlines()
    i, skip_note = 0, False
    while i < len(lines):
        line = lines[i]
        heading = re.match(r"^\s{0,3}(#{1,6})\s+(.*)$", line)
        if heading:
            flush()
            skip_note = False
            if len(heading.group(1)) > 1:  # the title (#) is the page's own heading
                blocks.append("##### " + _summary_text(heading.group(2)))
        elif skip_note:
            pass  # the note runs to the next section
        elif line.startswith("Assistant's note") and not note_ok:
            flush()
            blocks.append(md_escape(NOTE_NOT_SHOWN))
            skip_note = True
        elif line.lstrip().startswith("|"):
            flush()
            block = []
            while i < len(lines) and lines[i].lstrip().startswith("|"):
                block.append(lines[i])
                i += 1
            blocks.append(_md_table(block))
            continue
        elif re.match(r"^\s*[-*+]\s+", line):
            if para:
                flush()
            bullets.append("- " + _summary_text(re.sub(r"^\s*[-*+]\s+", "", line)))
        elif not line.strip():
            flush()
        else:
            if bullets:
                flush()
            para.append(_summary_text(line))
        i += 1
    flush()
    return "\n\n".join(blocks)


def agent_markdown(text: Any) -> str:
    """Agent text for st.markdown: markdown stripped, then escaped (`md_escape`) for safety."""
    return md_escape(strip_markdown(text))


def why_caption(trace: dict) -> str:
    """Under "Why": who wrote the text and what code did to it (real use 2026-12-03, fix 1)."""
    cleanup = trace.get("answer_cleanup") or {}
    if cleanup.get("escalation_refused"):
        return ("Written by RainCheck from the calculator result: the assistant asked for an advisor, but none of "
                "RainCheck's reasons for one applies to this field.")
    if cleanup.get("text_by_code"):
        return ("Written by RainCheck from the calculator result: the assistant's explanation did not pass the "
                "number check, so it is not shown.")
    n = len(cleanup.get("removed") or [])
    if n:
        return (f"Written by the assistant. RainCheck left out {n} sentence{'s' if n > 1 else ''} with numbers it "
                "could not match to the calculator and checked every number in the rest.")
    return "Written by the assistant; code checked every number in it against the calculator."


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
                                               guardrails.grounding_sources(trace),
                                               water_source=guardrails.given_water_source(trace))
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
