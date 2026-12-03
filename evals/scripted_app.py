"""The app with the scripted agent and cached data: free and offline (no API key, no network).

For screenshots and click-throughs of the live screens (form, approval, results, system choice)
without spending the budget. Fields whose weather is in `data/cache/` work (the eval cases'
fields, e.g. Poznań 52.41, 16.93 and Valladolid 41.65, -4.72); others fall back to defaults.

    RAINCHECK_ENV_FILE=/nonexistent RAINCHECK_DEMO_PASSCODE=local-screens \
        .venv/bin/python -m streamlit run evals/scripted_app.py --server.port 8503

`RAINCHECK_ENV_FILE` pointing at a missing file keeps `.env` (and its key) out of the process.
`RAINCHECK_SIMULATE_WEATHER_LIMIT=1`: a field whose weather is not cached gets Open-Meteo's 429 (free tier
used up), to see the limit screen and the ready-location buttons without spending the real limit.
"""
from __future__ import annotations

import os
import runpy
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent.tools import live_services  # noqa: E402
from evals import run_evals  # noqa: E402
from evals.scripted_client import ScriptedClient  # noqa: E402
from ui import runtime  # noqa: E402

from core import weather  # noqa: E402


def fetch(url, params=None, **kw):
    r = run_evals.offline_fetch(url, params, **kw)
    if not r["ok"] and os.environ.get("RAINCHECK_SIMULATE_WEATHER_LIMIT") and url in (weather.ARCHIVE_URL,
                                                                                    weather.CLIMATE_URL):
        return {"ok": False, "error": "HTTP 429: Hourly API request limit exceeded (simulated)", "status": 429}
    return r


runtime.make_client = ScriptedClient
runtime.make_services = lambda client: live_services(search_client=client, fetch=fetch, today=run_evals.DRY_RUN_TODAY)
runpy.run_path(str(ROOT / "app.py"), run_name="__main__")
