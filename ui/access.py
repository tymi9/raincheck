"""Who may start a paid live run (plan item 11, Block 4).

Live runs spend the shared API budget, so they need `RAINCHECK_DEMO_PASSCODE`
(from `.env` locally or Streamlit secrets when deployed). No passcode configured
means live mode is off and the app only replays saved runs: it fails closed.
One live run at a time per server process, and at most `LIVE_RUNS_PER_SESSION`
new analyses per browser session, keep the small deployed cap safe.
"""
from __future__ import annotations

import hmac
import threading

from core.budget import setting

LIVE_RUNS_PER_SESSION = 3
LIVE_LOCK = threading.Lock()  # module level: shared by every session in this process


def live_configured() -> bool:
    return bool(setting("RAINCHECK_DEMO_PASSCODE"))


def passcode_ok(entered: str | None) -> bool:
    expected = setting("RAINCHECK_DEMO_PASSCODE")
    if not expected or not entered:
        return False
    return hmac.compare_digest(str(entered).encode(), expected.encode())


def live_runs_left(used: int) -> int:
    return max(0, LIVE_RUNS_PER_SESSION - int(used))
