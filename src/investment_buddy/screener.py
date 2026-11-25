"""Capture of the screening universe: one request to TradingView's scanner (unofficial endpoint, tradingview-screener).

Run it from the Screening page (button) or with `python -m investment_buddy.screener`. It contacts TradingView only;
IG is never touched. The values are stored exactly as received, dated by our own capture instant."""

import json
import sqlite3
from datetime import date, datetime, timezone
from importlib.metadata import version

import pandas as pd
from tradingview_screener import Column, Query

from investment_buddy import config, db, ig_catalog, screening

_cfg = config.get().screening


def _query(cap: config.Capture) -> Query:
    conditions = [Column("market_cap_basic") >= cap.market_cap_min, Column("typespecs").has([cap.typespec])]
    if cap.primary_listing_only:
        conditions.append(Column("is_primary") == True)  # noqa: E712 (the library builds a filter from the operator)
    # set_markets() with no argument: the global address, one request for the whole world, amounts in US dollars
    return Query().select(*cap.fields).set_markets().where(*conditions).limit(cap.row_limit)


def capture(conn: sqlite3.Connection) -> dict:
    """Fetch the universe and store it as one run. A truncated answer is refused: a partial universe would bias every rank."""
    cap = _cfg.capture
    at = datetime.now(timezone.utc).isoformat()
    total, df = _query(cap).get_scanner_data()
    if total > len(df):
        raise ValueError(f"TradingView reports {total} stocks but sent {len(df)}: raise screening.capture.row_limit")
    query = {"scope": "world, global address", "typespec": cap.typespec, "primary_listing_only": cap.primary_listing_only,
             "market_cap_min": cap.market_cap_min, "fields": cap.fields}
    return store(conn, df, query, at)


def store(conn: sqlite3.Connection, df: pd.DataFrame, query: dict, at: str) -> dict:
    """Insert one run, then evaluate the followed screens on it (the run stays stored even if an evaluation fails)."""
    rows = df.astype(object).where(df.notna(), None).to_dict("records")  # NaN is not valid JSON
    with conn:
        run_id = conn.execute(
            "INSERT INTO screener_run (captured_at_utc, source, library_version, query_json, row_count) VALUES (?, ?, ?, ?, ?)",
            (at, _cfg.source, version("tradingview-screener"), json.dumps(query), len(rows))).lastrowid
        conn.executemany(
            "INSERT INTO screener_row VALUES (?, ?, ?)",
            [(run_id, r.pop("ticker"), json.dumps(r, default=lambda o: o.item())) for r in rows])
    try:
        evaluations = screening.record_tracked(conn, run_id, ig_catalog.mark(conn, df), at)
    except (ValueError, KeyError) as e:
        raise ValueError(f"capture {run_id} stored, but the followed screens could not be evaluated: {e}") from e
    return {"run_id": run_id, "captured_at_utc": at, "rows": len(rows), "evaluations": evaluations}


def captured_today(conn: sqlite3.Connection) -> bool:
    """The once-a-day rule, on the machine's local date (same as the reference ETFs)."""
    last = conn.execute("SELECT MAX(captured_at_utc) FROM screener_run").fetchone()[0]
    return bool(last) and datetime.fromisoformat(last).astimezone().date() == date.today()


def daily(conn: sqlite3.Connection) -> dict:
    """What the scheduled run does: one capture per local day, followed screens included."""
    return {"skipped": "already captured today"} if captured_today(conn) else capture(conn)


def load_run(conn: sqlite3.Connection, run_id: int) -> tuple[dict, pd.DataFrame]:
    """A run and its rows (one column per field, plus `ticker`)."""
    run = conn.execute("SELECT * FROM screener_run WHERE run_id = ?", (run_id,)).fetchone()
    rows = conn.execute("SELECT ticker, fields_json FROM screener_row WHERE run_id = ?", (run_id,)).fetchall()
    return dict(run), ig_catalog.mark(conn, pd.DataFrame([{"ticker": r["ticker"], **json.loads(r["fields_json"])} for r in rows]))


def latest_run(conn: sqlite3.Connection) -> tuple[dict, pd.DataFrame] | None:
    """The newest run and its rows; None if nothing was captured yet."""
    last = conn.execute("SELECT run_id FROM screener_run ORDER BY captured_at_utc DESC LIMIT 1").fetchone()
    return None if last is None else load_run(conn, last["run_id"])


if __name__ == "__main__":
    connection = db.connect()
    try:
        print(capture(connection))
    finally:
        connection.close()
