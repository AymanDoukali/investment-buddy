"""Quality/growth screening of a stored capture: filters, percentile scores, saved profiles.

Everything is derived on read from the capture and a profile, so a profile can be changed and the same capture
re-evaluated without a new request. A missing value is never silently passed or failed: it is a stated reason.
The formulas of the two derived metrics are code (Novy-Marx 2013, Sloan 1996); thresholds and weights are the profile's."""

import json
import operator
import sqlite3
from datetime import datetime, timezone

import numpy as np
import pandas as pd

from investment_buddy import config

DEFAULT = "default"  # the profile of config.yaml, always available, never stored


def presets() -> dict[str, config.Profile]:
    """The other ready-made profiles of config.yaml (value, momentum, all-three): read-only, like the default one."""
    return config.get().screening.presets
PERF_COLUMNS = ("change", "Perf.W", "Perf.1M", "Perf.3M", "Perf.6M", "Perf.YTD", "Perf.Y", "Perf.5Y")  # day, week, ... 5 years
_NOT_SHOWN = ("description", "type", "is_primary", "fundamental_currency_code")  # capture columns with nothing to read in a table
OPS = {">": operator.gt, ">=": operator.ge, "<": operator.lt, "<=": operator.le}


def default_profile() -> config.Profile:
    return config.get().screening.profile


# Metrics computed here from the captured fields (formulas are code, the profile only chooses them): name -> fields they read.
DERIVED = {
    "gross_profit_to_assets": ("gross_profit_ttm", "total_assets_fq"),  # Novy-Marx 2013
    "accruals": ("net_income_ttm", "cash_f_operating_activities_ttm", "total_assets_fq"),  # Sloan 1996: lower is better
    "earnings_yield": ("price_earnings_ttm",),  # % ; a yield, so a negative one ranks last (a multiple would rank it first)
    "ebit_yield": ("enterprise_value_to_ebit_ttm",),  # %
    "fcf_yield": ("price_free_cash_flow_ttm",),  # %
    "shareholder_yield": ("dividends_yield_current", "buyback_yield"),  # % ; no dividend counts as 0, an unknown buyback yield leaves it unknown
    "momentum_12_1": ("Perf.Y", "Perf.1M"),  # % ; a year without the last month, approximated from the two changes
    "high_proximity": ("close", "price_52_week_high"),  # close / 52-week high, at most 1 (George and Hwang 2004)
}


def _derived(d: pd.DataFrame) -> None:
    clean = lambda s: s.replace([np.inf, -np.inf], np.nan)  # noqa: E731 (a zero denominator is a missing value)
    d["gross_profit_to_assets"] = clean(d["gross_profit_ttm"] / d["total_assets_fq"])
    d["accruals"] = clean((d["net_income_ttm"] - d["cash_f_operating_activities_ttm"]) / d["total_assets_fq"])
    d["earnings_yield"] = clean(100 / d["price_earnings_ttm"])
    d["ebit_yield"] = clean(100 / d["enterprise_value_to_ebit_ttm"])
    d["fcf_yield"] = clean(100 / d["price_free_cash_flow_ttm"])
    d["shareholder_yield"] = d["dividends_yield_current"].fillna(0) + d["buyback_yield"]
    d["momentum_12_1"] = clean(((1 + d["Perf.Y"] / 100) / (1 + d["Perf.1M"] / 100) - 1) * 100)
    d["high_proximity"] = clean(d["close"] / d["price_52_week_high"])


def evaluate(df: pd.DataFrame, p: config.Profile, now: datetime | None = None) -> pd.DataFrame:
    """One row per stock: status ('ranked' or 'rejected'), reasons, flags, one score per component, score, rank.

    Ranked first (best score first), then the rejected ones with every reason found. Percentiles are computed among the
    stocks that passed the size, freshness and safety gates, inside the sector (the whole group if the sector is too small)."""
    now = now or datetime.now(timezone.utc)
    d = df.reset_index(drop=True)
    wanted = {"market_cap_basic", "earnings_release_date", "sector", p.valuation.field, *(g.field for g in p.gates),
              *(f.field for f in p.flags), *(m.field for c in p.components.values() for m in c.metrics),
              *(b for fields in DERIVED.values() for b in fields)}
    d["country"] = d["country"] if "country" in d else np.nan  # absent from an old capture: every country unknown
    if "in_ig" not in d:  # the column of ig_catalog.mark: absent means that no IG catalogue is known
        d["in_ig"] = None
    for col in wanted - {"sector", *DERIVED}:
        d[col] = pd.to_numeric(d[col], errors="coerce") if col in d else np.nan  # a field absent from the capture is missing
    _derived(d)
    reasons: list[list[str]] = [[] for _ in range(len(d))]

    def reject(mask: pd.Series, label: str, detail: pd.Series | None = None) -> None:
        for i in d.index[mask.fillna(False)]:
            reasons[i].append(label if detail is None else f"{label} ({detail[i]})")

    if p.countries:
        reject(~d["country"].isin(p.countries), "country not included", d["country"].fillna("n/a"))
    reject(d["sector"].isin(p.excluded_sectors), "sector excluded", d["sector"])
    if "exchange" in d:
        reject(d["exchange"].isin(p.excluded_exchanges), "exchange excluded", d["exchange"])
    if p.only_in_ig and d["in_ig"].notna().any():  # without a catalogue the filter cannot be applied: nothing is rejected for it
        reject(~d["in_ig"].astype(bool), "not on IG")
    cap = d["market_cap_basic"]
    reject(cap.isna(), "missing market cap")
    reject(cap < p.market_cap_min, "market cap below the minimum", cap.map("{:.3g}".format))
    age = (now.timestamp() - d["earnings_release_date"]) / 86400  # days since the last results
    if p.max_fundamentals_age_days:  # 0: a profile on prices only does not need the results
        reject(age.isna(), "missing results date")
        reject(age > p.max_fundamentals_age_days, "results too old", age.map("{:.0f} days".format))
    for g in (g for g in p.gates if g.enabled):
        v = d[g.field]
        if g.on_missing == "reject":
            reject(v.isna(), f"missing {g.field}")
        reject(~OPS[g.op](v, g.value) & v.notna(), f"{g.field} not {g.op} {g.value:g}", v.map("{:.3g}".format))

    eligible = pd.Series([not r for r in reasons], index=d.index)
    sector, country = d["sector"].fillna("(none)"), d["country"].fillna("(none)")

    def percentile(field: str, higher_is_better: bool) -> pd.Series:
        """Percentile in the smallest group that has min_peer_group stocks: sector and country (if the profile asks), then sector, then all."""
        s = d[field].where(eligible)
        by_sector = s.groupby(sector)
        out = by_sector.rank(pct=True, ascending=higher_is_better).where(
            by_sector.transform("count") >= p.min_peer_group, s.rank(pct=True, ascending=higher_is_better))
        if p.peer_scope == "sector_country":
            by_both = s.groupby([sector, country])
            out = by_both.rank(pct=True, ascending=higher_is_better).where(by_both.transform("count") >= p.min_peer_group, out)
        return out

    notes: list[list[str]] = [[] for _ in range(len(d))]
    if p.valuation.enabled:
        expensive = percentile(p.valuation.field, True)  # 1.0 = the most expensive of its sector
        reject(eligible & (expensive > p.valuation.max_percentile), "valuation above the sector cap", expensive.map("{:.0%}".format))
        for i in d.index[eligible & expensive.isna()]:
            notes[i].append(f"{p.valuation.field} unknown")
    still = pd.Series([not r for r in reasons], index=d.index)

    scores, weights = {}, {}
    for name, comp in p.components.items():
        cols = [percentile(m.field, m.higher_is_better) for m in comp.metrics if m.enabled]
        if cols and comp.weight > 0:
            scores[name] = pd.concat(cols, axis=1).mean(axis=1)  # mean of the metrics that exist; NaN if none does
            weights[name] = comp.weight
    for name, s in scores.items():
        reject(still & s.isna(), f"not enough data for {name}")
    ranked = pd.Series([not r for r in reasons], index=d.index)
    total = sum(scores[n] * w for n, w in weights.items()) / sum(weights.values())

    for f in p.flags:
        for i in d.index[OPS[f.op](d[f.field], f.value).fillna(False)]:
            notes[i].append(f.label)

    out = d[[c for c in ("ticker", "name", "sector", "industry", "isin", "exchange", "close", "market_cap_basic", "in_ig") if c in d]].copy()
    for n, s in scores.items():
        out[f"score_{n}"] = s.where(ranked)
    out["score"] = total.where(ranked)
    out["rank"] = out["score"].rank(ascending=False, method="min")
    out["status"] = np.where(ranked, "ranked", "rejected")
    out["reasons"] = ["; ".join(r) for r in reasons]
    out["flags"] = ["; ".join(n) for n in notes]
    for extra in ("return_on_invested_capital_fq", "operating_margin_ttm", p.valuation.field):  # figures shown next to the score
        out[extra] = d[extra]
    out["age_days"] = age
    desc = d["description"] if "description" in d else pd.Series(None, index=d.index, dtype=object)
    out["company"] = desc.where(desc.map(lambda v: isinstance(v, str) and bool(v.strip())), d["name"])  # TradingView's "name" is the ticker code
    for col in PERF_COLUMNS:  # TradingView's own changes, in the listing's unit (no conversion at this stage)
        out[col] = pd.to_numeric(d[col], errors="coerce") if col in d else np.nan
    for col in d.columns.difference(out.columns).difference(_NOT_SHOWN):  # the rest of the capture, only shown (the Columns panel of the table)
        out[col] = d[col]
    return out.sort_values(["status", "score", "name"], ascending=[True, False, True], na_position="last").reset_index(drop=True)


def reason_counts(result: pd.DataFrame) -> list[tuple[str, int]]:
    """How many stocks each reason removed (a stock can have several), most frequent first."""
    counts: dict[str, int] = {}
    for text in result.loc[result["status"] == "rejected", "reasons"]:
        for reason in text.split("; "):
            label = reason.split(" (")[0]
            counts[label] = counts.get(label, 0) + 1
    return sorted(counts.items(), key=lambda kv: -kv[1])


# --- saved profiles -------------------------------------------------------------------------------------------------

def save_profile(conn: sqlite3.Connection, name: str, p: config.Profile) -> None:
    name = name.strip()
    if not 1 <= len(name) <= 60 or name.lower() in (DEFAULT, *map(str.lower, presets())):
        raise ValueError(f"a profile name has 1 to 60 characters and is not '{DEFAULT}' or one of {', '.join(presets())} (config.yaml)")
    with conn:
        conn.execute("INSERT INTO screening_profile (name, config_json, created_at_utc) VALUES (?, ?, ?)",
                     (name, p.model_dump_json(), datetime.now(timezone.utc).isoformat()))


def list_profiles(conn: sqlite3.Connection) -> list[str]:
    rows = conn.execute("SELECT DISTINCT name FROM screening_profile ORDER BY name").fetchall()
    return [DEFAULT, *presets()] + [r["name"] for r in rows if r["name"] not in presets()]


def load_profile(conn: sqlite3.Connection, name: str) -> config.Profile:
    """The default profile of config.yaml, or the latest version saved under that name."""
    if name == DEFAULT:
        return default_profile()
    if name in presets():
        return presets()[name]
    row = conn.execute("SELECT config_json FROM screening_profile WHERE name = ? ORDER BY profile_id DESC LIMIT 1",
                       (name,)).fetchone()
    if row is None:
        raise ValueError(f"no profile named {name!r}")
    return config.Profile.model_validate(json.loads(row["config_json"]))


def profile_from_form(base: config.Profile, form) -> config.Profile:
    """The base profile with the values of the advanced form applied; the structure (which gates, which metrics) is the base's."""
    data = base.model_dump()
    data["market_cap_min"] = float(form["market_cap_min"])
    data["max_fundamentals_age_days"] = int(form["max_fundamentals_age_days"])
    data["min_peer_group"] = int(form["min_peer_group"])
    data["only_in_ig"] = "only_in_ig" in form
    data["peer_scope"] = form["peer_scope"]
    for key in ("countries", "excluded_sectors", "excluded_exchanges"):  # comma-separated in the form
        data[key] = [x.strip() for x in form[key].split(",") if x.strip()]
    region = form.get("region", "")  # a region shortcut adds its countries to the list
    if region:
        data["countries"] += [c for c in config.get().screening.regions[region] if c not in data["countries"]]
    for i, g in enumerate(data["gates"]):
        g.update(enabled=f"gate_{i}_on" in form, value=float(form[f"gate_{i}_value"]), on_missing=form[f"gate_{i}_missing"])
    for name, c in data["components"].items():
        c["weight"] = float(form[f"weight_{name}"])
        for j, m in enumerate(c["metrics"]):
            m.update(enabled=f"metric_{name}_{j}_on" in form, higher_is_better=form[f"metric_{name}_{j}_dir"] == "high")
    v = data["valuation"]
    v.update(enabled="valuation_on" in form, max_percentile=float(form["valuation_percentile"]) / 100)
    for i, f in enumerate(data["flags"]):
        f["value"] = float(form[f"flag_{i}_value"])
    return config.Profile.model_validate(data)


# --- followed screens -------------------------------------------------------------------------------------------------

def tracked(conn: sqlite3.Connection) -> list[str]:
    return [r["name"] for r in conn.execute("SELECT name FROM screen_tracking ORDER BY name")]


def set_tracking(conn: sqlite3.Connection, name: str, on: bool) -> None:
    """Follow a screen every day (or stop). Only a name that can be loaded can be followed."""
    load_profile(conn, name)  # raises if the name does not exist
    with conn:
        if on:
            conn.execute("INSERT OR IGNORE INTO screen_tracking VALUES (?, ?)", (name, datetime.now(timezone.utc).isoformat()))
        else:
            conn.execute("DELETE FROM screen_tracking WHERE name = ?", (name,))


def record_tracked(conn: sqlite3.Connection, run_id: int, df: pd.DataFrame, at: str) -> int:
    """Evaluate every followed screen on a capture and keep the ranked stocks with the exact settings used. Insert-only:
    a screen already evaluated on this run is left alone. Returns the number of evaluations stored."""
    stored = 0
    for name in tracked(conn):
        p = load_profile(conn, name)  # the latest version saved under that name
        ranked = evaluate(df, p, datetime.fromisoformat(at))
        ranked = ranked[ranked["status"] == "ranked"]
        with conn:
            cur = conn.execute("INSERT OR IGNORE INTO screen_evaluation (run_id, name, config_json, evaluated_at_utc) VALUES (?, ?, ?, ?)",
                               (run_id, name, p.model_dump_json(), datetime.now(timezone.utc).isoformat()))
            if cur.rowcount:
                conn.executemany("INSERT INTO screen_member VALUES (?, ?, ?, ?)",
                                 [(cur.lastrowid, r.ticker, int(r.rank), float(r.score)) for r in ranked.itertuples()])
                stored += 1
    return stored
