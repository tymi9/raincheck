"""The app with the scripted agent and cached data: free and offline (no API key, no network).

For screenshots and click-throughs of the live screens (form, approval, results, system choice)
without spending the budget. Fields whose weather is in `data/cache/` work (the eval cases'
fields, e.g. Poznań 52.41, 16.93 and Valladolid 41.65, -4.72); others fall back to defaults.

    RAINCHECK_ENV_FILE=/nonexistent RAINCHECK_DEMO_PASSCODE=local-screens \
        .venv/bin/python -m streamlit run evals/scripted_app.py --server.port 8503

`RAINCHECK_ENV_FILE` pointing at a missing file keeps `.env` (and its key) out of the process.
"""
from __future__ import annotations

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

runtime.make_client = ScriptedClient
runtime.make_services = lambda client: live_services(search_client=client, fetch=run_evals.offline_fetch,
                                                     today=run_evals.DRY_RUN_TODAY)
runpy.run_path(str(ROOT / "app.py"), run_name="__main__")
