"""Capture of the screening universe from TradingView's scanner (unofficial endpoint, tradingview-screener): what IG's catalogue offers,
asked for by code in chunks, plus the ISINs held or watched (decision of 2026-11-27).

Run it from the Screening page (button) or with `python -m investment_buddy.screener`. It contacts TradingView only;
IG is never touched. The values are stored exactly as received, dated by our own capture instant."""

import json
import sqlite3
import threading
from datetime import date, datetime, timezone
from importlib.metadata import version

import pandas as pd
from tradingview_screener import And, Column, Query

from investment_buddy import config, db, ig_catalog, screening

_cfg = config.get().screening


def _query(fields: list[str], row_limit: int, condition, *more, where2=None) -> Query:
    """set_markets() with no argument: the global address, one unit (US dollars) for every country. `where()` replaces the library's default
    `is_primary` filter: the secondary listings are asked for."""
    query = Query().select(*fields).set_markets().where(condition, *more)
    return (query.where2(where2) if where2 is not None else query).limit(row_limit)


def _fetch(conn: sqlite3.Connection, instrument_type: str, fields: list[str], row_limit: int, *more, where2=None) -> pd.DataFrame:
    """Every listing TradingView has for the codes of IG's catalogue (chunks of `max_names_per_request`) and for the ISINs held or watched,
    then only what IG offers, one row per ISIN. `where()` replaces the library's default `is_primary` filter: the secondary listings are asked for.
    A truncated answer is refused: a partial universe would bias every rank."""
    names = ig_catalog.codes(conn, instrument_type)
    if not names:
        raise ValueError(f"no IG catalogue of {instrument_type} captured yet: capture it first (Sync page)")
    size, isins = _cfg.max_names_per_request, ig_catalog.known_isins(conn)
    asked = [Column("name").isin(names[i:i + size]) for i in range(0, len(names), size)] + ([Column("isin").isin(isins)] if isins else [])
    frames = []
    for condition in asked:
        total, df = _query(fields, row_limit, condition, *more, where2=where2).get_scanner_data()
        if total > len(df):
            raise ValueError(f"TradingView reports {total} {instrument_type} rows but sent {len(df)}: raise the row_limit of the capture")
        frames.append(df)
    return ig_catalog.keep(conn, pd.concat(frames).drop_duplicates("ticker"), instrument_type)


def capture(conn: sqlite3.Connection) -> dict:
    """Fetch the stocks of IG's catalogue and store them as one run."""
    cap = _cfg.capture
    at = datetime.now(timezone.utc).isoformat()
    df = _fetch(conn, "STOCK", cap.fields, cap.row_limit, Column("typespecs").has([cap.typespec]))
    query = {"scope": "IG catalogue and held ISINs, global address", "typespec": cap.typespec, "fields": cap.fields}
    return store(conn, df, query, at)


def capture_etf(conn: sqlite3.Connection) -> dict:
    """The ETFs of IG's catalogue (every listing asked for, one row per ISIN kept), stored as a run of the `etf` universe."""
    cap = _cfg.etf.capture
    at = datetime.now(timezone.utc).isoformat()
    df = _fetch(conn, "ETF", cap.fields, cap.row_limit, where2=And(Column("type") == cap.type, Column("typespecs").has([cap.typespec])))
    return store(conn, df, {"scope": "IG catalogue and held ISINs, global address", "type": cap.type, "typespec": cap.typespec, "fields": cap.fields}, at, "etf")


def store(conn: sqlite3.Connection, df: pd.DataFrame, query: dict, at: str, universe: str = "stock") -> dict:
    """Insert one run, then evaluate the followed screens on it (stocks only; the run stays stored even if an evaluation fails)."""
    rows = df.astype(object).where(df.notna(), None).to_dict("records")  # NaN is not valid JSON
    with conn:
        run_id = conn.execute(
            "INSERT INTO screener_run (captured_at_utc, source, library_version, query_json, row_count, universe) VALUES (?, ?, ?, ?, ?, ?)",
            (at, _cfg.source, version("tradingview-screener"), json.dumps(query), len(rows), universe)).lastrowid
        conn.executemany(
            "INSERT INTO screener_row VALUES (?, ?, ?)",
            [(run_id, r.pop("ticker"), json.dumps(r, default=lambda o: o.item())) for r in rows])
    if universe == "etf":
        return {"run_id": run_id, "captured_at_utc": at, "rows": len(rows), "evaluations": []}
    try:
        evaluations = screening.record_tracked(conn, run_id, ig_catalog.mark(conn, df), at)
    except (ValueError, KeyError) as e:
        raise ValueError(f"capture {run_id} stored, but the followed screens could not be evaluated: {e}") from e
    return {"run_id": run_id, "captured_at_utc": at, "rows": len(rows), "evaluations": evaluations}


def captured_today(conn: sqlite3.Connection) -> bool:
    """The once-a-day rule, on the machine's local date (same as the reference ETFs)."""
    last = conn.execute("SELECT MAX(captured_at_utc) FROM screener_run WHERE universe = 'stock'").fetchone()[0]
    return bool(last) and datetime.fromisoformat(last).astimezone().date() == date.today()


def daily(conn: sqlite3.Connection) -> dict:
    """What the scheduled run does: one capture per local day, followed screens included."""
    return {"skipped": "already captured today"} if captured_today(conn) else capture(conn)


_runs: dict = {}  # stamp (database, run, IG catalogue) -> (run, frame): a run never changes, and reading 17,000 JSON rows takes over a second
_evaluations: dict = {}  # stamp + profile + instant -> evaluated frame
_KEPT = 4  # shortcut: kept in this process only and never invalidated by time, only by a new capture or catalogue; a restart empties it


_lock = threading.RLock()  # a request that arrives while the start-up warm-up reads the same run waits for it instead of reading it twice


def _remember(cache: dict, key, make):
    with _lock:
        if key not in cache:
            while len(cache) >= _KEPT:
                cache.pop(next(iter(cache)))
            cache[key] = make()
        return cache[key]


def _stamp(conn: sqlite3.Connection, run_id: int) -> tuple:
    """What the cached results of a run depend on: the database file, the run, and the IG catalogue that marked it."""
    file = conn.execute("PRAGMA database_list").fetchone()["file"]
    at = conn.execute("SELECT captured_at_utc FROM screener_run WHERE run_id = ?", (run_id,)).fetchone()
    return file, run_id, at and at[0], ig_catalog.latest_id(conn)


def load_run(conn: sqlite3.Connection, run_id: int) -> tuple[dict, pd.DataFrame]:
    """A run and its rows (one column per field, plus `ticker`, plus `in_ig`). The frame is shared: never modify it."""
    def read():
        run = conn.execute("SELECT * FROM screener_run WHERE run_id = ?", (run_id,)).fetchone()
        rows = conn.execute("SELECT ticker, fields_json FROM screener_row WHERE run_id = ?", (run_id,)).fetchall()
        df = pd.DataFrame([{"ticker": r["ticker"], **json.loads(r["fields_json"])} for r in rows])
        return dict(run), ig_catalog.mark(conn, df) if run["universe"] == "stock" else df  # the IG stock catalogue only marks stocks
    return _remember(_runs, _stamp(conn, run_id), read)


def evaluated(conn: sqlite3.Connection, run_id: int, p: config.Profile, now: datetime | None = None) -> pd.DataFrame:
    """screening.evaluate on a stored run, remembered: the same page, another page of it or the followed screen costs nothing the second time."""
    when = now.isoformat() if now else date.today().isoformat()  # without `now` the age of the results moves once a day
    key = (*_stamp(conn, run_id), p.model_dump_json(), when)
    return _remember(_evaluations, key, lambda: screening.evaluate(load_run(conn, run_id)[1], p, now))


def latest_run(conn: sqlite3.Connection, universe: str = "stock") -> tuple[dict, pd.DataFrame] | None:
    """The newest run of a universe (stocks or ETFs) and its rows; None if nothing was captured yet."""
    last = conn.execute("SELECT run_id FROM screener_run WHERE universe = ? ORDER BY captured_at_utc DESC LIMIT 1", (universe,)).fetchone()
    return None if last is None else load_run(conn, last["run_id"])


if __name__ == "__main__":
    connection = db.connect()
    try:
        print(capture(connection))
    finally:
        connection.close()
