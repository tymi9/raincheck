"""Shared HTTP layer for the data clients: timeout, one retry, disk cache, no exceptions.

Every call returns a dict: `{"ok": True, "data": ..., "cached": bool}` or
`{"ok": False, "error": "...", "status": int | None}`, so a failing data source
becomes a tool result the agent can react to instead of a crash (SPEC section 6).

The cache key is the full request (URL + sorted params). Successful responses are
stored gzipped in `data/cache/` (gitignored); errors are never cached. A miss there falls
back to `data/weather_seed/` (tracked, read only): the eval pins' weather, so a fresh
deploy can offer them when the weather service's free limit is used up (`ui.ready`).
Failure injection for evals happens one level up, in the agent's tool dispatch.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import os
import time
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import urlencode

import requests

CACHE_DIR = Path(__file__).resolve().parent.parent / "data" / "cache"
SEED_DIR = Path(__file__).resolve().parent.parent / "data" / "weather_seed"
DEFAULT_TIMEOUT_S = 10.0
RETRY_PAUSE_S = 1.0
USER_AGENT = "RainCheck/0.1 (irrigation feasibility course project)"

Params = dict[str, Any] | Iterable[tuple[str, Any]]


def _param_items(params: Params | None) -> list[tuple[str, str]]:
    if not params:
        return []
    items = params.items() if isinstance(params, dict) else params
    out = []
    for key, value in items:
        if isinstance(value, (list, tuple)):
            out.extend((key, str(v)) for v in value)
        else:
            out.append((key, str(value)))
    return out


def cache_key(url: str, params: Params | None = None) -> str:
    query = urlencode(sorted(_param_items(params)))
    return hashlib.sha256(f"{url}?{query}".encode()).hexdigest()


def _cache_dir() -> Path:
    override = os.environ.get("RAINCHECK_CACHE_DIR")
    return Path(override) if override else CACHE_DIR


def _seed_dir() -> Path:
    override = os.environ.get("RAINCHECK_SEED_DIR")
    return Path(override) if override else SEED_DIR


def _read_cache(key: str) -> Any | None:
    """The cached response, else the seed's (read only), else None."""
    for directory in (_cache_dir(), _seed_dir()):
        path = directory / f"{key}.json.gz"
        if not path.exists():
            continue
        try:
            with gzip.open(path, "rt", encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            continue
    return None


def _write_cache(key: str, data: Any) -> None:
    directory = _cache_dir()
    directory.mkdir(parents=True, exist_ok=True)
    tmp = directory / f"{key}.json.gz.tmp"
    with gzip.open(tmp, "wt", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(tmp, directory / f"{key}.json.gz")


def _api_error(data: Any) -> str | None:
    """Open-Meteo reports errors as {"error": true, "reason": "..."}."""
    if isinstance(data, dict) and data.get("error") is True:
        return str(data.get("reason") or "API reported an error")
    return None


def fetch_json(
    url: str,
    params: Params | None = None,
    *,
    timeout: float = DEFAULT_TIMEOUT_S,
    retries: int = 1,
    use_cache: bool = True,
    wait_on_429_s: float = 0.0,
) -> dict:
    """GET JSON with cache and one retry.

    `wait_on_429_s`: pause before retrying a rate-limited request (Open-Meteo's free
    tier answers multi-decade requests in quick succession with a per-minute 429).
    """
    key = cache_key(url, params)
    if use_cache:
        cached = _read_cache(key)
        if cached is not None:
            return {"ok": True, "data": cached, "cached": True}

    items = _param_items(params)
    last_error, last_status = "no attempt made", None
    for attempt in range(retries + 1):
        if attempt:
            time.sleep(max(RETRY_PAUSE_S, wait_on_429_s) if last_status == 429 else RETRY_PAUSE_S)
        try:
            resp = requests.get(url, params=items, timeout=timeout, headers={"User-Agent": USER_AGENT})
        except requests.Timeout:
            last_error, last_status = f"timed out after {timeout:g} s", None
            continue
        except requests.RequestException as exc:
            last_error, last_status = f"connection failed: {type(exc).__name__}", None
            continue

        last_status = resp.status_code
        try:
            data = resp.json()
        except ValueError:
            data = None
        if resp.status_code == 200 and data is not None and not _api_error(data):
            if use_cache:
                _write_cache(key, data)
            return {"ok": True, "data": data, "cached": False}

        reason = _api_error(data) or (resp.text or "")[:200].strip() or "empty response"
        last_error = f"HTTP {resp.status_code}: {reason}"
        if 400 <= resp.status_code < 500 and resp.status_code != 429:
            break  # the request itself is wrong; retrying will not help
    return {"ok": False, "error": last_error, "status": last_status}


def cache_only_fetch(url: str, params: Params | None = None, **_: Any) -> dict:
    """`fetch_json` from the disk cache alone: never the network. A miss is a failure
    (status None), so a caller can tell whether a request would need a download."""
    cached = _read_cache(cache_key(url, params))
    if cached is None:
        return {"ok": False, "error": "not in the cache", "status": None}
    return {"ok": True, "data": cached, "cached": True}
