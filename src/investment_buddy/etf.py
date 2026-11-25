"""ETF screening, increment A1: IG's ETF catalogue joined with TradingView's ETF capture, then the hard filters.

One row per ETF of IG's catalogue. The join key is the code and a compatible name, looked for among every listing of every fund
(a fund is listed on 1 to 13 exchanges and IG's code is the symbol of one of them). An ETF with no match is kept in the table,
rejected as "not found on TradingView", never dropped. No score yet: the kept ETFs are listed by size (A2 adds the ranking)."""

import json
import sqlite3

import numpy as np
import pandas as pd

from investment_buddy import config, ig_catalog, screener

_cfg = config.get().screening.etf
_TV = ["isin", "exchange", "currency", "aum", "expense_ratio", "asset_class", "close", "Perf.W", "Perf.1M", "Perf.3M", "Perf.6M", "Perf.YTD",
       "Perf.Y", "Perf.3Y", "Perf.5Y", "Volatility.M", "beta_1_year", "average_volume_30d_calc", "nav_discount_premium"]
_evaluations: dict = {}


def evaluate(items: list, tv: pd.DataFrame) -> pd.DataFrame:
    """The catalogue ETFs (rows of ig_catalog_item) with TradingView's figures when found, `status` kept or rejected, and the reasons."""
    f = _cfg.filters
    listings: dict[str, list[tuple[int, str]]] = {}
    for i, (symbol, description) in enumerate(zip(tv["name"], tv["description"])):
        listings.setdefault(str(symbol).strip().upper(), []).append((i, ig_catalog._name_key(description)))
    tv = tv.reset_index(drop=True)
    out = []
    for it in items:
        key = ig_catalog._name_key(it["name"])
        hit = next((i for i, k in listings.get(it["ticker_code"].strip().upper(), ()) if ig_catalog._compatible(key, k)), None)
        countries = json.loads(it["countries_json"])
        row = {"ig_id": it["ig_id"], "code": it["ticker_code"], "name": it["name"], "dividend": it["dividend_treatment"],
               "first_country": countries[0] if countries else None, "countries": ", ".join(countries), "matched": hit is not None}
        row |= {c: (tv.at[hit, c] if hit is not None and c in tv else None) for c in _TV}
        out.append(row)
    d = pd.DataFrame(out)
    for c in ("aum", "expense_ratio"):
        d[c] = pd.to_numeric(d[c], errors="coerce")
    reasons: list[list[str]] = [[] for _ in range(len(d))]

    def reject(mask: pd.Series, label: str) -> None:
        for i in d.index[mask.fillna(False)]:
            reasons[i].append(label)

    reject(~d["matched"], "not found on TradingView")
    found = d["matched"]
    reject(found & (d["asset_class"] != f.equity_asset_class), "not an equity fund")
    reject(found & d["aum"].isna(), "missing aum")
    reject(found & (d["aum"] < f.aum_min), "AUM below the minimum")
    reject(found & d["expense_ratio"].isna(), "missing expense_ratio")
    reject(found & (d["expense_ratio"] > f.fee_max), "expense ratio above the maximum")
    d["reasons"] = ["; ".join(r) for r in reasons]
    d["status"] = np.where(d["reasons"] == "", "kept", "rejected")
    kept = d[d["status"] == "kept"].sort_values("aum", ascending=False, kind="stable")
    return pd.concat([kept, d[d["status"] == "rejected"]], ignore_index=True)


def latest(conn: sqlite3.Connection) -> dict | None:
    """What the ETFs page shows: the latest ETF capture evaluated against the latest IG ETF catalogue (remembered per pair).
    None when a capture is missing; `catalogue` is False when IG's ETF list was not captured."""
    run = screener.latest_run(conn, "etf")
    items = ig_catalog.latest_items(conn, "ETF")
    if run is None or not items:
        return {"run": run[0] if run else None, "catalogue": bool(items), "res": None}
    key = (screener._stamp(conn, run[0]["run_id"]), ig_catalog.latest_id(conn, "ETF"), _cfg.filters.model_dump_json())
    res = screener._remember(_evaluations, key, lambda: evaluate(items, run[1]))
    return {"run": run[0], "catalogue": True, "res": res}
