"""Structured objects shared by the agent loop, the UI and the eval checks.

Started in Block 2C (the eval checks validate final answers against `FinalAnswer`);
Block 3 adds the approval request and tool input schemas.
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Verdict = Literal["YES", "NO", "MARGINAL", "SYSTEM_CHOICE"]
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


# What the farmer reads of a final answer (eval v4: about 250 words, clarity 3 on 12 of 13 answers):
# at most 3 reasons and the first 3 caveats, about 120 words. Caveats are most important first; the
# full list (and any reason after the third) is shown only in the advisor details.
FARMER_REASONS = 3
FARMER_CAVEATS = 3
FARMER_WORDS = 120
FARMER_WORDS_MAX = 140  # "about 120": the eval check `answer_length` allows up to this


def farmer_part(final: dict) -> tuple[list[str], list[str]]:
    """(reasons, caveats) the farmer reads on the result page."""
    return list(final.get("reasons") or [])[:FARMER_REASONS], list(final.get("caveats") or [])[:FARMER_CAVEATS]


def advisor_only(final: dict) -> tuple[list[str], list[str]]:
    """(reasons, caveats) shown only in the advisor details."""
    return list(final.get("reasons") or [])[FARMER_REASONS:], list(final.get("caveats") or [])[FARMER_CAVEATS:]


def farmer_words(final: dict) -> int:
    reasons, caveats = farmer_part(final)
    return sum(len(str(x).split()) for x in reasons + caveats)


class FinalAnswer(BaseModel):
    """Input of the `submit_final_answer` tool (plan item 9). Numbers in `reasons` and
    `caveats` must match the calculator output (plan item 7)."""
    model_config = ConfigDict(extra="forbid")
    verdict: Verdict
    recommended_system: SystemKey | None
    reasons: list[str] = Field(min_length=1, max_length=5)
    caveats: list[str] = Field(default_factory=list, max_length=6)
    sources: list[SourceRef] = Field(default_factory=list)


class ApprovalRequest(BaseModel):
    """What the farmer sees at the approval gate (SPEC section 5 step 3).

    `rows` are built by code from tool results and sourced defaults; the agent only
    chooses the crop price source. `flags` marks unusual values by assumption id
    (price outside 0.3x-3x of the default). `notes` carries read-only context, such
    as the yield calibration status. The calculator runs only with the id of an
    approved request (review guideline: no calculation without approval)."""
    model_config = ConfigDict(extra="forbid")
    assumptions_id: str
    rows: list[Assumption]
    flags: dict[str, str] = Field(default_factory=dict)
    notes: list[str] = Field(default_factory=list)


PriceChoice = Literal["official", "web_search", "default"]


class CropPriceChoice(BaseModel):
    """The agent's choice of price source for one crop (input of request_user_approval)."""
    model_config = ConfigDict(extra="forbid")
    crop: Literal["maize", "potato", "sugar_beet"]
    choice: PriceChoice
    finding_id: str | None = None
