"""The owner's watchlist of this application (not the one of the IG account): the instruments he wants to follow closely.

It is keyed by ISIN, because a ticker is not unique. An instrument comes from the ranking of a screen (a click) or is
typed in by hand. The IG instrument id is empty until the owner gives it; finding it on IG by a search comes later
(docs/decisions.md, 2026-11-25). The figures shown next to an item are TradingView's, from the latest capture."""

import re
import sqlite3
from datetime import datetime, timezone

import pandas as pd

from investment_buddy import follow, screener, screening

ISIN = re.compile(r"[A-Z]{2}[A-Z0-9]{9}[0-9]")
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
FIGURES = ("close", "change", "Perf.1M", "Perf.YTD", "Perf.Y")  # shown from the latest capture


def _ig_id(value: str | None) -> str | None:
    value = (value or "").strip().lower()
    if value and not UUID.fullmatch(value):
        raise ValueError("an IG instrument id looks like 982e8d20-bbef-4156-86ab-2ae3979ad2a2 (the end of the instrument page address)")
    return value or None


def add(conn: sqlite3.Connection, isin: str, ticker: str | None = None, name: str | None = None, source: str = "manual",
        ig_instrument_id: str | None = None) -> bool:
    """True if the instrument was added, False if it was already there (nothing is overwritten)."""
    isin = (isin or "").strip().upper()
    if not ISIN.fullmatch(isin):
        raise ValueError(f"{isin!r} is not an ISIN (2 letters, 9 letters or digits, 1 digit)")
    with conn:
        cur = conn.execute("INSERT OR IGNORE INTO watchlist_item VALUES (?, ?, ?, ?, ?, ?)",
                           (isin, (ticker or "").strip() or None, (name or "").strip() or None, source,
                            datetime.now(timezone.utc).isoformat(), _ig_id(ig_instrument_id)))
    return cur.rowcount == 1


def set_ig_id(conn: sqlite3.Connection, isin: str, ig_instrument_id: str) -> None:
    """The owner gives (or clears, with an empty text) the IG instrument of an item."""
    with conn:
        if conn.execute("UPDATE watchlist_item SET ig_instrument_id = ? WHERE isin = ?", (_ig_id(ig_instrument_id), isin)).rowcount != 1:
            raise ValueError("this instrument is not in the watchlist")


def remove(conn: sqlite3.Connection, isin: str) -> None:
    with conn:
        conn.execute("DELETE FROM watchlist_item WHERE isin = ?", (isin,))


def isins(conn: sqlite3.Connection) -> set[str]:
    return {r["isin"] for r in conn.execute("SELECT isin FROM watchlist_item")}


def view(conn: sqlite3.Connection) -> dict:
    """The items, newest first, with TradingView's latest figures and the rank in each followed screen's latest evaluation."""
    items = [dict(r) for r in conn.execute("SELECT * FROM watchlist_item ORDER BY added_at_utc DESC, isin")]
    latest = screener.latest_run(conn)
    tv = {}
    if latest:
        run, df = latest
        tv = {r["isin"]: r for r in df.drop_duplicates("isin").to_dict("records")} if "isin" in df else {}
    names = screening.tracked(conn)
    evals = {n: follow.latest_eval(conn, n) for n in names}
    for it in items:
        row = tv.get(it["isin"])
        it["in_capture"] = row is not None
        it["tv"] = {k: (None if row is None or pd.isna(row.get(k)) else row.get(k)) for k in ("name", "sector", "currency", *FIGURES)}
        ticker = row["ticker"] if row else it["ticker"]
        it["ranks"] = []
        for n in names:
            ev = evals[n]
            r = conn.execute("SELECT rank FROM screen_member WHERE eval_id = ? AND ticker = ?", (ev["eval_id"], ticker)).fetchone() if ev and ticker else None
            it["ranks"].append((n, r["rank"] if r else None))
    return {"items": items, "capture_at": latest[0]["captured_at_utc"] if latest else None, "screens": names}
