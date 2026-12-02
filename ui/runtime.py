"""Factories the app uses for the paid client and the data services. Tests replace
them with the scripted client and fake services (no API, no network)."""
from __future__ import annotations

from typing import Any

from agent.tools import Services, live_services
from core import budget


def make_client() -> Any:
    return budget.make_client()


def make_services(client: Any) -> Services:
    return live_services(search_client=client)
