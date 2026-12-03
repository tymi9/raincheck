"""Locations whose weather is already downloaded: the offer when Open-Meteo's free tier is used up.

Open-Meteo counts a 30-year request as about 780 calls, so one new location uses about 3,000 of the
5,000-an-hour and 10,000-a-day free limits. When a download is still refused after its one retry, the run
stops (`agent.tools.WEATHER_LIMIT`) and the page lists the eval pins below whose weather history and climate
projection are all in the disk cache (`core.http`), as one-click buttons. A pin counts as ready only if every
request a run would make there is a cache hit, so a click never downloads weather. The check runs the real
weather client on the cache alone (`http.cache_only_fetch`), so it always asks for what a run would ask for.

The deployed app starts with an empty cache, so the pins' responses ship in `data/weather_seed/`, which the
cache reader falls back to. `python -m ui.ready seed` rebuilds it from the local cache. The 30-year history
window moves on 15 January (`weather.history_window`): from then on the seed's history no longer matches and
the pins drop out of the offer until an analysis at each pin has downloaded the new window and the seed is
rebuilt. The climate projection's request does not depend on the date.
"""
from __future__ import annotations

import os
import shutil
import sys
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


class SeedError(RuntimeError):
    """The seed cannot be built: a pin's weather is not in the cache."""


def _requests(lat: float, lon: float, *, today: date | None,
              fetch: Callable[..., dict]) -> tuple[bool, list[str]]:
    """Whether a run at this pin needs no download, and the cache files its requests read."""
    misses: list[str] = []
    files: list[str] = []

    def counted(url: str, params: Any = None, **kw: Any) -> dict:
        files.append(f"{http.cache_key(url, params)}.json.gz")
        r = fetch(url, params, **kw)
        if not r.get("ok"):
            misses.append(url)
        return r

    history = weather.get_history(lat, lon, today=today, fetch=counted)
    if not history.get("ok"):
        return False, files
    projection = weather.get_projection(lat, lon, history["monthly"], fetch=counted)
    return bool(projection.get("ok")) and not misses, files


def location_ready(lat: float, lon: float, *, today: date | None = None,
                   fetch: Callable[..., dict] = http.cache_only_fetch) -> bool:
    """True when the weather history and the climate projection at this pin need no download."""
    return _requests(lat, lon, today=today, fetch=fetch)[0]


def pin_files(*, today: date | None = None, fetch: Callable[..., dict] = http.cache_only_fetch) -> dict[str, list[str]]:
    """The cache files a run at each ready pin reads, {pin name: [file name, ...]}."""
    out = {}
    for p in EVAL_PINS:
        ok, files = _requests(p["lat"], p["lon"], today=today, fetch=fetch)
        if ok:
            out[p["name"]] = files
    return out


def build_seed(*, today: date | None = None) -> dict:
    """Copy the responses the eval pins read from the cache (or the seed) into the seed folder and remove
    the seed's other responses. Refuses, changing nothing, when a pin's weather is not cached."""
    needed = pin_files(today=today)
    missing = [p["name"] for p in EVAL_PINS if p["name"] not in needed]
    if missing:
        raise SeedError("not in the cache: " + ", ".join(missing) + ". Run an analysis there first "
                        "(it downloads the weather), then build the seed again.")
    cache, seed = http._cache_dir(), http._seed_dir()
    seed.mkdir(parents=True, exist_ok=True)
    wanted = sorted({f for files in needed.values() for f in files})
    for name in wanted:
        if (cache / name).exists() and cache.resolve() != seed.resolve():
            shutil.copyfile(cache / name, seed / name)
    removed = sorted(p.name for p in seed.glob("*.json.gz") if p.name not in wanted)
    for name in removed:
        (seed / name).unlink()
    size = sum((seed / name).stat().st_size for name in wanted)
    return {"files": len(wanted), "removed": removed, "bytes": size, "seed": str(seed)}


def ready_locations(*, today: date | None = None, fetch: Callable[..., dict] = http.cache_only_fetch,
                    max_age_s: float = MAX_AGE_S) -> list[dict]:
    """The eval pins that are ready now (see `location_ready`), each {name, lat, lon}."""
    key = (today or date.today(), fetch, os.environ.get("RAINCHECK_CACHE_DIR"), os.environ.get("RAINCHECK_SEED_DIR"))
    hit = _memo.get(key)
    if hit and max_age_s > 0 and time.monotonic() - hit[0] < max_age_s:
        return [dict(p) for p in hit[1]]
    found = [dict(p) for p in EVAL_PINS if location_ready(p["lat"], p["lon"], today=today, fetch=fetch)]
    _memo[key] = (time.monotonic(), found)
    return [dict(p) for p in found]


if __name__ == "__main__":
    # python -m ui.ready seed: rebuild data/weather_seed/ from the cache; python -m ui.ready: list the ready pins
    if sys.argv[1:] == ["seed"]:
        try:
            r = build_seed()
        except SeedError as e:
            raise SystemExit(f"Seed not built, {e}")
        print(f"{r['files']} responses ({r['bytes'] / 1e6:.2f} MB) in {r['seed']}; removed {len(r['removed'])}")
    else:
        for p in ready_locations(max_age_s=0):
            print(p["name"])
