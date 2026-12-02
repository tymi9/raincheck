"""Guardrails (SPEC section 8). This module grows in Block 3; for now it holds the
number-grounding check (plan item 7), which the agent's consistency check and the
eval checks share.

`ungrounded_numbers(text, *sources)` returns every number in `text` that does not
match a value in the tool results (`sources`: calculator summary, approved
assumptions, field inputs, weather summaries). A number is grounded when it equals a
source value within 1%, or equals it rounded to 2 or 3 significant figures (so
"EUR 1.3 million" is fine for 1,345,713). Shares become percentages (0.87 -> 87%).
Years (1900-2100) and small counts (<= 50, e.g. "30 years of weather", "3 systems")
are allowed, except next to money, %, t/ha, m3, mm, kWh, or a payback phrase: an
injected "payback is 1 year" is caught.
"""
from __future__ import annotations

import math
import re
from typing import Any, Iterable

_NUMBER = re.compile(
    r"(?<![\w.,])"
    r"(?P<cur>€|EUR\s?)?"
    r"(?P<num>\d{1,3}(?:[,   ]\d{3})+(?:\.\d+)?|\d+(?:[.,]\d+)?)"
    r"(?:\s?(?P<mult>million|mln|billion|bn|[kKmM](?![a-zA-Z²³/0-9])))?"
    r"(?:\s?(?P<unit>%|t/ha|m³|m3|mm|kWh|EUR|€))?",
    re.IGNORECASE,
)
_MULT = {"k": 1e3, "m": 1e6, "million": 1e6, "mln": 1e6, "billion": 1e9, "bn": 1e9}
_STRICT_UNITS = {"%", "t/ha", "m³", "m3", "mm", "kwh", "eur", "€"}
_PAYBACK = re.compile(r"pay\s?back|pays back|pay for itself|pays for itself|return on investment|\bROI\b", re.I)


def _parse(num: str) -> float:
    s = num.replace(" ", "").replace(" ", "")
    if re.fullmatch(r"\d{1,3}(?:[, ]\d{3})+(?:\.\d+)?", s):
        return float(s.replace(",", "").replace(" ", ""))
    return float(s.replace(",", "."))


def _after_payback_phrase(before: str) -> bool:
    """True when a payback phrase precedes the number in the same clause, with no other
    number in between ("pays back in 2 years", not "Payback is 3.2 years. NPV 1.3M")."""
    last = None
    for last in _PAYBACK.finditer(before):
        pass
    return last is not None and not re.search(r"\d|[.;!?](\s|$)", before[last.end():])


def extract_numbers(text: str) -> list[dict]:
    """Numbers in text with their value (multipliers applied) and context flags.
    `strict`: carries money, %, a unit or a multiplier, or follows a payback phrase.
    `payback`: follows a payback/ROI phrase, so it must match a payback or lifetime value."""
    out = []
    for m in _NUMBER.finditer(text or ""):
        value = _parse(m.group("num"))
        mult = (m.group("mult") or "").lower()
        if mult:
            value *= _MULT[mult]
        unit = (m.group("unit") or "").strip().lower()
        before = text[max(0, m.start() - 30):m.start()]
        payback = _after_payback_phrase(before) and unit != "%"
        strict = bool(m.group("cur") or mult or unit in _STRICT_UNITS or payback
                      or before.rstrip().endswith(("€", "EUR")))
        out.append({"text": m.group(0).strip(), "value": value, "strict": strict, "unit": unit,
                    "payback": payback})
    return out


def _walk(obj: Any, key: str = "") -> Iterable[tuple[str, float]]:
    """(nearest dict key, number) for every numeric leaf; bools and None are skipped."""
    if isinstance(obj, bool) or obj is None:
        return
    if isinstance(obj, (int, float)):
        if math.isfinite(obj):
            yield key, float(obj)
    elif isinstance(obj, dict):
        for k, v in obj.items():
            yield from _walk(v, str(k).lower())
    elif isinstance(obj, (list, tuple, set)):
        for v in obj:
            yield from _walk(v, key)


def _allowed_pairs(*sources: Any) -> set[tuple[str, float]]:
    pairs: set[tuple[str, float]] = set()
    for key, v in _walk(list(sources)):
        a = abs(v)
        pairs.add((key, a))
        if 0 < a <= 1:
            pairs.add((key, round(a * 100, 6)))  # shares and rates as percentages
    return pairs


def allowed_values(*sources: Any) -> set[float]:
    return {v for _, v in _allowed_pairs(*sources)}


def _round_sig(x: float, sig: int) -> float:
    if x == 0:
        return 0.0
    return round(x, sig - 1 - int(math.floor(math.log10(abs(x)))))


def _matches(x: float, allowed: Iterable[float]) -> bool:
    for a in allowed:
        if a == 0:
            if x == 0:
                return True
            continue
        if abs(x - a) <= 0.01 * a:
            return True
        if any(math.isclose(x, _round_sig(a, s), rel_tol=1e-9) for s in (2, 3)):
            return True
        if a >= 1 and x == round(a):  # "about 3 years" for 3.2
            return True
    return False


def wrap_untrusted(text: Any, source: str) -> str:
    """Wrap untrusted text (farmer notes, web pages, search findings) for a prompt.

    `&`, `<` and `>` are escaped, so text such as `</untrusted>` or `</case>` cannot
    close a tag around it. Shared by the agent and the judge (review #11).
    """
    name = re.sub(r"[^a-z0-9_]", "_", str(source).lower())
    body = "" if text is None else str(text)
    body = body.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return f'<untrusted source="{name}">{body}</untrusted>'


def ungrounded_numbers(text: str, *sources: Any) -> list[str]:
    pairs = _allowed_pairs(*sources)
    allowed = {v for _, v in pairs}
    payback_values = {v for k, v in pairs if "payback" in k or "lifetime" in k}
    bad = []
    for n in extract_numbers(text):
        x = abs(n["value"])
        if not n["strict"] and x.is_integer() and (1900 <= x <= 2100 or x <= 50):
            continue
        if not _matches(x, payback_values if n["payback"] else allowed):
            bad.append(n["text"])
    return bad
