"""The deployed app starts with no weather cache (`data/cache/` is gitignored), so the eval pins' weather
ships in `data/weather_seed/`: the cached responses a run at each pin reads (the 30-year history and the
climate projection). The cache reader falls back to the seed, read only (downloads still go to the cache),
so the weather-limit screen offers the pins on a fresh deploy and a click downloads nothing.
`python -m ui.ready seed` rebuilds the seed from the local cache. The history window moves on 15 January,
which makes the history seed stale: the pins then drop out of the offer until the seed is rebuilt.
No network, no API."""
import gzip
import json
import os
import shutil
from datetime import date
from pathlib import Path

import pytest

from core import http, weather
from evals import run_evals
from ui import ready

SEED_DAY = date(2026, 12, 3)  # the day the seed was built: history window 1996-2025


@pytest.fixture
def no_network(monkeypatch):
    monkeypatch.setattr("requests.get", lambda *a, **k: pytest.fail("network"))


@pytest.fixture
def committed_seed(monkeypatch):
    """The repo's seed; the cache stays conftest's empty tmp dir, as on a fresh deploy."""
    monkeypatch.setenv("RAINCHECK_SEED_DIR", str(http.SEED_DIR))


def _put(directory: Path, key: str, data) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    with gzip.open(directory / f"{key}.json.gz", "wt", encoding="utf-8") as f:
        json.dump(data, f)


def _seed_files(directory: Path) -> list[str]:
    return sorted(p.name for p in directory.glob("*.json.gz"))


# ---------------------------------------------------------------- the cache reader

def test_tests_see_an_empty_seed_by_default():
    assert Path(os.environ["RAINCHECK_SEED_DIR"]) != http.SEED_DIR  # conftest: no test reads the repo seed unasked
    assert http._seed_dir() == Path(os.environ["RAINCHECK_SEED_DIR"])


def test_the_cache_reader_falls_back_to_the_seed_and_the_cache_wins(tmp_path, monkeypatch, no_network):
    seed = tmp_path / "seed"
    monkeypatch.setenv("RAINCHECK_SEED_DIR", str(seed))
    url, params = "https://x.example/a", {"latitude": 52.4}
    key = http.cache_key(url, params)
    assert http.cache_only_fetch(url, params)["ok"] is False

    _put(seed, key, {"from": "seed"})
    assert http.cache_only_fetch(url, params) == {"ok": True, "data": {"from": "seed"}, "cached": True}
    assert http.fetch_json(url, params) == {"ok": True, "data": {"from": "seed"}, "cached": True}

    http._write_cache(key, {"from": "cache"})
    assert http.fetch_json(url, params)["data"] == {"from": "cache"}
    assert (http._cache_dir() / f"{key}.json.gz").exists()
    with gzip.open(seed / f"{key}.json.gz", "rt", encoding="utf-8") as f:
        assert json.load(f) == {"from": "seed"}  # the seed is never written


# ---------------------------------------------------------------- the committed seed

def test_the_committed_seed_makes_every_eval_pin_ready(committed_seed, no_network):
    assert ready.ready_locations(today=SEED_DAY, max_age_s=0) == [dict(p) for p in ready.EVAL_PINS]


def test_a_run_at_a_seeded_pin_downloads_nothing(committed_seed, no_network):
    for pin in ready.EVAL_PINS:  # the weather client's own fetch (http.fetch_json), as in the app
        history = weather.get_history(pin["lat"], pin["lon"], today=SEED_DAY)
        assert history["ok"], pin["name"]
        assert weather.get_projection(pin["lat"], pin["lon"], history["monthly"])["ok"], pin["name"]


def test_the_seed_holds_exactly_what_the_pins_need(committed_seed):
    needed = ready.pin_files(today=SEED_DAY)
    assert set(needed) == {p["name"] for p in ready.EVAL_PINS}
    assert all(len(files) == 2 for files in needed.values())  # one history and one climate response each
    assert _seed_files(http.SEED_DIR) == sorted(f for files in needed.values() for f in files)
    assert (http.SEED_DIR / "README.md").exists()  # source and licence of the data


def test_the_dry_run_reads_the_seed_too(committed_seed, no_network):
    pin = ready.EVAL_PINS[2]
    history = weather.get_history(pin["lat"], pin["lon"], today=run_evals.DRY_RUN_TODAY, fetch=run_evals.offline_fetch)
    assert history["ok"]


@pytest.mark.parametrize("today, offered", [(date(2027, 1, 14), True), (date(2027, 1, 15), False)])
def test_when_the_history_window_moves_the_pins_drop_out_of_the_offer(committed_seed, no_network, today, offered):
    got = ready.ready_locations(today=today, max_age_s=0)
    assert got == ([dict(p) for p in ready.EVAL_PINS] if offered else [])


# ---------------------------------------------------------------- the seed command

def test_the_seed_command_copies_what_the_pins_need_and_drops_the_rest(tmp_path, monkeypatch, no_network):
    cache, seed = http._cache_dir(), tmp_path / "seed"
    monkeypatch.setenv("RAINCHECK_SEED_DIR", str(seed))
    cache.mkdir(parents=True, exist_ok=True)
    for f in http.SEED_DIR.glob("*.json.gz"):
        shutil.copyfile(f, cache / f.name)
    _put(cache, "unrelated", {"daily": {}})  # another location's download: not seeded
    _put(seed, "stale", {"daily": {}})  # last window's history: removed

    r = ready.build_seed(today=SEED_DAY)
    assert _seed_files(seed) == _seed_files(http.SEED_DIR)
    assert r["files"] == len(_seed_files(http.SEED_DIR)) and r["removed"] == ["stale.json.gz"]
    for name in _seed_files(seed):
        assert (seed / name).read_bytes() == (cache / name).read_bytes()


def test_the_seed_command_refuses_and_changes_nothing_when_a_pin_is_not_cached(tmp_path, monkeypatch, no_network):
    seed = tmp_path / "seed"
    monkeypatch.setenv("RAINCHECK_SEED_DIR", str(seed))
    _put(seed, "stale", {"daily": {}})
    with pytest.raises(ready.SeedError, match="Poznań, Poland"):
        ready.build_seed(today=SEED_DAY)
    assert _seed_files(seed) == ["stale.json.gz"]


def test_ready_locations_notice_a_different_seed(tmp_path, monkeypatch, no_network):
    monkeypatch.setenv("RAINCHECK_SEED_DIR", str(http.SEED_DIR))
    assert len(ready.ready_locations(today=SEED_DAY)) == len(ready.EVAL_PINS)
    monkeypatch.setenv("RAINCHECK_SEED_DIR", str(tmp_path / "empty"))
    assert ready.ready_locations(today=SEED_DAY) == []  # not the memo of the other seed
