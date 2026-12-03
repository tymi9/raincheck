"""Test isolation: no test may touch the real usage_log.csv, .env or the Anthropic API."""
import pytest


@pytest.fixture(autouse=True)
def isolated_budget(tmp_path, monkeypatch):
    log = tmp_path / "usage_log.csv"
    monkeypatch.setenv("RAINCHECK_USAGE_LOG", str(log))
    monkeypatch.delenv("BUDGET_CAP_USD", raising=False)
    monkeypatch.setenv("RAINCHECK_ANTHROPIC_KEY", "test-key-not-real")
    monkeypatch.setenv("RAINCHECK_CACHE_DIR", str(tmp_path / "http_cache"))
    monkeypatch.setenv("RAINCHECK_SEED_DIR", str(tmp_path / "weather_seed"))  # empty: tests ask for the repo seed
    monkeypatch.setenv("RAINCHECK_ENV_FILE", str(tmp_path / "no.env"))  # the real .env never loads in tests
    monkeypatch.setenv("RAINCHECK_DEMO_PASSCODE", "")  # empty = not configured (live mode off)
    monkeypatch.setenv("RAINCHECK_SAVE_RUNS", "")  # live runs are not written to disk
    return log
