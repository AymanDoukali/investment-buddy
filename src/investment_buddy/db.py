"""SQLite storage. Decimals are stored as TEXT (SQLite numerics are floats, which would lose precision)."""

import json
import sqlite3
from decimal import Decimal

from investment_buddy import captures
from investment_buddy.models import CURRENCY
from investment_buddy.parsing import Parsed, parse_captures, to_utc_text

DB_PATH = captures.DATA_DIR / "investment.db"
SCHEMA_VERSION = 1
SCHEMA = """
CREATE TABLE instrument (
  instrument_id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  ticker_code TEXT NOT NULL,
  isin TEXT,
  instrument_type TEXT,
  trading_view_symbol TEXT
);
CREATE TABLE snapshot (
  snapshot_id INTEGER PRIMARY KEY,
  captured_at_utc TEXT NOT NULL,
  currency TEXT NOT NULL,
  positions_value TEXT NOT NULL,
  total_pnl_amount TEXT NOT NULL,
  total_pnl_ratio TEXT NOT NULL,
  position_count INTEGER NOT NULL,
  source_digest TEXT NOT NULL UNIQUE,
  sources TEXT NOT NULL
);
CREATE TABLE position (
  snapshot_id INTEGER NOT NULL REFERENCES snapshot,
  instrument_id TEXT NOT NULL REFERENCES instrument,
  quantity TEXT NOT NULL,
  last_price TEXT NOT NULL,
  average_price TEXT NOT NULL,
  book_cost TEXT NOT NULL,
  current_value TEXT NOT NULL,
  pnl_amount TEXT NOT NULL,
  pnl_ratio TEXT NOT NULL,
  price_updated_at_utc TEXT NOT NULL,
  PRIMARY KEY (snapshot_id, instrument_id)
);
"""


def connect(path=None) -> sqlite3.Connection:
    path = path or DB_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version == 0:
        conn.executescript(SCHEMA)
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    elif version != SCHEMA_VERSION:
        raise RuntimeError(f"database schema version {version}, expected {SCHEMA_VERSION}")
    return conn


def _text(d: Decimal) -> str:
    return format(d, "f")


def import_captures(conn: sqlite3.Connection) -> dict:
    """Parse the captures on disk and store the snapshots not stored yet. Snapshots are never modified."""
    parsed: Parsed = parse_captures()
    imported = present = 0
    with conn:
        for snap in parsed.snapshots:
            if conn.execute("SELECT 1 FROM snapshot WHERE source_digest = ?", (snap.digest,)).fetchone():
                present += 1
                continue
            for a in snap.positions:
                d = a.instrument.instrumentData
                conn.execute(
                    "INSERT INTO instrument (instrument_id, name, ticker_code) VALUES (?, ?, ?) "
                    "ON CONFLICT(instrument_id) DO UPDATE SET name = excluded.name, ticker_code = excluded.ticker_code",
                    (d.id, d.name, d.tickerCode),
                )
            cur = conn.execute(
                "INSERT INTO snapshot (captured_at_utc, currency, positions_value, total_pnl_amount, total_pnl_ratio, "
                "position_count, source_digest, sources) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (snap.captured_at_utc, CURRENCY, _text(snap.summary["positions_value"]), _text(snap.summary["total_pnl_amount"]),
                 _text(snap.summary["total_pnl_ratio"]), len(snap.positions), snap.digest, json.dumps(snap.sources)),
            )
            conn.executemany(
                "INSERT INTO position VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [(cur.lastrowid, a.instrument.instrumentData.id, _text(a.size), _text(a.instrument.lastPrice.amount),
                  _text(a.averagePrice.amount), _text(a.bookCost.amount), _text(a.currentValue.amount),
                  _text(a.totalProfitAndLossAmount.amount), _text(a.totalProfitAndLossRatio), to_utc_text(a.updatedAt))
                 for a in snap.positions],
            )
            imported += 1
        for det in parsed.details:  # reference data: filled once the details have been captured
            conn.execute(
                "INSERT INTO instrument (instrument_id, name, ticker_code, isin, instrument_type, trading_view_symbol) "
                "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(instrument_id) DO UPDATE SET isin = excluded.isin, "
                "instrument_type = excluded.instrument_type, trading_view_symbol = excluded.trading_view_symbol",
                (det.instrumentId, det.name, det.tickerCode, det.isin, det.instrumentType, det.tradingViewSymbol),
            )
    return {"imported": imported, "already_present": present, "problems": parsed.problems}


def latest_snapshot(conn: sqlite3.Connection) -> dict | None:
    snap = conn.execute("SELECT * FROM snapshot ORDER BY captured_at_utc DESC, snapshot_id DESC LIMIT 1").fetchone()
    if snap is None:
        return None
    rows = conn.execute(
        "SELECT p.*, i.name, i.ticker_code, i.isin FROM position p JOIN instrument i USING (instrument_id) "
        "WHERE p.snapshot_id = ?",
        (snap["snapshot_id"],),
    ).fetchall()
    return {"snapshot": dict(snap), "positions": sorted((dict(r) for r in rows), key=lambda r: -Decimal(r["current_value"]))}
