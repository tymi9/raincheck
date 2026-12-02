import pytest
import requests

from core import http


class FakeResponse:
    def __init__(self, status=200, payload=None, text=""):
        self.status_code = status
        self._payload = payload
        self.text = text

    def json(self):
        if self._payload is None:
            raise ValueError("no json")
        return self._payload


@pytest.fixture(autouse=True)
def tmp_cache(tmp_path, monkeypatch):
    monkeypatch.setenv("RAINCHECK_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(http, "RETRY_PAUSE_S", 0)
    return tmp_path / "cache"


def script(monkeypatch, *outcomes):
    calls = []

    def fake_get(url, params=None, timeout=None, headers=None):
        calls.append({"url": url, "params": params, "timeout": timeout})
        outcome = outcomes[min(len(calls) - 1, len(outcomes) - 1)]
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr(http.requests, "get", fake_get)
    return calls


def test_success_is_cached(monkeypatch, tmp_cache):
    calls = script(monkeypatch, FakeResponse(200, {"x": 1}))
    first = http.fetch_json("https://example.org/a", {"b": 2, "a": 1})
    second = http.fetch_json("https://example.org/a", {"a": 1, "b": 2})  # same request, other order
    assert first == {"ok": True, "data": {"x": 1}, "cached": False}
    assert second == {"ok": True, "data": {"x": 1}, "cached": True}
    assert len(calls) == 1
    assert len(list(tmp_cache.glob("*.json.gz"))) == 1


def test_different_params_are_different_cache_entries(monkeypatch):
    calls = script(monkeypatch, FakeResponse(200, {"x": 1}))
    http.fetch_json("https://example.org/a", {"geo": ["PL", "ES"]})
    http.fetch_json("https://example.org/a", {"geo": ["PL"]})
    assert len(calls) == 2


def test_repeated_keys_are_sent_as_list(monkeypatch):
    calls = script(monkeypatch, FakeResponse(200, {}))
    http.fetch_json("https://example.org/a", {"geo": ["PL", "ES"], "lang": "EN"})
    assert calls[0]["params"] == [("geo", "PL"), ("geo", "ES"), ("lang", "EN")]


def test_timeout_retries_once_then_fails(monkeypatch):
    calls = script(monkeypatch, requests.Timeout(), requests.Timeout())
    result = http.fetch_json("https://example.org/a", timeout=3)
    assert result["ok"] is False and "timed out after 3 s" in result["error"]
    assert len(calls) == 2


def test_retry_recovers(monkeypatch):
    calls = script(monkeypatch, requests.ConnectionError(), FakeResponse(200, {"ok": 1}))
    assert http.fetch_json("https://example.org/a")["data"] == {"ok": 1}
    assert len(calls) == 2


def test_server_error_is_retried(monkeypatch):
    calls = script(monkeypatch, FakeResponse(503, None, "busy"), FakeResponse(503, None, "busy"))
    result = http.fetch_json("https://example.org/a")
    assert result == {"ok": False, "error": "HTTP 503: busy", "status": 503}
    assert len(calls) == 2


def test_client_error_is_not_retried(monkeypatch):
    calls = script(monkeypatch, FakeResponse(400, {"error": True, "reason": "Latitude must be in range"}))
    result = http.fetch_json("https://example.org/a")
    assert result["ok"] is False and "Latitude must be in range" in result["error"]
    assert len(calls) == 1


def test_rate_limit_is_retried(monkeypatch):
    calls = script(monkeypatch, FakeResponse(429, None, "slow down"), FakeResponse(200, {"a": 1}))
    assert http.fetch_json("https://example.org/a")["ok"] is True
    assert len(calls) == 2


def test_rate_limit_waits_before_retry(monkeypatch):
    pauses = []
    monkeypatch.setattr(http.time, "sleep", pauses.append)
    script(monkeypatch, FakeResponse(429, None, "Minutely API request limit exceeded"), FakeResponse(200, {"a": 1}))
    assert http.fetch_json("https://example.org/a", wait_on_429_s=61)["ok"] is True
    assert pauses == [61]


def test_timeout_retry_does_not_use_rate_limit_wait(monkeypatch):
    pauses = []
    monkeypatch.setattr(http.time, "sleep", pauses.append)
    script(monkeypatch, requests.Timeout(), FakeResponse(200, {"a": 1}))
    http.fetch_json("https://example.org/a", wait_on_429_s=61)
    assert pauses == [0]


def test_open_meteo_error_body_with_200_is_an_error(monkeypatch, tmp_cache):
    script(monkeypatch, FakeResponse(200, {"error": True, "reason": "bad"}))
    result = http.fetch_json("https://example.org/a")
    assert result["ok"] is False and "bad" in result["error"]
    assert not tmp_cache.exists() or not list(tmp_cache.glob("*.gz"))


def test_cache_can_be_bypassed(monkeypatch):
    calls = script(monkeypatch, FakeResponse(200, {"x": 1}))
    http.fetch_json("https://example.org/a", use_cache=False)
    http.fetch_json("https://example.org/a", use_cache=False)
    assert len(calls) == 2


def test_corrupt_cache_file_is_ignored(monkeypatch, tmp_cache):
    tmp_cache.mkdir(parents=True)
    (tmp_cache / f"{http.cache_key('https://example.org/a')}.json.gz").write_bytes(b"not gzip")
    calls = script(monkeypatch, FakeResponse(200, {"x": 1}))
    assert http.fetch_json("https://example.org/a")["data"] == {"x": 1}
    assert len(calls) == 1
