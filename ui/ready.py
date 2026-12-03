"""Locations whose weather is already downloaded: the offer when Open-Meteo's free tier is used up.

Open-Meteo counts a 30-year request as about 780 calls, so one new location uses about 3,000 of the
5,000-an-hour and 10,000-a-day free limits. When a download is still refused after its one retry, the run
stops (`agent.tools.WEATHER_LIMIT`) and the page lists the eval pins below whose weather history and climate
projection are all in the disk cache (`core.http`), as one-click buttons. A pin counts as ready only if every
request a run would make there is a cache hit, so a click never downloads weather. The check runs the real
weather client on the cache alone (`http.cache_only_fetch`), so it always asks for what a run would ask for.
"""
from __future__ import annotations

import os
import time
from datetime import date
from typing import Any, Callable

from core import http, weather

# The valid eval pins (evals/cases.yaml), in the order they are offered.
EVAL_PINS = (
    {"name": "Poznań, Poland", "lat": 52.41, "lon": 16.93},
    {"name": "Słupsk, Poland", "lat": 54.46, "lon": 17.03},
    {"name": "Valladolid, Spain", "lat": 41.65, "lon": -4.72},
    {"name": "Oviedo, Spain", "lat": 43.36, "lon": -5.85},
    {"name": "Toledo, Spain", "lat": 39.86, "lon": -4.02},
    {"name": "Andalusia, Spain", "lat": 37.6, "lon": -5.0},
)
NOTHING_READY = "The free weather service has reached its limit for now. Please try again later."
MAX_AGE_S = 600.0  # the check reads up to 12 cached responses: keep its answer for 10 minutes

_memo: dict[tuple, tuple[float, list[dict]]] = {}


def location_ready(lat: float, lon: float, *, today: date | None = None,
                   fetch: Callable[..., dict] = http.cache_only_fetch) -> bool:
    """True when the weather history and the climate projection at this pin need no download."""
    misses: list[str] = []

    def counted(url: str, params: Any = None, **kw: Any) -> dict:
        r = fetch(url, params, **kw)
        if not r.get("ok"):
            misses.append(url)
        return r

    history = weather.get_history(lat, lon, today=today, fetch=counted)
    if not history.get("ok"):
        return False
    projection = weather.get_projection(lat, lon, history["monthly"], fetch=counted)
    return bool(projection.get("ok")) and not misses


def ready_locations(*, today: date | None = None, fetch: Callable[..., dict] = http.cache_only_fetch,
                    max_age_s: float = MAX_AGE_S) -> list[dict]:
    """The eval pins that are ready now (see `location_ready`), each {name, lat, lon}."""
    key = (today or date.today(), fetch, os.environ.get("RAINCHECK_CACHE_DIR"))
    hit = _memo.get(key)
    if hit and max_age_s > 0 and time.monotonic() - hit[0] < max_age_s:
        return [dict(p) for p in hit[1]]
    found = [dict(p) for p in EVAL_PINS if location_ready(p["lat"], p["lon"], today=today, fetch=fetch)]
    _memo[key] = (time.monotonic(), found)
    return [dict(p) for p in found]
