"""The owner's watchlist of this application (not the one of the IG account): the instruments he wants to follow closely.

It is keyed by ISIN, because a ticker is not unique. An instrument comes from the ranking of a screen (a click) or is
typed in by hand. The IG instrument is never typed: the sync searches IG by ISIN and keeps the instrument only if the
ISIN of its details is the same (docs/decisions.md, 2026-11-25). The bars (IG's, in euros) are stored in price_bar; the
figures of TradingView come from the latest capture, in the listing's unit."""

import re
import sqlite3
from datetime import date, datetime, timedelta, timezone

import pandas as pd

from investment_buddy import config, follow, ig_catalog, screener, screening

ISIN = re.compile(r"[A-Z]{2}[A-Z0-9]{9}[0-9]")
FIGURES = ("close", "change", "Perf.1M", "Perf.YTD", "Perf.Y")  # shown from the latest capture
MORE_FIGURES = ("industry", "country", "exchange", "market_cap_basic", "Perf.W", "Perf.3M", "Perf.6M", "Perf.5Y", "aum", "expense_ratio")  # the "Columns" panel; an ETF has no industry, a stock no fees
STATUSES = ("found", "not_found", "ambiguous")  # what a search can conclude; 'to_find' is the state before it
_W = config.get().watchlist


def add(conn: sqlite3.Connection, isin: str, ticker: str | None = None, name: str | None = None, source: str = "manual") -> bool:
    """True if the instrument was added, False if it was already there (nothing is overwritten)."""
    isin = (isin or "").strip().upper()
    if not ISIN.fullmatch(isin):
        raise ValueError(f"{isin!r} is not an ISIN (2 letters, 9 letters or digits, 1 digit)")
    with conn:
        cur = conn.execute("INSERT OR IGNORE INTO watchlist_item (isin, ticker, name, source, added_at_utc) VALUES (?, ?, ?, ?, ?)",
                           (isin, (ticker or "").strip() or None, (name or "").strip() or None, source, datetime.now(timezone.utc).isoformat()))
    return cur.rowcount == 1


def at_ig(conn: sqlite3.Connection, isin: str, ticker: str | None = None) -> dict:
    """Is the stock or ETF of this ISIN in IG's latest catalogue? The code and the name come from the latest TradingView capture that
    holds the ISIN (stocks, then ETFs); same answer as ig_catalog.presence (yes, no, unknown), with `why` when nothing can be checked."""
    for universe, types in (("stock", ("STOCK",)), ("etf", ("ETF",))):
        run = screener.latest_run(conn, universe)
        row = _tv_row(run[1], isin, ticker) if run else None
        if row is not None:
            return ig_catalog.presence(conn, str(row["name"]), row.get("description"), types)
    return {"status": "unknown", "at": None, "why": "not in the latest TradingView captures"}


class NotAtIg(ValueError):
    """IG's latest catalogue does not list the instrument: it cannot be bought, so it is not added."""


def add_checked(conn: sqlite3.Connection, isin: str, ticker: str | None = None, name: str | None = None, source: str = "manual") -> bool:
    """`add` for the owner's clicks: refused when IG's latest catalogue lists no stock or ETF of this ISIN (owner's decision, 2026-11-26).
    Not refused when it cannot be checked: no catalogue captured yet, or the ISIN is in no TradingView capture."""
    isin = (isin or "").strip().upper()
    found = at_ig(conn, isin, ticker) if ISIN.fullmatch(isin) else {"status": "unknown"}
    if found["status"] == "no":
        raise NotAtIg(f"{isin} is not in IG's catalogue of {found['at'][:10]}: IG does not offer it, so it is not added")
    return add(conn, isin, ticker, name, source)


def remove(conn: sqlite3.Connection, isin: str) -> None:
    with conn:
        conn.execute("DELETE FROM watchlist_item WHERE isin = ?", (isin,))


def isins(conn: sqlite3.Connection) -> set[str]:
    return {r["isin"] for r in conn.execute("SELECT isin FROM watchlist_item")}


# --- what the sync does on IG ---------------------------------------------------------------------------------------------

def to_find(conn: sqlite3.Connection, limit: int | None = None) -> list[str]:
    """ISINs to search on IG, oldest first: never searched, or searched without success long enough ago."""
    limit = _W.max_searches_per_run if limit is None else limit
    cutoff = (datetime.now(timezone.utc) - timedelta(days=_W.recheck_not_found_days)).isoformat()
    rows = conn.execute("SELECT isin FROM watchlist_item WHERE ig_status = 'to_find' OR (ig_status != 'found' AND ig_checked_at_utc < ?) "
                        "ORDER BY added_at_utc LIMIT ?", (cutoff, limit)).fetchall()
    return [r["isin"] for r in rows]


def record_search(conn: sqlite3.Connection, isin: str, status: str, found: dict | None = None) -> None:
    """The conclusion of one search. `found` = {id, name, type, chart_symbol}, only for status 'found'."""
    if status not in STATUSES or (status == "found") != (found is not None):
        raise ValueError("a found instrument comes with its details, and only that status does")
    found = found or {}
    with conn:
        conn.execute("UPDATE watchlist_item SET ig_status = ?, ig_checked_at_utc = ?, ig_instrument_id = ?, ig_name = ?, ig_type = ?, "
                     "ig_chart_symbol = ? WHERE isin = ?",
                     (status, datetime.now(timezone.utc).isoformat(), found.get("id"), found.get("name"), found.get("type"),
                      found.get("chart_symbol"), isin))


def found_ids(conn: sqlite3.Connection) -> list[str]:
    """IG ids of the instruments found on IG, oldest first: the ones whose daily bars are fetched."""
    return [r[0] for r in conn.execute("SELECT ig_instrument_id FROM watchlist_item WHERE ig_status = 'found' ORDER BY added_at_utc")]


def needs_deep_history(conn: sqlite3.Connection, instrument_id: str) -> bool:
    """No bar stored, or the last one too old for the 6M chart to reach it: the chart must be dragged back."""
    last = conn.execute("SELECT MAX(bar_date) FROM price_bar WHERE instrument_id = ?", (instrument_id,)).fetchone()[0]
    return last is None or date.fromisoformat(last) < date.today() - timedelta(days=_W.deep_history_gap_days)


# --- what the pages show ----------------------------------------------------------------------------------------------------

def _ig_figures(conn: sqlite3.Connection, instrument_id: str | None) -> dict | None:
    """Last stored close (IG's, euros) and its change over about a month, from closed days only. None without bars."""
    if not instrument_id:
        return None
    last = conn.execute("SELECT bar_date, close FROM price_bar WHERE instrument_id = ? ORDER BY bar_date DESC LIMIT 1", (instrument_id,)).fetchone()
    if last is None:
        return None
    month = (date.fromisoformat(last["bar_date"]) - timedelta(days=30)).isoformat()
    before = conn.execute("SELECT close FROM price_bar WHERE instrument_id = ? AND bar_date <= ? ORDER BY bar_date DESC LIMIT 1",
                          (instrument_id, month)).fetchone()
    return {"date": last["bar_date"], "close": float(last["close"]), "month": float(last["close"]) / float(before["close"]) * 100 - 100 if before else None}


def _tv_row(df: pd.DataFrame | None, isin: str, ticker: str | None = None) -> dict | None:
    """The row of an ISIN in a capture. A fund has one row per listing: the one of `ticker` (the listing chosen when it was added) wins."""
    if df is None or "isin" not in df:
        return None
    rows = df[df["isin"] == isin]
    if ticker and len(rows) > 1 and (rows["ticker"] == ticker).any():
        rows = rows[rows["ticker"] == ticker]
    return rows.iloc[0].to_dict() if len(rows) else None


def view(conn: sqlite3.Connection) -> dict:
    """The items, newest first, with IG's last close, TradingView's latest figures and the rank in each followed screen."""
    items = [dict(r) for r in conn.execute("SELECT * FROM watchlist_item ORDER BY added_at_utc DESC, isin")]
    latest = screener.latest_run(conn)
    df = latest[1] if latest else pd.DataFrame()
    etf_run = screener.latest_run(conn, "etf")  # an ETF is not in the stock capture: its figures come from the ETF capture
    etf_df = etf_run[1] if etf_run else None
    names = screening.tracked(conn)
    evals = {n: follow.latest_eval(conn, n) for n in names}
    for it in items:
        row = _tv_row(df, it["isin"], it["ticker"])
        it["is_etf"] = row is None and _tv_row(etf_df, it["isin"], it["ticker"]) is not None
        row = _tv_row(etf_df, it["isin"], it["ticker"]) if it["is_etf"] else row
        it["in_capture"] = row is not None
        it["tv"] = {k: (None if row is None or pd.isna(row.get(k)) else row.get(k)) for k in ("name", "sector", "currency", *FIGURES, *MORE_FIGURES)}
        it["ig"] = _ig_figures(conn, it["ig_instrument_id"])
        it["catalogue"] = at_ig(conn, it["isin"], it["ticker"])  # checked on read against the latest IG catalogue
        ticker = row["ticker"] if row else it["ticker"]
        it["ranks"] = []
        for n in names if not it["is_etf"] else ():  # the followed screens only hold stocks
            ev = evals[n]
            r = conn.execute("SELECT rank FROM screen_member WHERE eval_id = ? AND ticker = ?", (ev["eval_id"], ticker)).fetchone() if ev and ticker else None
            it["ranks"].append((n, r["rank"] if r else None))
    return {"items": items, "capture_at": latest[0]["captured_at_utc"] if latest else None, "screens": names}


def detail(conn: sqlite3.Connection, isin: str) -> dict | None:
    """One item with the daily bars of IG for its chart (closes, in euros). None if the item is not in the watchlist."""
    item = next((i for i in view(conn)["items"] if i["isin"] == isin), None)
    if item is None:
        return None
    bars = conn.execute("SELECT bar_date, open, high, low, close FROM price_bar WHERE instrument_id = ? ORDER BY bar_date",
                        (item["ig_instrument_id"],)).fetchall() if item["ig_instrument_id"] else []
    item["chart"] = [{"t": b["bar_date"], "y": float(b["close"])} for b in bars]  # floats for display only; amounts stay text in the database
    return item
