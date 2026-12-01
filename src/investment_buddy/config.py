"""config.yaml (all non-secret settings), validated once, and .env (secrets only)."""

import re
from datetime import date
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field, field_validator, model_validator

ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = ROOT / "config.yaml"
ENV_PATH = ROOT / ".env"  # git-ignored


def _regex(value: str) -> str:
    try:
        re.compile(value)  # a bad pattern fails at startup, not in the middle of a run
    except re.error as e:
        raise ValueError(f"invalid regular expression {value!r}: {e}") from e
    return value


class General(BaseModel):
    currency: str


class Paths(BaseModel):
    data_dir: str
    database: str
    captures: str
    browser_profile: str
    probe_profile: str
    probes: str
    endpoints_summary: str
    sync_status: str
    sync_log: str
    catalog_log: str
    collect_debug: str
    benchmark_frames: str
    explore_log: str
    explore_stop: str
    explore_clicks: str
    instrument_status: str
    instrument_log: str
    prompts: str


class Pages(BaseModel):
    login: str
    portfolio: str
    activity: str
    orders: str
    instrument: str
    discover: str

    @field_validator("instrument")
    @classmethod
    def has_placeholder(cls, v: str) -> str:
        if "{instrument_id}" not in v:
            raise ValueError("instrument must contain {instrument_id}")
        return v


class Endpoints(BaseModel):
    assets: str
    value_history: str
    transactions: str
    orders_history: str
    instrument_details: str
    search: str

    @field_validator("assets", "value_history", "transactions", "orders_history", "instrument_details", "search")
    @classmethod
    def valid_regex(cls, v: str) -> str:
        return _regex(v)


class LoginForm(BaseModel):
    form: str
    email: str
    password: str
    submit: str


class Secrets(BaseModel):
    email_var: str
    password_var: str


class ValueHistoryRanges(BaseModel):
    stored_ranges: list[str]
    full_range: str
    range_group: str
    full_range_label: str


class Ig(BaseModel):
    api_host: str
    pages: Pages
    endpoints: Endpoints
    search_input: str
    value_history: ValueHistoryRanges
    login_form: LoginForm
    secrets: Secrets


class Viewport(BaseModel):
    width: int
    height: int


class Browser(BaseModel):
    channel: str
    headless: bool
    headless_viewport: Viewport
    scroll_wheel_pixels: int
    poll_interval_ms: int


class Collector(BaseModel):
    wait_timeout_seconds: int
    orders_wait_timeout_seconds: int
    manual_login_timeout_seconds: int
    login_timeout_seconds: int
    click_timeout_seconds: int
    scroll_interval_seconds: int
    max_new_instruments_per_run: int
    pause_between_instruments_seconds: int


class Parsing(BaseModel):
    history_pairing_window_seconds: int
    value_tolerance: Decimal


class Ledger(BaseModel):
    credit_type: str
    dividend_category: str
    order_execution_type: str


class Redaction(BaseModel):
    auth_url_pattern: str
    sensitive_param_pattern: str

    @field_validator("auth_url_pattern", "sensitive_param_pattern")
    @classmethod
    def valid_regex(cls, v: str) -> str:
        return _regex(v)


class HistoryColors(BaseModel):
    ig_daily: str
    snapshots: str
    deposits: str
    price: str
    average_price: str
    average_cost: str
    quantity: str
    portfolio: str
    shadow_1: str
    shadow_2: str
    buy: str
    sell: str
    gain: str  # heatmap tile at the cap, and the gain colour of the charts
    loss: str
    neutral: str  # heatmap tile at 0 %


class History(BaseModel):
    chart_height_px: int
    heatmap_cap_pct: float  # the P&L % at which a heatmap tile reaches its full colour
    colors: HistoryColors
    colors_dark: HistoryColors

    def palette(self) -> dict:
        """Both themes, as the charts read them: the page picks one at draw time."""
        return {"light": self.colors.model_dump(), "dark": self.colors_dark.model_dump()}


class OrderLinks(BaseModel):
    legacy_before: date  # an order created before this day is history: never asked to be linked to a decision
    open_alert_days: int = Field(ge=1)  # a decision followed for longer than this is flagged, so that it does not catch an unrelated order
    over_tolerance_pct: Decimal = Field(ge=0)  # executed above the suggested amount by more than this is flagged


class TrackRecord(BaseModel):
    min_days: int = Field(ge=0)  # an advice younger than this (days between its price and the latest IG price) is "too early" to judge
    min_judged: int = Field(ge=1)  # below this many advice judged, the page says there are too few to conclude
    batch_minutes: int = Field(ge=1)  # an evaluation whose runs are still queued after this long is dropped: no run starts hours after the click


class Briefing(BaseModel):
    move_pct: Decimal = Field(gt=0)  # a held stock that moved by at least this since the previous snapshot is listed (ETFs are not)
    week_days: int = Field(ge=1)  # the results due within this many days are listed


class Weekly(BaseModel):
    windows: list[int] = Field(min_length=1)  # the days back from the last priced day that the return is shown over, besides "since the start"
    min_days_to_judge: int = Field(ge=1)  # a comparison over fewer days than this is shown with a note that it proves nothing


class Costs(BaseModel):
    pairing_before_seconds: int
    pairing_after_days: int
    max_fee_rate: Decimal
    rounding_slack: Decimal


class Benchmark(BaseModel):
    instrument_ids: list[str]
    shadow_cost_rate: Decimal
    ranges: list[str]
    pan_drags: int
    zoom_out_wheel_pixels: int
    pan_pause_seconds: int
    range_label: str
    frames_host: str
    frames_max_bytes: int
    settle_seconds: int


class Tax(BaseModel):
    rate: Decimal
    loss_carryforward_years: int


class Probe(BaseModel):
    settle_seconds: int


class Schedule(BaseModel):
    task_name: str
    startup_delay_minutes: int
    retries: int
    retry_pause_seconds: int
    retry_outcomes: list[str]
    alert_after_hours: int


class WatchlistIg(BaseModel):
    max_searches_per_run: int = Field(ge=0)
    max_candidates_per_search: int = Field(ge=1)
    recheck_not_found_days: int = Field(ge=1)
    max_fetches_per_run: int = Field(ge=0)
    deep_history_gap_days: int = Field(ge=1)


class Catalog(BaseModel):
    """IG's own list of instruments (docs/decisions.md, 2026-11-25): captured by hand, a few requests, never at page load."""
    types: list[str]  # the `instrumentType` filter values asked for, one capture each
    page_size: int = Field(ge=1)  # 200 was accepted by IG, 500 was refused (probe of 2026-11-25)
    pause_seconds: float = Field(ge=0)
    max_pages: int = Field(ge=1)  # safety stop: more pages than this for one type means something is wrong
    reminder_days: int = Field(ge=1)  # the Sync page suggests a new capture after this many days
    name_noise_words: list[str]  # legal forms dropped before two company names are compared ("Corp" and "Corporation")


class Web(BaseModel):
    poll_seconds: int
    log_tail_lines: int
    language_cookie: str
    language_cookie_days: int
    page_size: int = Field(ge=1)
    toast_seconds: int = Field(ge=1)  # how long a confirmation message stays on screen (an error stays until it is closed)


class Capture(BaseModel):
    typespec: str
    row_limit: int
    fields: list[str]


class EtfCapture(BaseModel):
    type: str  # TradingView's `type` of a fund
    typespec: str  # ... and its `typespecs` of an exchange-traded one
    row_limit: int
    fields: list[str]


class EtfFilters(BaseModel):
    aum_min: float  # US dollars (TradingView gives the net assets of every listing in dollars)
    fee_max: float  # percent a year
    equity_asset_class: str  # TradingView's code of the equity group (read off the names of the funds, 2026-11-25: an inference)


class EtfScore(BaseModel):
    fee_weight: float = Field(ge=0)  # weight of the fee percentile (the cheapest is best)
    aum_weight: float = Field(ge=0)  # weight of the size percentile (the largest is best)


class Etf(BaseModel):
    capture: EtfCapture
    filters: EtfFilters
    score: EtfScore


class Gate(BaseModel):
    field: str
    op: Literal[">", ">=", "<", "<="]
    value: float
    on_missing: Literal["reject", "ignore"]
    enabled: bool


class Metric(BaseModel):
    field: str
    higher_is_better: bool
    enabled: bool


class Component(BaseModel):
    weight: float = Field(ge=0)
    metrics: list[Metric]


class Valuation(BaseModel):
    enabled: bool
    field: str
    max_percentile: float = Field(gt=0, le=1)


class Flag(BaseModel):
    field: str
    op: Literal[">", ">=", "<", "<="]
    value: float
    label: str


class Profile(BaseModel):
    """What the UI can edit and save under a name; the default one lives in config.yaml."""
    market_cap_min: float
    max_fundamentals_age_days: int = Field(ge=0)  # 0: the age (and the date) of the results is not checked
    min_peer_group: int = Field(ge=1)
    countries: list[str] = []  # domicile as TradingView writes it; empty = the whole world
    peer_scope: Literal["sector", "sector_country"] = "sector"
    excluded_sectors: list[str]
    excluded_exchanges: list[str]
    only_in_ig: bool = False  # keep only the stocks that IG offers (the last catalogue captured); not applied while there is none
    gates: list[Gate]
    components: dict[str, Component]
    valuation: Valuation
    flags: list[Flag]

    @model_validator(mode="after")
    def some_weight(self) -> "Profile":
        if not any(c.weight > 0 and any(m.enabled for m in c.metrics) for c in self.components.values()):
            raise ValueError("at least one component needs a weight above 0 and one enabled metric")
        return self


class Follow(BaseModel):
    top_n: int = Field(ge=1)  # the stocks of a screen whose entries, exits and later performance are followed


class Screening(BaseModel):
    source: str
    max_names_per_request: int = Field(ge=1)  # codes per `name IN [...]` of the scanner (413 beyond ~90,000 codes)
    capture: Capture
    follow: Follow
    etf: Etf
    regions: dict[str, list[str]]
    profile: Profile
    presets: dict[str, Profile]


class DeepDive(BaseModel):
    contract: str = Field(pattern=r"^[a-z_]+/\d+$")  # name/version; the prompt text is prompts/<name>_<version>.md
    model_hint: str
    sections: dict[str, list[str]]  # title -> fields of the capture
    peer_fields: list[str]


class PortfolioReview(BaseModel):
    contract: str = Field(pattern=r"^[a-z_]+/\d+$")
    model_hint: str
    max_reviewed: int = Field(ge=1)
    stale_analysis_days: int = Field(ge=1)
    earnings_within_days: int = Field(ge=1)
    sector_flag_positions: int = Field(ge=1)  # a sector over its cap is flagged on its heaviest positions only
    max_snapshot_age_days: int = Field(ge=0)
    screen_candidates: int = Field(ge=0)
    fields: list[str]
    etf_fields: list[str]
    flag_weights: dict[str, int]


class Triage(BaseModel):
    contract: str = Field(pattern=r"^[a-z_]+/\d+$")
    model_hint: str
    top_n: int = Field(ge=2)  # the best ranked stocks of a screen that the model sorts (held stocks are left out)
    fields: list[str]


class MarketBrief(BaseModel):
    contract: str = Field(pattern=r"^[a-z_]+/\d+$")
    model_hint: str
    window_days: dict[Literal["daily", "weekly"], int]  # the news asked for: this many days back from the day of the briefing
    max_events: dict[Literal["daily", "weekly"], int]  # the events a briefing may hold, the most important for the account first
    calendar_days: int = Field(ge=1)  # the weekly briefing also lists what is due in this many days from its day


class AfterEarnings(BaseModel):
    contract: str = Field(pattern=r"^[a-z_]+/\d+$")
    model_hint: str
    published_days: int = Field(ge=1)  # results published within this many days make the briefing offer an update of the advice


class Guardrails(BaseModel):
    min_p_beat_benchmark: float = Field(ge=0, le=1)
    max_pack_age_days: int = Field(ge=1)
    price_range: tuple[float, float]


class Indicators(BaseModel):
    sma: list[int]
    rsi_period: int = Field(ge=2)
    volatility_days: int = Field(ge=2)
    trading_days_per_year: int = Field(ge=1)
    changes_days: dict[str, int]
    ref_tolerance_days: int = Field(ge=0)
    year_days: int = Field(ge=30)
    year_slack_days: int = Field(ge=0)
    stale_days: int = Field(ge=0)


class Sizing(BaseModel):
    target_weight_pct: dict[Literal["low", "medium", "high"], Decimal]
    max_stock_weight_pct: Decimal = Field(gt=0, le=100)
    top_stock_weight_pct: Decimal = Field(gt=0, le=100)  # the cap of the one stock allowed above max_stock_weight_pct
    max_sector_weight_pct: Decimal = Field(gt=0, le=100)
    min_order_eur: Decimal = Field(ge=0)


class Gateway(BaseModel):
    url: str  # the OpenAI-compatible address of the local web-labs gateway (data/lab_gateway), up to and including /v1
    timeout_s: int = Field(ge=1)  # a chat call waits this long (longer than the gateway's own limit, so the gateway answers first)
    status_timeout_s: int = Field(ge=1)  # the "is it running?" check of the pages
    models: dict[str, str]  # model name of the gateway -> the name shown to the owner, who picks one (none is chosen for him); empty: no Generate button

    @model_validator(mode="after")
    def _names_differ(self):
        shown = [v.casefold() for v in self.models.values()]  # a name is the label stored with the answers, and the key of the joint opinion
        if len(set(shown)) != len(shown):
            raise ValueError("research.gateway.models: two models are shown under the same name")
        return self


class Research(BaseModel):
    gateway: Gateway
    sizing: Sizing
    indicators: Indicators
    guardrails: Guardrails
    language: Literal["fr", "en"]
    model_links: dict[str, str]  # where each of those models is used (its public home page): the guide opens it in a new tab, nothing is sent to it
    models: list[str]  # the names offered when the owner says which model gave a reply, so that the answers of one model are recognised
    horizon_months: int = Field(ge=1, le=36)
    peers: int = Field(ge=0)
    deep_dive: DeepDive
    portfolio_review: PortfolioReview
    triage: Triage
    market_brief: MarketBrief
    after_earnings: AfterEarnings


class Config(BaseModel):
    general: General
    paths: Paths
    ig: Ig
    browser: Browser
    collector: Collector
    parsing: Parsing
    ledger: Ledger
    redaction: Redaction
    history: History
    costs: Costs
    order_links: OrderLinks
    track_record: TrackRecord
    briefing: Briefing
    weekly: Weekly
    benchmark: Benchmark
    tax: Tax
    probe: Probe
    schedule: Schedule
    screening: Screening
    watchlist: WatchlistIg
    catalog: Catalog
    research: Research
    web: Web

    def path(self, name: str) -> Path:
        """A path of the `paths` section, absolute."""
        return ROOT / getattr(self.paths, name)


def load(path=CONFIG_PATH) -> Config:
    return Config.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


@lru_cache(maxsize=1)
def get() -> Config:
    """The validated config, read once. Modules take their settings from here."""
    return load()


def load_env(path=ENV_PATH) -> dict[str, str]:
    """KEY=VALUE lines of .env; empty if the file does not exist. Values are never printed or logged."""
    values = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            key, sep, value = line.strip().partition("=")
            if sep and not key.startswith("#"):
                value = value.strip()
                if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                    value = value[1:-1]
                values[key.strip()] = value
    return values
