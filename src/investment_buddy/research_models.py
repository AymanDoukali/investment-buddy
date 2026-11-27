"""The output contracts of the prompts (docs/decisions.md, 2026-11-25): what an LLM answer pasted back must hold.

The prompt shows the same contract in a compact TypeScript-like notation (prompts/<contract>.md); tests/test_research.py
checks that the two name the same fields. Unknown fields are refused. The length limits of texts and lists are NOT enforced
here (owner's decision, 2026-11-25: an answer is not refused for a text a few characters too long): they live in the JSON schema
(`json_schema_extra`) and `length_notes` flags every overflow, the answer being kept whole."""

from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Level = Literal["low", "medium", "high"]


def _text(n: int):
    return Annotated[str, Field(min_length=1, json_schema_extra={"maxLength": n})]


def _up_to(n: int, **kw):
    """A list of at most n items, a limit that is flagged and not enforced (see the module text)."""
    return Field(json_schema_extra={"maxItems": n}, **kw)


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Source(_Strict):
    id: _text(20)
    url: Annotated[str, Field(pattern=r"^https?://\S+$", json_schema_extra={"maxLength": 500})]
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
    entry_conditions: list[Trigger] = _up_to(3)
    kill_criteria: list[Trigger] = _up_to(3, min_length=1)
    review_by: date

    @model_validator(mode="after")
    def price_only_to_buy(self) -> "Decision":
        if self.max_buy_price is not None and self.action not in ("BUY", "ADD", "WATCH"):
            raise ValueError(f"max_buy_price is for BUY, ADD or WATCH, not {self.action}")
        return self


class DeepDive(_Strict):
    thesis: Thesis
    evidence: list[Claim] = _up_to(8)
    risks: list[Risk] = _up_to(5)
    pre_mortem: _text(300)
    forecast: Forecast
    decision: Decision
    kpis_to_watch: list[_text(100)] = _up_to(4)


class Surprise(_Strict):  # one figure of the results against what the market expected
    metric: _text(60)
    actual: _text(60)
    consensus: _text(60)
    src: list[str]


class AfterEarnings(_Strict):  # the advice on a stock, updated after its results: no new thesis, the decision and the forecast are redone
    vs_consensus: list[Surprise] = _up_to(5)
    guidance: Literal["raised", "kept", "cut", "none"]
    management_tone: _text(200)
    thesis_status: Literal["intact", "weakened", "broken"]
    kill_criteria_hit: list[_text(200)] = _up_to(3)  # the earlier kill criteria these results met, in words
    forecast: Forecast
    decision: Decision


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
    sources: list[Source] = _up_to(30)
    data_conflicts: list[Conflict] = _up_to(10)
    missing: list[_text(200)] = _up_to(10)


class DeepDiveAnswer(_Envelope):
    result: DeepDive


class AfterEarningsAnswer(_Envelope):
    result: AfterEarnings


class Reviewed(_Strict):  # a position the investor's software picked for a full judgment
    ref: _text(40)  # the ISIN of the pack (the ticker code when IG gave none)
    action: Literal["HOLD", "ADD", "TRIM", "EXIT"]
    conviction: Level
    thesis_status: Literal["intact", "weakened", "broken", "unknown"]
    expected_return_pct: float = Field(ge=-100, le=1000)  # a rough figure at the horizon: the review is not a deep dive
    p_beat_benchmark: float = Field(ge=0, le=1)
    needs_deep_dive: bool
    why: _text(200)


class Other(_Strict):  # a position left to a glance
    ref: _text(40)
    status: Literal["ok", "look"]
    note: _text(100)


class Priority(_Strict):
    ref: _text(40)
    action: Literal["ADD", "TRIM", "EXIT", "DEEP_DIVE"]
    why: _text(200)


class CashUse(_Strict):
    action: Literal["deploy", "keep"]
    why: _text(200)
    candidates: list[_text(40)] = _up_to(5)  # refs of the candidates table


class PortfolioRisk(_Strict):
    text: _text(200)
    kind: Literal["fact", "interpretation", "hypothesis"]
    refs: list[_text(40)] = _up_to(10)
    src: list[str]


class MacroScenario(_Strict):
    scenario: _text(100)
    impact: dict[str, Literal[-1, 1]]  # the positions the scenario hurts (-1) or helps (+1); the others are left out


class PortfolioReview(_Strict):
    reviewed: list[Reviewed]
    others: list[Other]
    priorities: list[Priority] = _up_to(3)
    cash_use: CashUse
    portfolio_risks: list[PortfolioRisk] = _up_to(4)
    macro_sensitivity: list[MacroScenario] = _up_to(4)


class PortfolioReviewAnswer(_Envelope):
    result: PortfolioReview


DropReason = Literal["one_off_earnings", "accounting", "pending_deal", "cyclical_peak", "litigation", "concentration", "recent_ipo", "data_error",
                     "weaker_than_peers", "other"]


class Pick(_Strict):  # a stock worth a deep dive
    ref: _text(40)  # the ticker of the pack
    why: _text(200)
    src: list[str]


class Dropped(_Strict):
    ref: _text(40)
    reason: DropReason
    note: _text(150)
    src: list[str]


class Triage(_Strict):
    picks: list[Pick] = _up_to(4)  # best first; two to four is asked, a different count is flagged and not refused
    dropped: list[Dropped]
    screen_comment: _text(300)


class TriageAnswer(_Envelope):
    result: Triage


class Affected(_Strict):  # a line of the account the event may move
    ref: _text(40)  # a ref of the table "Lines" of the pack
    direction: Literal["up", "down", "mixed"]
    size: Level
    channel: _text(80)  # how the event reaches it, in a few words


class MarketEvent(_Strict):
    date: date
    kind: Literal["politics", "central_bank", "inflation", "employment", "growth", "trade", "energy", "geopolitics", "markets", "other"]
    title: _text(120)
    why: _text(200)  # why it matters for this account
    affected: list[Affected] = _up_to(4)
    src: list[str]


class CalendarItem(_Strict):  # something due in the weeks ahead (a weekly briefing only)
    date: date
    kind: Literal["central_bank", "inflation", "employment", "growth", "earnings", "dividend", "other"]
    region: _text(40) | None
    what: _text(120)
    ref: _text(40) | None  # the line of the pack it concerns, if any
    src: list[str]


class MarketBrief(_Strict):
    events: list[MarketEvent] = _up_to(6)  # the most important for the account first; none is a valid answer
    calendar: list[CalendarItem] = _up_to(25)
    one_line: _text(200)


class MarketBriefAnswer(_Envelope):
    result: MarketBrief


CONTRACTS = {"deep_dive": DeepDiveAnswer, "portfolio_review": PortfolioReviewAnswer, "triage": TriageAnswer,
             "market_brief": MarketBriefAnswer, "after_earnings": AfterEarningsAnswer}  # the contract name (before the version) -> the model of its answer


def length_notes(model: type[BaseModel], obj: dict) -> list[str]:
    """Every text or list of an answer longer than its limit in the schema, as a note: 'result.risks.4.text: 215 characters, 200 allowed'."""
    schema = model.model_json_schema()
    defs, notes = schema.get("$defs", {}), []

    def resolve(node: dict) -> dict:
        while "$ref" in node:
            node = defs[node["$ref"].split("/")[-1]]
        return node

    def walk(node: dict, value, path: list) -> None:
        node = resolve(node)
        if "anyOf" in node:  # a union: the member whose keys fit (a trigger), else every member (a nullable text)
            for sub in node["anyOf"]:
                sub = resolve(sub)
                if isinstance(value, dict):
                    if set(value) <= set(sub.get("properties", {})) and set(sub.get("required", [])) <= set(value):
                        return walk(sub, value, path)
                else:
                    walk(sub, value, path)
            return
        where = ".".join(str(x) for x in path)
        if isinstance(value, str) and len(value) > node.get("maxLength", len(value)):
            notes.append(f"{where}: {len(value)} characters, {node['maxLength']} allowed")
        elif isinstance(value, list):
            if len(value) > node.get("maxItems", len(value)):
                notes.append(f"{where}: {len(value)} items, {node['maxItems']} allowed")
            for i, v in enumerate(value):
                walk(node.get("items", {}), v, [*path, i])
        elif isinstance(value, dict):
            for k, v in value.items():
                if k in node.get("properties", {}):
                    walk(node["properties"][k], v, [*path, k])

    walk(schema, obj, [])
    return notes
