"""Structured objects shared by the agent loop, the UI and the eval checks.

Started in Block 2C (the eval checks validate final answers against `FinalAnswer`);
Block 3 adds the approval request and tool input schemas.
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Verdict = Literal["YES", "NO", "MARGINAL"]
SystemKey = Literal["drip", "hose_reel", "center_pivot"]

# Where an assumption's value came from (plan item 8). Only `default_unverified`
# triggers escalation.
AssumptionStatus = Literal["live_api", "web_search", "farmer_provided", "default_sourced", "default_unverified"]
ASSUMPTION_STATUSES: tuple[str, ...] = AssumptionStatus.__args__


class SourceRef(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1)
    url: str | None = None


class Assumption(BaseModel):
    """One row of the approval table. Ids: `crop_price.<crop>`, `typical_yield.<crop>`,
    `electricity_price`, `water_price`, `field_ha`, `discount_rate`, `capex_ha.<system>`,
    `fixed_capex`, `s0_mm`, `soil_capacity_mm`. Every id must map to a calculator input
    (evals/checks.py `CALC_INPUT_FOR` / `CALC_INPUT_PREFIX`; review #10)."""
    model_config = ConfigDict(extra="forbid")
    id: str
    label: str
    value: float
    unit: str
    status: AssumptionStatus
    source: str
    url: str | None = None


class FinalAnswer(BaseModel):
    """Input of the `submit_final_answer` tool (plan item 9). Numbers in `reasons` and
    `caveats` must match the calculator output (plan item 7)."""
    model_config = ConfigDict(extra="forbid")
    verdict: Verdict
    recommended_system: SystemKey | None
    reasons: list[str] = Field(min_length=1, max_length=5)
    caveats: list[str] = Field(default_factory=list, max_length=6)
    sources: list[SourceRef] = Field(default_factory=list)
