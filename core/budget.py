"""Usage logging and the hard spending stop for every Anthropic API call.

Every model call in the app, the evals and the injection screen goes through
`BudgetedClient` (get one from `make_client()`):

1. Before the call: spend so far (summed from `usage_log.csv`) plus a per-call
   reserve must stay at or below the cap, otherwise `BudgetExceeded` is raised
   and no request is sent.
2. After the call: the response's `usage` is priced and appended to the log as
   `timestamp, model, input_tokens, output_tokens, web_searches, cost_usd`
   (SPEC section 8). `.claude/statusline.py` sums `cost_usd` from the same file.

The cap comes from `BUDGET_CAP_USD` and can never exceed `HARD_CAP_USD` ($9.00):
the $10 key is shared, so set e.g. 4.50 per machine when two people run the app.

`input_tokens` in the log is every prompt token the request processed
(uncached + cache writes + cache reads); `cost_usd` prices each kind at its own rate.
"""
from __future__ import annotations

import csv
import os
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent

HARD_CAP_USD = 9.00
DEFAULT_CAP_USD = 9.00
LOG_COLUMNS = ["timestamp", "model", "input_tokens", "output_tokens", "web_searches", "cost_usd"]

# Anthropic first-party prices, USD per million tokens. Source: Claude API pricing
# table (claude-api skill, cached 2026-11-03), matching SPEC section 10.
# Web search: $10 per 1,000 searches.
WEB_SEARCH_USD = 10.00 / 1000


@dataclass(frozen=True)
class ModelPrice:
    input: float
    output: float
    cache_read_mult: float = 0.1  # cache reads, as a multiple of the input rate
    cache_write_5m_mult: float = 1.25
    cache_write_1h_mult: float = 2.0
    # Haiku 5.5 has a second rate card for prompts above 100K tokens.
    long_threshold: int | None = None
    long_input: float | None = None
    long_output: float | None = None

    def rates(self, prompt_tokens: int) -> tuple[float, float]:
        if self.long_threshold is not None and prompt_tokens > self.long_threshold:
            return self.long_input, self.long_output  # type: ignore[return-value]
        return self.input, self.output


PRICES: dict[str, ModelPrice] = {
    "claude-haiku-5-5": ModelPrice(
        input=0.10, output=0.50, long_threshold=100_000, long_input=0.50, long_output=2.50
    ),
    # Sonnet 5.5 cache reads are $0.10 per MTok (0.05x input).
    "claude-sonnet-5-5": ModelPrice(input=2.00, output=10.00, cache_read_mult=0.05),
    # Possible server-side refusal fallback target for Sonnet 5.5 (judge).
    "claude-sonnet-5": ModelPrice(input=2.00, output=10.00),
}
# Unknown models are priced at the most expensive known rate, so a surprise model
# can only over-count spend, never under-count it.
_CONSERVATIVE = max(PRICES.values(), key=lambda p: p.output)

# Worst realistic cost of one call. The stop fires when spend + reserve would cross the cap.
RESERVE_USD: dict[str, float] = {"claude-haiku-5-5": 0.02, "claude-sonnet-5-5": 0.30}
DEFAULT_RESERVE_USD = 0.30

_LOG_LOCK = threading.Lock()


class BudgetExceeded(RuntimeError):
    """Raised before a call that would take spend past the cap."""

    def __init__(self, spent: float, cap: float, model: str):
        self.spent, self.cap, self.model = spent, cap, model
        super().__init__(
            f"API budget reached: ${spent:.2f} spent of ${cap:.2f} cap "
            f"(next {model} call blocked). Raise BUDGET_CAP_USD only if the team agrees; "
            f"it can never exceed ${HARD_CAP_USD:.2f}."
        )


class MissingKey(RuntimeError):
    pass


def price_for(model: str) -> ModelPrice:
    if model in PRICES:
        return PRICES[model]
    for name, price in PRICES.items():  # tolerate suffixed IDs, e.g. "claude-haiku-5-5-xyz"
        if model.startswith(name + "-"):
            return price
    return _CONSERVATIVE


def cap_usd() -> float:
    """Spending cap for this machine: BUDGET_CAP_USD, clamped to [0, HARD_CAP_USD]."""
    raw = os.environ.get("BUDGET_CAP_USD", "").strip()
    try:
        cap = float(raw) if raw else DEFAULT_CAP_USD
    except ValueError:
        cap = DEFAULT_CAP_USD
    return max(0.0, min(cap, HARD_CAP_USD))


def log_path() -> Path:
    override = os.environ.get("RAINCHECK_USAGE_LOG")
    return Path(override) if override else PROJECT_ROOT / "usage_log.csv"


def _get(obj: Any, name: str, default: Any = 0) -> Any:
    if obj is None:
        return default
    if isinstance(obj, dict):
        value = obj.get(name, default)
    else:
        value = getattr(obj, name, default)
    return default if value is None else value


def usage_counts(usage: Any) -> dict[str, int]:
    """Token and search counts from an SDK `Usage` object or an equivalent dict."""
    uncached = int(_get(usage, "input_tokens"))
    cache_read = int(_get(usage, "cache_read_input_tokens"))
    cache_write_total = int(_get(usage, "cache_creation_input_tokens"))
    breakdown = _get(usage, "cache_creation", None)
    write_1h = int(_get(breakdown, "ephemeral_1h_input_tokens"))
    write_5m = cache_write_total - write_1h if breakdown is not None else cache_write_total
    server = _get(usage, "server_tool_use", None)
    return {
        "uncached": uncached,
        "cache_read": cache_read,
        "cache_write_5m": max(0, write_5m),
        "cache_write_1h": write_1h,
        "prompt_total": uncached + cache_read + cache_write_total,
        "output": int(_get(usage, "output_tokens")),
        "web_searches": int(_get(server, "web_search_requests")),
    }


def cost_usd(model: str, usage: Any) -> float:
    """Price one response's usage in USD."""
    c = usage_counts(usage)
    price = price_for(model)
    in_rate, out_rate = price.rates(c["prompt_total"])
    per_token_in = in_rate / 1_000_000
    cost = (
        c["uncached"] * per_token_in
        + c["cache_read"] * per_token_in * price.cache_read_mult
        + c["cache_write_5m"] * per_token_in * price.cache_write_5m_mult
        + c["cache_write_1h"] * per_token_in * price.cache_write_1h_mult
        + c["output"] * out_rate / 1_000_000
        + c["web_searches"] * WEB_SEARCH_USD
    )
    return round(cost, 6)


def spent_usd(path: Path | None = None) -> float:
    """Total cost_usd logged on this machine."""
    path = path or log_path()
    if not path.exists():
        return 0.0
    total = 0.0
    with path.open(newline="") as f:
        for row in csv.DictReader(f):
            try:
                total += float(row.get("cost_usd") or 0)
            except ValueError:
                continue
    return round(total, 6)


def remaining_usd(path: Path | None = None) -> float:
    return max(0.0, round(cap_usd() - spent_usd(path), 6))


def check_can_spend(model: str, path: Path | None = None) -> None:
    """Raise BudgetExceeded if one more call to `model` could cross the cap."""
    spent, cap = spent_usd(path), cap_usd()
    reserve = RESERVE_USD.get(model, DEFAULT_RESERVE_USD)
    if spent + reserve > cap:
        raise BudgetExceeded(spent, cap, model)


def record(model: str, usage: Any, path: Path | None = None) -> float:
    """Append one row for this response and return its cost in USD."""
    path = path or log_path()
    c = usage_counts(usage)
    cost = cost_usd(model, usage)
    row = {
        "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "model": model,
        "input_tokens": c["prompt_total"],
        "output_tokens": c["output"],
        "web_searches": c["web_searches"],
        "cost_usd": f"{cost:.6f}",
    }
    with _LOG_LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        new_file = not path.exists() or path.stat().st_size == 0
        with path.open("a", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=LOG_COLUMNS)
            if new_file:
                writer.writeheader()
            writer.writerow(row)
    return cost


class BudgetedClient:
    """Wraps an `anthropic.Anthropic` client so every call is checked and logged."""

    def __init__(self, client: Any, log: Path | None = None):
        self._client = client
        self._log = log

    def create(self, **kwargs: Any) -> tuple[Any, float]:
        """`messages.create` (or `beta.messages.create` when `betas` is passed).

        Returns `(response, cost_usd)`. Raises `BudgetExceeded` without calling
        the API when the cap would be crossed.
        """
        model = kwargs["model"]
        check_can_spend(model, self._log)
        if kwargs.get("betas"):
            response = self._client.beta.messages.create(**kwargs)
        else:
            response = self._client.messages.create(**kwargs)
        billed_model = getattr(response, "model", None) or model
        cost = record(billed_model, response.usage, self._log)
        return response, cost


def _streamlit_secret(name: str) -> str | None:
    try:
        import streamlit as st

        value = st.secrets.get(name)
    except Exception:
        return None
    return str(value) if value is not None else None


def _env_file() -> Path:
    return Path(os.environ.get("RAINCHECK_ENV_FILE") or PROJECT_ROOT / ".env")


def load_settings(env_file: Path | None = None) -> None:
    """Load `.env` with python-dotenv (never printed; existing variables win) and, when
    deployed, copy `BUDGET_CAP_USD` from Streamlit secrets so `cap_usd()` sees it."""
    from dotenv import load_dotenv

    load_dotenv(env_file if env_file is not None else _env_file())
    if "BUDGET_CAP_USD" not in os.environ:
        cap = _streamlit_secret("BUDGET_CAP_USD")
        if cap:
            os.environ["BUDGET_CAP_USD"] = cap


def setting(name: str, env_file: Path | None = None) -> str | None:
    """A setting from the environment (after `.env`) or Streamlit secrets; empty is None."""
    load_settings(env_file)
    return os.environ.get(name) or _streamlit_secret(name) or None


def make_client(env_file: Path | None = None, **client_kwargs: Any) -> BudgetedClient:
    """The only supported way to get an Anthropic client in this project.

    Loads `.env` with python-dotenv (never printed), falls back to Streamlit
    secrets when deployed, and passes the key explicitly so the SDK never picks
    up a key meant for Claude Code or Codex.
    """
    import anthropic

    key = setting("RAINCHECK_ANTHROPIC_KEY", env_file)
    if not key:
        raise MissingKey(
            "RAINCHECK_ANTHROPIC_KEY is not set: add it to .env locally or to Streamlit secrets when deployed."
        )
    client_kwargs.setdefault("max_retries", 2)
    client_kwargs.setdefault("timeout", 120.0)
    return BudgetedClient(anthropic.Anthropic(api_key=key, **client_kwargs))
