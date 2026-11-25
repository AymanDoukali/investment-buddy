"""The output contracts of the prompts (docs/decisions.md, 2026-11-25): what an LLM answer pasted back must hold.

The prompt shows the same contract in a compact TypeScript-like notation (prompts/<contract>.md); tests/test_research.py
checks that the two name the same fields. Unknown fields are refused, every list and text is bounded."""

from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Level = Literal["low", "medium", "high"]


def _text(n: int):
    return Annotated[str, Field(min_length=1, max_length=n)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Source(_Strict):
    id: _text(20)
    url: Annotated[str, Field(pattern=r"^https?://\S+$", max_length=500)]
    title: _text(200)
    published: date | None


class Claim(_Strict):
    text: _text(300)
    kind: Literal["fact", "interpretation", "hypothesis"]
    src: list[str]


class FieldTrigger(_Strict):
    field: _text(60)  # a field of the pack tables, or close
    op: Literal["<", "<=", ">", ">="]
    value: float
    why: _text(200)


class ManualTrigger(_Strict):
    manual: _text(200)  # a condition Python cannot measure: shown as a reminder


Trigger = FieldTrigger | ManualTrigger


class Scenario(_Strict):
    case: Literal["bear", "base", "bull"]
    p: float = Field(ge=0, le=1)
    price: float = Field(gt=0)  # at the horizon, in the listing currency
    driver: _text(200)


class FairValue(_Strict):
    low: float = Field(gt=0)
    high: float = Field(gt=0)

    @model_validator(mode="after")
    def ordered(self) -> "FairValue":
        if self.low > self.high:
            raise ValueError("fair_value.low is above fair_value.high")
        return self


class Forecast(_Strict):
    horizon_months: int = Field(ge=1, le=36)
    currency: _text(10)
    scenarios: list[Scenario] = Field(min_length=3, max_length=3)
    p_beat_benchmark: float = Field(ge=0, le=1)
    fair_value: FairValue
    base_rate: _text(200)

    @model_validator(mode="after")
    def coherent(self) -> "Forecast":
        by = {s.case: s for s in self.scenarios}
        if set(by) != {"bear", "base", "bull"}:
            raise ValueError("the scenarios are one bear, one base and one bull")
        if abs(sum(s.p for s in self.scenarios) - 1) > 0.01:
            raise ValueError("the probabilities of the scenarios do not add up to 1")
        if not by["bear"].price <= by["base"].price <= by["bull"].price:
            raise ValueError("the scenario prices are not ordered bear <= base <= bull")
        return self


class Thesis(_Strict):
    variant_view: _text(300)
    why_now: _text(300)
    priced_in: _text(300)


class Risk(_Strict):
    text: _text(200)
    p: Level
    impact: Level
    src: list[str]


class Decision(_Strict):
    action: Literal["BUY", "WATCH", "AVOID", "HOLD", "ADD", "TRIM", "EXIT"]
    conviction: Level
    max_buy_price: float | None = Field(gt=0)
    why: _text(400)
    entry_conditions: list[Trigger] = Field(max_length=3)
    kill_criteria: list[Trigger] = Field(min_length=1, max_length=3)
    review_by: date

    @model_validator(mode="after")
    def price_only_to_buy(self) -> "Decision":
        if self.max_buy_price is not None and self.action not in ("BUY", "ADD", "WATCH"):
            raise ValueError(f"max_buy_price is for BUY, ADD or WATCH, not {self.action}")
        return self


class DeepDive(_Strict):
    thesis: Thesis
    evidence: list[Claim] = Field(max_length=8)
    risks: list[Risk] = Field(max_length=5)
    pre_mortem: _text(300)
    forecast: Forecast
    decision: Decision
    kpis_to_watch: list[_text(100)] = Field(max_length=4)


class Conflict(_Strict):
    field: _text(60)
    pack_value: _text(200)  # the figure of the pack and the one found, each with a few words of context
    found_value: _text(200)
    src: _text(20)


class _Envelope(_Strict):
    contract: _text(40)
    pack_id: Annotated[str, Field(pattern=r"^[0-9a-f]{16}$")]
    as_of: date
    web_search_used: bool
    language: Literal["fr", "en"]
    sources: list[Source] = Field(max_length=30)
    data_conflicts: list[Conflict] = Field(max_length=10)
    missing: list[_text(200)] = Field(max_length=10)


class DeepDiveAnswer(_Envelope):
    result: DeepDive


CONTRACTS = {"deep_dive": DeepDiveAnswer}  # the contract name (before the version) -> the model of its answer
