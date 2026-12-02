"""Replay files for the app (data/demo_runs) and the builder's integrity check. Offline."""
import copy
import json
from pathlib import Path

import pytest

from agent import loop
from evals.scripted_client import ScriptedClient
from fakes import make_services
from ui import demo_runs

ROOT = Path(__file__).resolve().parent.parent
POZNAN = {"lat": 52.41, "lon": 16.93, "ha": 40, "crops": ["potato"], "water_source": "well"}


def test_committed_demo_runs_are_the_v2_runs_with_a_full_series():
    runs = demo_runs.load_demo_runs()
    assert [r["case_id"][:2] for r in runs] == ["01", "02", "07", "12", "16"]
    for r in runs:
        saved = json.loads((ROOT / r["source"] / f"{r['case_id']}.json").read_text())["trace"]
        assert r["trace"] == saved and r["label"] and r["model"] == "claude-haiku-5-5"
        calc = r["trace"]["calculator"]
        assert (r["series"] is None) == (calc is None)
        if calc:
            for scen in ("historical", "future", "low_price"):
                for system, s in calc["systems"].items():
                    assert len(r["series"][scen][system]) == s["scenarios"][scen]["n_seasons"]


def finished_run():
    state = loop.start_run(POZNAN, client=ScriptedClient(), model="scripted", services=make_services(),
                           screen_notes_with_model=False)
    state = loop.resume_after_approval(state, approved=True)
    assert state.status == "done"
    return json.loads(json.dumps(state.trace, default=str)), json.loads(json.dumps(state.ctx.calc_full["series"]))


def test_rebuild_reproduces_the_series_of_a_run():
    trace, series = finished_run()
    assert demo_runs.rebuild_series(trace, services=make_services()) == series


def test_rebuild_refuses_a_trace_whose_calculator_was_changed_or_not_approved():
    trace, _ = finished_run()
    tampered = copy.deepcopy(trace)
    tampered["calculator"]["systems"]["drip"]["capex_eur"] += 1
    with pytest.raises(ValueError, match="differs"):
        demo_runs.rebuild_series(tampered, services=make_services())
    unapproved = copy.deepcopy(trace)
    unapproved["approval"]["approved"] = False
    with pytest.raises(ValueError, match="no approved assumptions"):
        demo_runs.rebuild_series(unapproved, services=make_services())


def test_no_calculator_means_no_series():
    assert demo_runs.rebuild_series({"calculator": None}) is None
