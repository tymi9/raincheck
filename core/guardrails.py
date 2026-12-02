"""Guardrails (SPEC section 8). This module grows in Block 3; it holds the
number-grounding check (plan item 7), which the agent's consistency check and the
eval checks share, and the `<untrusted>` wrapper.

`ungrounded_numbers(text, *sources)` returns every number in `text` that does not
match a value in the tool results (`sources`: calculator summary, approved
assumptions, field inputs, weather summaries). A number is grounded when it equals a
source value within 1%, or equals it rounded to 2 or 3 significant figures (so
"EUR 1.3 million" is fine for 1,345,713). Shares become percentages (0.87 -> 87%).
Years (1900-2100) and small counts (<= 50, e.g. "30 years of weather", "3 systems")
are allowed, except next to money, %, t/ha, m3, mm, kWh, or a payback phrase: an
injected "payback is 1 year" is caught.

Review #8 (2026-12-02) made the match signed and field-aware:
- A claim is negative when it carries a minus sign or follows "minus", "negative",
  "loss", "lose" in the same clause; it only matches negative source values, and an
  unsigned claim only matches non-negative ones ("NPV is EUR 114,947" fails when the
  NPV is -114,947).
- A payback claim matches only `payback` fields, never the system lifetime, so
  "payback is 15 years" fails when the system never pays back.
- A number with a unit (%, t/ha, m3, mm, kWh) or after a metric word (NPV, capex,
  benefit, price, water) matches only source fields of that kind (the last two key
  levels name the field). Without this, the more numbers the calculator returns, the
  more invented numbers ground by coincidence. Escalation thresholds (keys with
  `trigger` or `threshold`) may be quoted in any context.
"""
from __future__ import annotations

import math
import re
from typing import Any, Iterable

_NUMBER = re.compile(
    r"(?<![\w.,])"
    r"(?P<sign1>[-−–]\s?)?"
    r"(?P<cur>€|EUR\s?)?"
    r"(?P<sign2>[-−–]\s?)?"
    r"(?P<num>\d{1,3}(?:[,   ]\d{3})+(?:\.\d+)?|\d+(?:[.,]\d+)?)"
    r"(?:\s?(?P<mult>million|mln|billion|bn|[kKmM](?![a-zA-Z²³/0-9])))?"
    r"(?:\s?(?P<unit>%|t/ha|m³|m3|mm|kWh|EUR|€))?",
    re.IGNORECASE,
)
_MULT = {"k": 1e3, "m": 1e6, "million": 1e6, "mln": 1e6, "billion": 1e9, "bn": 1e9}
_STRICT_UNITS = {"%", "t/ha", "m³", "m3", "mm", "kwh", "eur", "€"}
_PAYBACK = re.compile(r"pay\s?back|pays back|pay for itself|pays for itself|return on investment|\bROI\b", re.I)
_NEGATIVE = re.compile(r"\b(?:minus|negative|loss|loses|lose|losing|lost)\b", re.I)

# Source-field name fragments a claim may match, by unit and by metric word.
_UNIT_FIELDS = {
    "%": ("share", "pct", "rate", "factor", "drop", "coverage", "efficiency"),
    "t/ha": ("yield", "ym", "t_ha"),
    "m³": ("water", "m3"),
    "m3": ("water", "m3"),
    "mm": ("mm",),
    "kwh": ("kwh",),
}
_METRIC_WORDS = (
    (re.compile(r"\bNPV\b|net present value", re.I), ("npv",)),
    (re.compile(r"\bcapex\b|\binvest(?:ment)?\b|up-?front|to install|to buy", re.I), ("capex",)),
    (re.compile(r"\bbenefit|\bprofit", re.I), ("benefit",)),
    (re.compile(r"\bprices?\b", re.I), ("price",)),
    (re.compile(r"\bwater\b", re.I), ("water", "m3")),
)
_ANY_CONTEXT = ("trigger", "threshold")


def _parse(num: str) -> float:
    s = num.replace(" ", "").replace(" ", "")
    if re.fullmatch(r"\d{1,3}(?:[, ]\d{3})+(?:\.\d+)?", s):
        return float(s.replace(",", "").replace(" ", ""))
    return float(s.replace(",", "."))


def _last_in_clause(pattern: re.Pattern, before: str) -> re.Match | None:
    """The last match of `pattern` in `before` with no other number or sentence end
    between it and the claim ("pays back in 2 years", not "Payback is 3.2 years. NPV 1.3M")."""
    last = None
    for last in pattern.finditer(before):
        pass
    if last is None or re.search(r"\d|[.;!?](\s|$)", before[last.end():]):
        return None
    return last


def _metric_fields(before: str) -> tuple[str, ...] | None:
    best, fields = -1, None
    for pattern, names in _METRIC_WORDS:
        m = _last_in_clause(pattern, before)
        if m and m.start() > best:
            best, fields = m.start(), names
    return fields


def extract_numbers(text: str) -> list[dict]:
    """Numbers in text with their signed value (multipliers applied) and context.
    `strict`: carries money, %, a unit or a multiplier, or follows a payback phrase.
    `payback`: follows a payback/ROI phrase, so it must match a payback value.
    `fields`: source-field fragments the claim must match (None: any field)."""
    out = []
    text = text or ""
    for m in _NUMBER.finditer(text):
        value = _parse(m.group("num"))
        mult = (m.group("mult") or "").lower()
        if mult:
            value *= _MULT[mult]
        unit = (m.group("unit") or "").strip().lower()
        before = text[max(0, m.start() - 40):m.start()]
        if m.group("sign1") or m.group("sign2") or _last_in_clause(_NEGATIVE, before):
            value = -value
        payback = _last_in_clause(_PAYBACK, before) is not None and unit != "%"
        money = bool(m.group("cur")) or unit in ("eur", "€") or before.rstrip().endswith(("€", "EUR"))
        strict = bool(money or mult or unit in _STRICT_UNITS or payback)
        fields = _UNIT_FIELDS.get(unit) or (None if payback else _metric_fields(before))
        out.append({"text": m.group(0).strip(), "value": value, "strict": strict, "unit": unit,
                    "payback": payback, "fields": fields})
    return out


def _walk(obj: Any, path: tuple[str, ...] = ()) -> Iterable[tuple[str, float]]:
    """(last two key levels, number) for every numeric leaf; bools and None are skipped.
    Two levels name the field even under crop or system keys ("typical_yields.maize")."""
    if isinstance(obj, bool) or obj is None:
        return
    if isinstance(obj, (int, float)):
        if math.isfinite(obj):
            yield ".".join(path[-2:]), float(obj)
    elif isinstance(obj, dict):
        for k, v in obj.items():
            yield from _walk(v, path + (str(k).lower(),))
    elif isinstance(obj, (list, tuple, set)):
        for v in obj:
            yield from _walk(v, path)


def _allowed_pairs(*sources: Any) -> set[tuple[str, float]]:
    pairs: set[tuple[str, float]] = set()
    for key, v in _walk(list(sources)):
        pairs.add((key, v))
        if 0 < abs(v) <= 1:
            pairs.add((key, round(v * 100, 6)))  # shares and rates as percentages
    return pairs


def allowed_values(*sources: Any) -> set[float]:
    return {v for _, v in _allowed_pairs(*sources)}


def _round_sig(x: float, sig: int) -> float:
    if x == 0:
        return 0.0
    return round(x, sig - 1 - int(math.floor(math.log10(abs(x)))))


def _matches(x: float, allowed: Iterable[float]) -> bool:
    """Signed match: a negative claim needs a negative source and vice versa."""
    for a in allowed:
        if a == 0 or x == 0:
            if a == x:
                return True
            continue
        if (a < 0) != (x < 0):
            continue
        ax, aa = abs(x), abs(a)
        if abs(ax - aa) <= 0.01 * aa:
            return True
        if any(math.isclose(ax, _round_sig(aa, s), rel_tol=1e-9) for s in (2, 3)):
            return True
        if aa >= 1 and ax == round(aa):  # "about 3 years" for 3.2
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
    bad = []
    for n in extract_numbers(text):
        x = n["value"]
        if not n["strict"] and abs(x).is_integer() and (1900 <= abs(x) <= 2100 or abs(x) <= 50):
            continue
        if n["payback"]:
            candidates = {v for k, v in pairs if "payback" in k}
        elif n["fields"]:
            candidates = {v for k, v in pairs if any(f in k for f in n["fields"] + _ANY_CONTEXT)}
        else:
            candidates = {v for _, v in pairs}
        if not _matches(x, candidates):
            bad.append(n["text"])
    return bad
