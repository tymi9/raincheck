"""A final answer that fails the code check twice (SPEC section 8, layer 3; real use 2026-12-03, fix 1).

Before, the case escalated ("could not match every number"), and real use kept ending there
instead of with a verdict. Now code shows its own verdict and the calculator numbers as
usual, and from the agent's text removes only the sentences that hold a number no tool
result backs (`guardrails.ungrounded_spans`). Code writes a short plain explanation from the
calculator result instead (`code_reasons`, `code_caveats`) when:
- the answer does not match the schema, or its verdict or system is not the code's (its text
  argues for something else);
- the first sentence of the first reason (the verdict sentence) would be removed;
- more than half of the text (characters of reasons and caveats) would be removed;
- what is left still fails the check.
Sources with a URL the data does not hold, or an ungrounded number in the title, are dropped.
`trace["answer_cleanup"]` logs the agent's answer, every removed sentence and why code wrote
the text. Escalation stays for the real triggers (`guardrails.escalation_reasons`); an agent that
asks for an expert twice without one gets `code_answer` (`agent.tools._escalate_tool`).
"""
from __future__ import annotations

import copy
import re
from typing import Any

from core import guardrails
from core import model as calc_model

NAMES = {"drip": "drip", "hose_reel": "hose-reel sprinkler", "center_pivot": "centre pivot"}
CROPS = {"maize": "maize", "potato": "potato", "sugar_beet": "sugar beet"}
CASES = {"future": "the future climate", "low_price": "lower prices"}

# A sentence ends at . ! or ? (closing quotes or brackets included) before a space and a capital,
# a digit, a quote or a bracket; or at a line break. "1.1 years", "EUR 103,600" and "e.g. drip" stay whole.
_BOUNDARY = re.compile(r"(?<=[.!?])([\"'”’)\]]*)[ \t]+(?=[A-Z0-9\"'“‘(€])|[ \t]*\n\s*")


def sentence_spans(text: str) -> list[tuple[int, int]]:
    """(start, end) of each sentence of `text`, surrounding spaces excluded."""
    spans, start = [], 0
    for m in _BOUNDARY.finditer(text):
        spans.append((start, m.start() + len(m.group(1) or "")))
        start = m.end()
    spans.append((start, len(text)))
    out = []
    for a, b in spans:
        while a < b and text[a].isspace():
            a += 1
        while b > a and text[b - 1].isspace():
            b -= 1
        if a < b:
            out.append((a, b))
    return out


def split_sentences(text: str) -> list[str]:
    return [text[a:b] for a, b in sentence_spans(text or "")]


def _eur(x: float) -> str:
    return f"EUR {round(x):,}"


def _years(x: float) -> str:
    return f"{x:g} year" + ("" if x == 1 else "s")


# ---------------------------------------------------------------- the code's verdict and text

def code_choice(answer: Any, calc: dict) -> tuple[str | None, str, str | None]:
    """(system the text is about, verdict, recommended_system) as code decides them: the agent's
    system if it was calculated and fits the field, else the code's best; the verdict is that
    system's (`model.expected_verdict`). A NO keeps a recommended system only if the agent named one."""
    systems = calc.get("systems") or {}
    rec = answer.get("recommended_system") if isinstance(answer, dict) else None
    valid = rec in systems and systems[rec].get("suitable_for_field", True)
    system = rec if valid else calc_model.code_best_system(calc)
    if system not in systems:
        system = None
    verdict = calc_model.expected_verdict(calc, system) if system else "NO"
    recommended = system if system and (valid or verdict != "NO") else None
    return system, verdict, recommended


def _choice_reasons(calc: dict, system: str) -> list[str]:
    s = calc["systems"][system]
    h = s["scenarios"]["historical"]
    name = NAMES[system]
    if system == calc.get("best_system_by_field_cost"):
        cost = f"The {name} has the lowest yearly cost: {_eur(h['yearly_cost_eur_per_field_ha'])} per hectare of the field"
    else:
        cost = f"The {name} costs {_eur(h['yearly_cost_eur_per_field_ha'])} per hectare of the field a year"
    third = (f"It needs about {round(h['water_m3_mean']):,} m³ of water in an average year, and it costs "
             f"{_eur(h['running_cost_eur_mean'])} a year to run.")
    if system == "center_pivot" and s.get("unwatered_ha"):
        third += (f" It waters {s['irrigated_ha']:g} of {calc['inputs']['ha']:g} ha; its unwatered corners lose a "
                  f"harvest worth {_eur(h['lost_harvest_eur_mean'])} a year.")
    return [calc_model.SYSTEM_CHOICE_HEADLINE, f"{cost}, with an investment of {_eur(s['capex_eur'])}.", third]


def code_reasons(calc: dict, system: str | None) -> list[str]:
    """A short plain explanation of the code's verdict for `system`, every number from the
    calculator result (it passes the same check as the agent's text)."""
    if system is None:
        return ["No: irrigation does not pay off on this field.", "None of the three systems suits this field."]
    if calc.get("system_choice"):
        return _choice_reasons(calc, system)
    s = calc["systems"][system]
    sc = s["scenarios"]
    h = sc["historical"]
    name = NAMES[system]
    verdict = s["rule_verdict"]
    if verdict == "YES":
        first = (f"Yes: irrigation pays off on this field with the {name}, with past weather, with the future climate "
                 "and with lower prices.")
    elif verdict == "MARGINAL":
        fails = [CASES[k] for k in CASES if sc[k]["npv_eur"] <= 0]
        first = f"Only in some cases: the {name} pays off with past weather, but not with {' or '.join(fails)}."
    else:
        first = "No: irrigation does not pay off on this field."
    # at most 3 reasons (schemas.FARMER_REASONS): the verdict, the investment and total profit, the payback
    if verdict == "NO" and system == calc_model.code_best_system(calc):
        second = f"The best of the three systems is the {name}: it costs {_eur(s['capex_eur'])} to install."
    else:
        second = f"The {name} costs {_eur(s['capex_eur'])} to install."
    npv = h["npv_eur"]
    if npv > 0:
        second += f" With past weather it makes a total profit of {_eur(npv)} over its life, in today's money."
    elif npv < 0:
        second += f" With past weather it would lose {_eur(-npv)} over its life, in today's money."
    payback, life = h.get("payback_years"), s.get("lifetime_years")
    if payback is not None and (life is None or payback <= life):
        third = f"It pays back in {_years(payback)}."
    else:
        third = "It does not pay back within the system's life."
    per_crop = h.get("per_crop") or {}
    if len(per_crop) > 1 and npv > 0:
        top = max(per_crop, key=lambda c: per_crop[c].get("share_of_total_benefit") or 0)
        third += f" Most of the profit comes from the {CROPS.get(top, top)}."
    return [first, second, third]


def code_caveats(trace: dict) -> list[str]:
    calc = trace.get("calculator") or {}
    inputs = calc.get("inputs") or {}
    rotation = inputs.get("rotation") or (trace.get("input") or {}).get("crops") or []
    given = inputs.get("typical_yields_t_ha") or {}
    out = []
    missing = [CROPS.get(c, c) for c in dict.fromkeys(rotation) if not given.get(c)]
    if missing:
        out.append(f"You gave no typical yield for {' or '.join(missing)}, so the standard yield for the crop was used.")
    if calc.get("system_choice"):
        out.append("The profit against growing the crop without water is only an upper estimate, so it is in the "
                   "details for your advisor.")
    out.append("Prices, costs and soil water are the values you approved; an advisor can check them on site.")
    return out


def code_sources(trace: dict) -> list[dict]:
    """Sources from the approved rows that carry a URL (the data's own, one per URL)."""
    out, seen = [], set()
    for row in (trace.get("approval") or {}).get("final") or []:
        url = row.get("url")
        if url and url not in seen:
            seen.add(url)
            out.append({"title": row["label"], "url": url})
    return out


# ---------------------------------------------------------------- cleanup

def _filter(answer: dict, sources: list[Any], water_source: str | None = None
            ) -> tuple[dict, list[dict], int, int, bool]:
    """(kept reasons and caveats, removed sentences, removed characters, all characters,
    first sentence of the first reason removed). A sentence goes when it holds a number no tool
    result backs, or contradicts the farmer's water source (eval v4 case 12)."""
    kept: dict[str, list[str]] = {"reasons": [], "caveats": []}
    removed, cut, total, first_removed = [], 0, 0, False
    for field in ("reasons", "caveats"):
        for i, item in enumerate(answer[field]):
            bad = guardrails.ungrounded_spans(item, *sources)
            wrong_water = guardrails.water_source_problems(item, water_source)
            keep = []
            for j, (a, b) in enumerate(sentence_spans(item)):
                total += b - a
                numbers = [n["text"] for n in bad if a <= n["start"] < b]
                water = [w["phrase"] for w in wrong_water if a <= w["start"] < b]
                if numbers or water:
                    cut += b - a
                    removed.append({"field": field, "item": i, "sentence": item[a:b], "numbers": numbers,
                                    "water_source": water})
                    first_removed = first_removed or (field == "reasons" and i == 0 and j == 0)
                else:
                    keep.append(item[a:b])
            if keep:
                kept[field].append(" ".join(keep))
    return kept, removed, cut, total, first_removed


def clean_answer(final: Any, calc: dict, sources: list[Any], trace: dict) -> tuple[dict, dict]:
    """(the answer to show, the log for `trace["answer_cleanup"]`) after the second failed check.
    `calc` must be the calculator result on the approval in force."""
    water = guardrails.given_water_source(trace)
    answer, _ = guardrails.check_consistency(final, calc, sources, water_source=water)
    system, verdict, recommended = code_choice(answer, calc)
    record = {"agent_answer": copy.deepcopy(final), "removed": [], "removed_sources": [], "removed_share": 0.0,
              "text_by_code": False, "why": None}
    why, kept = None, {"reasons": [], "caveats": []}
    if answer is None:
        why = "the answer did not match the schema"
    else:
        kept, record["removed"], cut, total, first_removed = _filter(answer, sources, water)
        record["removed_share"] = round(cut / total, 3) if total else 1.0
        if answer["verdict"] != verdict or answer["recommended_system"] != recommended:
            why = "the agent's verdict or system was not the code's, so its text argued for something else"
        elif first_removed:
            why = "the first reason (the verdict sentence) had a number code could not match or contradicted the water source"
        elif record["removed_share"] > 0.5:
            why = "more than half of the text had numbers code could not match"
        elif not kept["reasons"]:
            why = "no reason was left"
    good, dropped = [], []
    for s in (answer or {}).get("sources") or []:
        (dropped if guardrails.source_problems([s], sources) else good).append(s)
    record["removed_sources"] = dropped
    shown = {"verdict": verdict, "recommended_system": recommended, "reasons": kept["reasons"],
             "caveats": kept["caveats"][:6], "sources": good or code_sources(trace)}
    if why is None and guardrails.check_consistency(shown, calc, sources, water_source=water)[1]:
        why = "the text left after removing sentences still failed the check"
    if why:
        shown.update(reasons=code_reasons(calc, system), caveats=code_caveats(trace))
        record.update(text_by_code=True, why=why)
    return shown, record


def code_answer(calc: dict, trace: dict, why: str) -> tuple[dict, dict]:
    """Code's own answer when the agent gave none: after a second escalation request without a
    code trigger (real use 2026-12-03, Valencia rotation). Same verdict and text as `clean_answer`
    writes, logged with `escalation_refused`."""
    system, verdict, recommended = code_choice(None, calc)
    shown = {"verdict": verdict, "recommended_system": recommended, "reasons": code_reasons(calc, system),
             "caveats": code_caveats(trace), "sources": code_sources(trace)}
    record = {"agent_answer": None, "removed": [], "removed_sources": [], "removed_share": 0.0,
              "text_by_code": True, "why": why, "escalation_refused": True}
    return shown, record
