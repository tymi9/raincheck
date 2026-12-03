"""Eval v4 case 1 wrote "best annualised result": the agent read keys such as
`best_system_by_annualised_npv` in the calculator result. The agent's view of the calculator now
names nothing the farmer must not read (the plain_language check's terms): `best_system`, no
annualised total profit, and "investment per year" for the capital charge. The calculator's own
keys stay for the UI, the advisor details and the evals. No network, no API."""
import json
import re

from agent import loop, prompts, tools
from evals import checks
from evals.scripted_client import ScriptedClient
from fakes import make_services
from test_loop import POZNAN
from test_rainfed_baseline import dry_trace  # noqa: F401  (fixture)


def _strings(obj):
    """Every key and string in obj, with underscores read as spaces ("annual_capital_charge" -> "capital charge")."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield str(k).replace("_", " ")
            yield from _strings(v)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            yield from _strings(v)
    elif isinstance(obj, str):
        yield obj.replace("_", " ")


LEAKED = re.compile(r"annuali[sz]|capital charge", re.I)  # what reached an answer, or would (checks.JARGON terms)


def jargon(obj):
    """Other technical keys (npv_eur, capex_eur, scenarios, p90) stay: the prompt names them and forbids
    writing them, and no v4 answer did."""
    return sorted({m.group(0).lower() for s in _strings(obj) for m in LEAKED.finditer(s)})


def poznan_trace():
    state = loop.start_run(POZNAN, client=ScriptedClient(), model="scripted", services=make_services())
    return loop.auto_approve(state, "auto").trace


def test_the_agents_view_has_no_annualised_or_capital_charge():
    calc = poznan_trace()["calculator"]
    view = tools.calc_view(calc)
    assert jargon(view) == []
    assert "annualis" not in json.dumps(view).lower()
    assert view["best_system"] == calc["best_system_by_annualised_npv"]


def test_the_system_choice_view_says_investment_per_year(dry_trace):  # noqa: F811
    calc = dry_trace["calculator"]
    view = tools.calc_view(calc)
    assert jargon(view) == []
    for key, s in view["systems"].items():
        assert s["investment_per_year_eur"] == calc["systems"][key]["annual_capital_charge_eur"]


def test_the_calculator_tool_result_the_agent_reads_is_plain():
    t = poznan_trace()
    [call] = [c for c in t["tool_calls"] if c["name"] == "calculate_irrigation_roi"]
    assert call["ok"]
    view = tools.calc_view(t["calculator"])
    assert "annualis" not in json.dumps(view).lower() and "capital charge" not in " ".join(_strings(view))


def test_the_leaked_terms_are_plain_language_failures():
    assert all(checks.JARGON.search(x) for x in ("best annualised result", "the capital charge"))


def test_the_prompt_names_best_system_not_the_annualised_key():
    assert "best_system_by_annualised_npv" not in prompts.SYSTEM_PROMPT
    assert "best_system" in prompts.SYSTEM_PROMPT
