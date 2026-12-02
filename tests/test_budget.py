import csv
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from core import budget

STATUSLINE = Path(__file__).resolve().parent.parent / ".claude" / "statusline.py"


def usage(input_tokens=0, output_tokens=0, cache_read=0, cache_write=0, write_1h=None, searches=0):
    u = {
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "cache_read_input_tokens": cache_read,
        "cache_creation_input_tokens": cache_write,
        "server_tool_use": {"web_search_requests": searches},
    }
    if write_1h is not None:
        u["cache_creation"] = {
            "ephemeral_1h_input_tokens": write_1h,
            "ephemeral_5m_input_tokens": cache_write - write_1h,
        }
    return u


# --- pricing ---------------------------------------------------------------

def test_haiku_cost_plain():
    # 1M in at $0.10 + 1M out at $0.50
    assert budget.cost_usd("claude-haiku-5-5", usage(1_000_000 // 10, 1_000_000 // 10)) == pytest.approx(0.06)


def test_sonnet_cost_plain():
    # 10k in at $2/M = 0.02, 2k out at $10/M = 0.02
    assert budget.cost_usd("claude-sonnet-5-5", usage(10_000, 2_000)) == pytest.approx(0.04)


def test_haiku_cache_read_and_write_rates():
    u = usage(input_tokens=1_000, cache_read=10_000, cache_write=4_000)
    expected = (1_000 * 0.10 + 10_000 * 0.10 * 0.1 + 4_000 * 0.10 * 1.25) / 1e6
    assert budget.cost_usd("claude-haiku-5-5", u) == pytest.approx(expected)


def test_one_hour_cache_writes_cost_double():
    u = usage(cache_write=3_000, write_1h=1_000)
    expected = (2_000 * 2.00 * 1.25 + 1_000 * 2.00 * 2.0) / 1e6
    assert budget.cost_usd("claude-sonnet-5-5", u) == pytest.approx(expected)


def test_sonnet_cache_reads_at_ten_cents_per_million():
    assert budget.cost_usd("claude-sonnet-5-5", usage(cache_read=1_000_000)) == pytest.approx(0.10)


def test_web_search_costs_one_cent_each():
    assert budget.cost_usd("claude-haiku-5-5", usage(searches=3)) == pytest.approx(0.03)


def test_haiku_long_prompt_uses_second_rate_card():
    u = usage(input_tokens=150_000, output_tokens=1_000)
    expected = 150_000 * 0.50 / 1e6 + 1_000 * 2.50 / 1e6
    assert budget.cost_usd("claude-haiku-5-5", u) == pytest.approx(expected)


def test_long_rate_card_counts_cached_tokens_toward_threshold():
    u = usage(input_tokens=10_000, cache_read=95_000)
    expected = (10_000 * 0.50 + 95_000 * 0.50 * 0.1) / 1e6
    assert budget.cost_usd("claude-haiku-5-5", u) == pytest.approx(expected)


def test_unknown_model_is_priced_conservatively():
    u = usage(10_000, 2_000)
    assert budget.cost_usd("claude-mystery-9", u) >= budget.cost_usd("claude-sonnet-5-5", u)


def test_suffixed_model_id_matches_base_price():
    u = usage(10_000, 2_000)
    assert budget.cost_usd("claude-haiku-5-5-preview", u) == budget.cost_usd("claude-haiku-5-5", u)


def test_sdk_usage_object_is_accepted():
    from anthropic.types import Usage

    sdk_usage = Usage(input_tokens=10_000, output_tokens=2_000)
    assert budget.cost_usd("claude-sonnet-5-5", sdk_usage) == pytest.approx(0.04)


# --- log -------------------------------------------------------------------

def test_record_writes_spec_columns(isolated_budget):
    cost = budget.record("claude-haiku-5-5", usage(1_000, 200, cache_read=500, searches=1))
    rows = list(csv.DictReader(isolated_budget.open()))
    assert list(rows[0].keys()) == budget.LOG_COLUMNS
    assert rows[0]["model"] == "claude-haiku-5-5"
    assert rows[0]["input_tokens"] == "1500"
    assert rows[0]["output_tokens"] == "200"
    assert rows[0]["web_searches"] == "1"
    assert float(rows[0]["cost_usd"]) == pytest.approx(cost)


def test_spent_sums_rows(isolated_budget):
    assert budget.spent_usd() == 0.0
    a = budget.record("claude-haiku-5-5", usage(10_000, 1_000))
    b = budget.record("claude-sonnet-5-5", usage(10_000, 1_000))
    assert budget.spent_usd() == pytest.approx(a + b)
    assert len(list(csv.DictReader(isolated_budget.open()))) == 2


def test_statusline_reads_our_log(tmp_path):
    log = tmp_path / "usage_log.csv"
    budget.record("claude-sonnet-5-5", usage(100_000, 10_000), path=log)  # $0.30
    out = subprocess.run(
        [sys.executable, str(STATUSLINE)],
        input=json.dumps({"workspace": {"project_dir": str(tmp_path)}}),
        capture_output=True, text=True, timeout=10,
    ).stdout
    assert "API $0.30/" in out


# --- cap -------------------------------------------------------------------

def test_cap_defaults_to_nine(monkeypatch):
    assert budget.cap_usd() == 9.00


def test_cap_from_env(monkeypatch):
    monkeypatch.setenv("BUDGET_CAP_USD", "4.50")
    assert budget.cap_usd() == 4.50


@pytest.mark.parametrize("raw", ["10", "25.0", "1e9"])
def test_cap_never_exceeds_hard_stop(monkeypatch, raw):
    monkeypatch.setenv("BUDGET_CAP_USD", raw)
    assert budget.cap_usd() == budget.HARD_CAP_USD


def test_bad_cap_value_falls_back_to_default(monkeypatch):
    monkeypatch.setenv("BUDGET_CAP_USD", "lots")
    assert budget.cap_usd() == budget.DEFAULT_CAP_USD


def test_check_blocks_when_spend_reaches_cap(monkeypatch):
    monkeypatch.setenv("BUDGET_CAP_USD", "0.30")
    budget.record("claude-sonnet-5-5", usage(100_000, 10_000))  # $0.30
    with pytest.raises(budget.BudgetExceeded):
        budget.check_can_spend("claude-haiku-5-5")


def test_check_blocks_inside_reserve(monkeypatch):
    monkeypatch.setenv("BUDGET_CAP_USD", "0.35")
    budget.record("claude-sonnet-5-5", usage(100_000, 10_000))  # $0.30 spent, $0.05 left
    budget.check_can_spend("claude-haiku-5-5")  # reserve 0.02 fits
    with pytest.raises(budget.BudgetExceeded):
        budget.check_can_spend("claude-sonnet-5-5")  # reserve 0.30 does not


def test_remaining(monkeypatch):
    monkeypatch.setenv("BUDGET_CAP_USD", "1.00")
    budget.record("claude-sonnet-5-5", usage(100_000, 10_000))
    assert budget.remaining_usd() == pytest.approx(0.70)


# --- client wrapper --------------------------------------------------------

class FakeMessages:
    def __init__(self, model="claude-haiku-5-5"):
        self.calls = []
        self.model = model

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(model=self.model, usage=usage(20_000, 1_000), content=[])


class FakeAnthropic:
    def __init__(self, model="claude-haiku-5-5"):
        self.messages = FakeMessages(model)
        self.beta = SimpleNamespace(messages=FakeMessages(model))


def test_budgeted_client_records_each_call(isolated_budget):
    inner = FakeAnthropic()
    client = budget.BudgetedClient(inner)
    response, cost = client.create(model="claude-haiku-5-5", max_tokens=100, messages=[])
    assert len(inner.messages.calls) == 1
    assert cost == pytest.approx(budget.cost_usd("claude-haiku-5-5", usage(20_000, 1_000)))
    assert budget.spent_usd() == pytest.approx(cost)


def test_budgeted_client_routes_betas_to_beta_endpoint():
    inner = FakeAnthropic(model="claude-sonnet-5-5")
    client = budget.BudgetedClient(inner)
    client.create(model="claude-sonnet-5-5", max_tokens=100, messages=[], betas=["x"])
    assert len(inner.beta.messages.calls) == 1 and not inner.messages.calls


def test_budgeted_client_prices_the_model_that_answered(isolated_budget):
    inner = FakeAnthropic(model="claude-sonnet-5-5")  # e.g. a fallback served the request
    _, cost = budget.BudgetedClient(inner).create(model="claude-haiku-5-5", max_tokens=1, messages=[])
    assert cost == pytest.approx(budget.cost_usd("claude-sonnet-5-5", usage(20_000, 1_000)))
    assert next(csv.DictReader(isolated_budget.open()))["model"] == "claude-sonnet-5-5"


def test_budgeted_client_refuses_without_calling_api(monkeypatch):
    monkeypatch.setenv("BUDGET_CAP_USD", "0.01")
    inner = FakeAnthropic()
    with pytest.raises(budget.BudgetExceeded):
        budget.BudgetedClient(inner).create(model="claude-haiku-5-5", max_tokens=1, messages=[])
    assert inner.messages.calls == []


def test_make_client_passes_key_explicitly(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "must-not-be-used")
    client = budget.make_client(env_file=tmp_path / "missing.env")
    assert client._client.api_key == "test-key-not-real"


def test_make_client_without_key_fails_clearly(tmp_path, monkeypatch):
    monkeypatch.delenv("RAINCHECK_ANTHROPIC_KEY")
    with pytest.raises(budget.MissingKey):
        budget.make_client(env_file=tmp_path / "missing.env")


# ---------------------------------------------------------------- settings for the UI (Block 4)

def test_setting_reads_the_env_file_and_conftest_keeps_the_real_one_out(tmp_path, monkeypatch):
    from core import budget as b
    assert b.setting("RAINCHECK_DEMO_PASSCODE") is None  # conftest: empty, real .env never loaded
    env = tmp_path / "app.env"
    env.write_text("RAINCHECK_DEMO_PASSCODE=from-file\n")
    monkeypatch.delenv("RAINCHECK_DEMO_PASSCODE")
    monkeypatch.setenv("RAINCHECK_ENV_FILE", str(env))
    assert b.setting("RAINCHECK_DEMO_PASSCODE") == "from-file"


def test_load_settings_keeps_an_explicit_cap(monkeypatch):
    from core import budget as b
    monkeypatch.setenv("BUDGET_CAP_USD", "1.00")
    b.load_settings()
    assert b.cap_usd() == 1.00
