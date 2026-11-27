"""SQLite storage. Decimals are stored as TEXT (SQLite numerics are floats, which would lose precision)."""

import json
import sqlite3
from datetime import datetime, timezone
from decimal import Decimal

from investment_buddy import config
from investment_buddy.models import CURRENCY
from investment_buddy.parsing import Parsed, Problem, parse_captures, to_utc_text

_cfg = config.get()
DB_PATH = _cfg.path("database")
SCHEMA_VERSION = 18
# v2 adds snapshot.total_value / total_value_date (value history paired with the snapshot).
MIGRATE_1_TO_2 = """
ALTER TABLE snapshot ADD COLUMN total_value TEXT;
ALTER TABLE snapshot ADD COLUMN total_value_date TEXT;
"""
# v3 adds the cash ledger (transactions endpoint).
LEDGER_SCHEMA = """
CREATE TABLE IF NOT EXISTS ledger_entry (
  reference_id TEXT PRIMARY KEY,
  booking_at_utc TEXT NOT NULL,
  value_at_utc TEXT NOT NULL,
  category TEXT NOT NULL,
  type TEXT NOT NULL,
  amount TEXT NOT NULL,
  currency TEXT NOT NULL,
  instrument_name TEXT,
  source_file TEXT NOT NULL,
  source_sha256 TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ledger_capture (
  captured_at_utc TEXT PRIMARY KEY,
  window_start TEXT NOT NULL,
  window_end TEXT NOT NULL,
  entry_count INTEGER NOT NULL,
  source_file TEXT NOT NULL,
  source_sha256 TEXT NOT NULL
);
"""
# v4: the owner's classification of the credits (a credit is not necessarily a deposit, see docs/decisions.md).
# The CHECK below still lists 'bonus' because schema v4 shipped with it; the application only writes ROLES.
ROLES = ("deposit", "other")
ROLE_SCHEMA = """
CREATE TABLE IF NOT EXISTS ledger_role (
  reference_id TEXT PRIMARY KEY REFERENCES ledger_entry,
  role TEXT NOT NULL CHECK (role IN ('deposit', 'bonus', 'other')),
  decided_at_utc TEXT NOT NULL
);
"""
# v5: IG's daily total value (every point of every value/history capture, the latest capture wins per day on reading),
# and position.price_updated_at_utc renamed position_updated_at_utc: IG's updatedAt is not a price time.
HISTORY_SCHEMA = """
CREATE TABLE IF NOT EXISTS value_history_point (
  point_date TEXT NOT NULL,
  value TEXT NOT NULL,
  captured_at_utc TEXT NOT NULL,
  source_file TEXT NOT NULL,
  source_sha256 TEXT NOT NULL,
  PRIMARY KEY (point_date, captured_at_utc)
);
"""
# v6: the filled orders (orders/history). An order is an event, identified by IG's orderId, insert-only. No foreign key
# to instrument: a fully sold instrument is not in the positions, so it may not be there.
ORDERS_SCHEMA = """
CREATE TABLE IF NOT EXISTS executed_order (
  order_id TEXT PRIMARY KEY,
  created_at_utc TEXT NOT NULL,
  instrument_id TEXT NOT NULL,
  instrument_name TEXT NOT NULL,
  direction TEXT NOT NULL CHECK (direction IN ('BUY', 'SELL')),
  order_type TEXT NOT NULL,
  size TEXT NOT NULL,
  cash_amount TEXT NOT NULL,
  limit_price TEXT,
  source_file TEXT NOT NULL,
  source_sha256 TEXT NOT NULL
);
"""


# v7: daily bars of the reference ETFs (benchmark.py). A fetch is one visit of the chart (one raw frames file for one
# instrument); a bar is one closed trading day, insert-only. No foreign key to instrument: the reference ETFs may not be held.
BENCHMARK_SCHEMA = """
CREATE TABLE IF NOT EXISTS benchmark_fetch (
  fetch_id INTEGER PRIMARY KEY,
  instrument_id TEXT NOT NULL,
  symbol TEXT NOT NULL,
  captured_at_utc TEXT NOT NULL,
  bar_count INTEGER NOT NULL,
  first_bar_date TEXT NOT NULL,
  last_bar_date TEXT NOT NULL,
  source_file TEXT NOT NULL,
  source_sha256 TEXT NOT NULL,
  UNIQUE (instrument_id, source_file)
);
CREATE TABLE IF NOT EXISTS benchmark_bar (
  instrument_id TEXT NOT NULL,
  bar_date TEXT NOT NULL,
  open TEXT NOT NULL,
  high TEXT NOT NULL,
  low TEXT NOT NULL,
  close TEXT NOT NULL,
  volume TEXT NOT NULL,
  fetch_id INTEGER NOT NULL REFERENCES benchmark_fetch,
  PRIMARY KEY (instrument_id, bar_date)
);
"""


# v8: the screener (screener.py, screening.py). A run is one capture of TradingView's scanner, insert-only; a row keeps every
# value as received (JSON, floats of a third party: not IG amounts). A profile is a named set of screening settings, insert-only:
# the latest row of a name is the active one, the older ones stay as history. Results are derived on read, never stored.
SCREENING_SCHEMA = """
CREATE TABLE IF NOT EXISTS screener_run (
  run_id INTEGER PRIMARY KEY,
  captured_at_utc TEXT NOT NULL UNIQUE,
  source TEXT NOT NULL,
  library_version TEXT NOT NULL,
  query_json TEXT NOT NULL,
  row_count INTEGER NOT NULL,
  universe TEXT NOT NULL DEFAULT 'stock' CHECK (universe IN ('stock', 'etf'))
);
CREATE TABLE IF NOT EXISTS screener_row (
  run_id INTEGER NOT NULL REFERENCES screener_run,
  ticker TEXT NOT NULL,
  fields_json TEXT NOT NULL,
  PRIMARY KEY (run_id, ticker)
);
CREATE TABLE IF NOT EXISTS screening_profile (
  profile_id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  config_json TEXT NOT NULL,
  created_at_utc TEXT NOT NULL
);
"""


# v9: the screens followed every day. An evaluation is one screen applied to one capture, with the exact settings used (so it
# can be re-run); its members are the ranked stocks only. The tracking list is a setting of the owner (a row = followed).
FOLLOW_SCHEMA = """
CREATE TABLE IF NOT EXISTS screen_evaluation (
  eval_id INTEGER PRIMARY KEY,
  run_id INTEGER NOT NULL REFERENCES screener_run,
  name TEXT NOT NULL,
  config_json TEXT NOT NULL,
  evaluated_at_utc TEXT NOT NULL,
  UNIQUE (run_id, name)
);
CREATE TABLE IF NOT EXISTS screen_member (
  eval_id INTEGER NOT NULL REFERENCES screen_evaluation,
  ticker TEXT NOT NULL,
  rank INTEGER NOT NULL,
  score REAL NOT NULL,
  PRIMARY KEY (eval_id, ticker)
);
CREATE TABLE IF NOT EXISTS screen_tracking (
  name TEXT PRIMARY KEY,
  since_utc TEXT NOT NULL
);
"""


# v10: the daily bars are not only the reference ETFs' (the instruments of the watchlist will have theirs): the tables are
# renamed price_fetch / price_bar. The watchlist is the owner's list in this application, keyed by ISIN (a ticker is not
# unique); `ig_instrument_id` is the IG instrument, empty until it is given by hand (or, later, resolved by a search).
WATCHLIST_SCHEMA = """
CREATE TABLE IF NOT EXISTS watchlist_item (
  isin TEXT PRIMARY KEY,
  ticker TEXT,
  name TEXT,
  source TEXT NOT NULL,
  added_at_utc TEXT NOT NULL,
  ig_instrument_id TEXT,
  ig_status TEXT NOT NULL DEFAULT 'to_find' CHECK (ig_status IN ('to_find', 'found', 'not_found', 'ambiguous')),
  ig_checked_at_utc TEXT,
  ig_name TEXT,
  ig_type TEXT,
  ig_chart_symbol TEXT
);
"""


# v12: IG's catalogue (ig_catalog.py): one capture per instrument type, insert-only; an item is what IG's search answered
# (its id, name, code, sectors and countries as IG writes them, dividend treatment), never the signed logo address.
CATALOG_SCHEMA = """
CREATE TABLE IF NOT EXISTS ig_catalog_run (
  catalog_id INTEGER PRIMARY KEY,
  captured_at_utc TEXT NOT NULL UNIQUE,
  instrument_type TEXT NOT NULL,
  page_size INTEGER NOT NULL,
  row_count INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS ig_catalog_item (
  catalog_id INTEGER NOT NULL REFERENCES ig_catalog_run,
  ig_id TEXT NOT NULL,
  name TEXT NOT NULL,
  ticker_code TEXT NOT NULL,
  sectors_json TEXT NOT NULL,
  countries_json TEXT NOT NULL,
  dividend_treatment TEXT,
  PRIMARY KEY (catalog_id, ig_id)
);
"""


# v14: the research packs of phase 3 (research.py). A pack is stored when the owner copies its prompt, insert-only, keyed by
# the hash of its content, so that an answer pasted back later can be tied to the exact data and prompt it came from.
RESEARCH_SCHEMA = """
CREATE TABLE IF NOT EXISTS research_pack (
  pack_id TEXT PRIMARY KEY,
  contract TEXT NOT NULL,
  run_id INTEGER NOT NULL REFERENCES screener_run,
  ticker TEXT NOT NULL,
  isin TEXT,
  as_of_utc TEXT NOT NULL,
  stored_at_utc TEXT NOT NULL,
  pack_text TEXT NOT NULL,
  prompt_text TEXT NOT NULL,
  prompt_sha256 TEXT NOT NULL,
  profile TEXT
);
"""

# v15: what the owner pastes back (research_answer.py). An answer is kept as received, valid or not (insert-only, with its
# problems), and its parsed form only when it is valid. A decision is the owner's own reply to a valid answer: a journal.
ANSWER_SCHEMA = """
CREATE TABLE IF NOT EXISTS research_response (
  answer_id INTEGER PRIMARY KEY,
  pack_id TEXT NOT NULL REFERENCES research_pack,
  received_at_utc TEXT NOT NULL,
  model_label TEXT NOT NULL,
  raw_text TEXT NOT NULL,
  json_text TEXT,
  valid INTEGER NOT NULL CHECK (valid IN (0, 1)),
  errors_json TEXT NOT NULL,
  warnings_json TEXT NOT NULL,
  parsed_json TEXT
);
CREATE TABLE IF NOT EXISTS decision (
  decision_id INTEGER PRIMARY KEY,
  answer_id INTEGER NOT NULL REFERENCES research_response,
  choice TEXT NOT NULL CHECK (choice IN ('done', 'not_done', 'disagree')),
  note TEXT NOT NULL,
  decided_at_utc TEXT NOT NULL,
  subject TEXT
);
"""


# v16: the owner's reply to the joint opinion of several answers on one pack (research_answer.py). The snapshot keeps what the owner saw
# (action, order, answers counted): an answer added later must not rewrite it. Insert-only, like `decision`.
CONSENSUS_SCHEMA = """
CREATE TABLE IF NOT EXISTS consensus_decision (
  decision_id INTEGER PRIMARY KEY,
  pack_id TEXT NOT NULL REFERENCES research_pack,
  choice TEXT NOT NULL CHECK (choice IN ('done', 'not_done', 'disagree')),
  note TEXT NOT NULL,
  snapshot_json TEXT NOT NULL,
  decided_at_utc TEXT NOT NULL,
  subject TEXT
);
"""


# v18: what became of a decision the owner carried out ("done"): the order Python suggested next to it (`execution`), the IG orders that carried
# it out (`order_link`, an order may be split between several decisions) and its closing. Working notes of the owner, not records of IG: the
# owner may remove a link, and deleting an answer or a pack deletes its executions.
ORDER_LINK_SCHEMA = """
CREATE TABLE IF NOT EXISTS execution (
  execution_id INTEGER PRIMARY KEY,
  decision_kind TEXT NOT NULL CHECK (decision_kind IN ('answer', 'joint')),
  decision_id INTEGER NOT NULL,
  ref TEXT NOT NULL,
  name TEXT NOT NULL,
  direction TEXT NOT NULL CHECK (direction IN ('BUY', 'SELL')),
  suggested_amount TEXT NOT NULL,
  opened_at_utc TEXT NOT NULL,
  UNIQUE (decision_kind, decision_id)
);
CREATE TABLE IF NOT EXISTS execution_close (
  execution_id INTEGER PRIMARY KEY REFERENCES execution,
  reason TEXT NOT NULL CHECK (reason IN ('complete', 'abandoned')),
  note TEXT NOT NULL,
  closed_at_utc TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS order_link (
  link_id INTEGER PRIMARY KEY,
  order_id TEXT NOT NULL REFERENCES executed_order,
  execution_id INTEGER REFERENCES execution,
  amount TEXT NOT NULL,
  confirmed_at_utc TEXT NOT NULL
);
"""


def _migrate_16_to_17(conn: sqlite3.Connection) -> None:
    """A decision on a portfolio review is about one position (its `subject`: the ISIN, or the ticker code if IG gave none)."""
    for table in ("decision", "consensus_decision"):
        if "subject" not in {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}:  # a database built from the current schema has it
            conn.execute(f"ALTER TABLE {table} ADD COLUMN subject TEXT")


def _migrate_10_to_11(conn: sqlite3.Connection) -> None:
    """The IG id is no longer typed by the owner: it comes from a search by ISIN, with its status. A manual value is dropped."""
    columns = {r[1] for r in conn.execute("PRAGMA table_info(watchlist_item)")}
    if "ig_status" not in columns:
        conn.executescript("""
ALTER TABLE watchlist_item ADD COLUMN ig_status TEXT NOT NULL DEFAULT 'to_find' CHECK (ig_status IN ('to_find', 'found', 'not_found', 'ambiguous'));
ALTER TABLE watchlist_item ADD COLUMN ig_checked_at_utc TEXT;
ALTER TABLE watchlist_item ADD COLUMN ig_name TEXT;
ALTER TABLE watchlist_item ADD COLUMN ig_type TEXT;
ALTER TABLE watchlist_item ADD COLUMN ig_chart_symbol TEXT;
UPDATE watchlist_item SET ig_instrument_id = NULL;""")


def _migrate_9_to_10(conn: sqlite3.Connection) -> None:
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    for old, new in (("benchmark_fetch", "price_fetch"), ("benchmark_bar", "price_bar")):
        if old in tables and new not in tables:  # a database built from the current schema already has the new names
            conn.execute(f"ALTER TABLE {old} RENAME TO {new}")
    conn.executescript(WATCHLIST_SCHEMA)


PRICE_SCHEMA = BENCHMARK_SCHEMA.replace("benchmark_", "price_")  # a new database gets the new names at once


def _migrate_4_to_5(conn: sqlite3.Connection) -> None:
    conn.executescript(HISTORY_SCHEMA)
    columns = [r[1] for r in conn.execute("PRAGMA table_info(position)")]
    if "price_updated_at_utc" in columns:  # a database created with the v5 schema already has the new name
        conn.execute("ALTER TABLE position RENAME COLUMN price_updated_at_utc TO position_updated_at_utc")


def _migrate_14_to_15(conn: sqlite3.Connection) -> None:
    """The pack remembers the screen profile it was built with; the answers and the decisions get their tables."""
    if "profile" not in {r[1] for r in conn.execute("PRAGMA table_info(research_pack)")}:  # a v13 database got it with the table
        conn.execute("ALTER TABLE research_pack ADD COLUMN profile TEXT")
    conn.executescript(ANSWER_SCHEMA)


def _migrate_12_to_13(conn: sqlite3.Connection) -> None:
    """A capture belongs to one universe (stocks or ETFs); the captures already stored are stock captures."""
    if "universe" not in {r[1] for r in conn.execute("PRAGMA table_info(screener_run)")}:  # a database built from the current schema has it
        conn.execute("ALTER TABLE screener_run ADD COLUMN universe TEXT NOT NULL DEFAULT 'stock' CHECK (universe IN ('stock', 'etf'))")


MIGRATIONS = {1: MIGRATE_1_TO_2, 2: LEDGER_SCHEMA, 3: ROLE_SCHEMA, 4: _migrate_4_to_5, 5: ORDERS_SCHEMA, 6: BENCHMARK_SCHEMA,
              7: SCREENING_SCHEMA, 8: FOLLOW_SCHEMA, 9: _migrate_9_to_10, 10: _migrate_10_to_11, 11: CATALOG_SCHEMA, 12: _migrate_12_to_13,
              13: RESEARCH_SCHEMA, 14: _migrate_14_to_15, 15: CONSENSUS_SCHEMA, 16: _migrate_16_to_17, 17: ORDER_LINK_SCHEMA}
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
  sources TEXT NOT NULL,
  total_value TEXT,
  total_value_date TEXT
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
  position_updated_at_utc TEXT NOT NULL,
  PRIMARY KEY (snapshot_id, instrument_id)
);
""" + LEDGER_SCHEMA + ROLE_SCHEMA + HISTORY_SCHEMA + ORDERS_SCHEMA + PRICE_SCHEMA + SCREENING_SCHEMA + FOLLOW_SCHEMA + WATCHLIST_SCHEMA + CATALOG_SCHEMA + RESEARCH_SCHEMA + ANSWER_SCHEMA + CONSENSUS_SCHEMA + ORDER_LINK_SCHEMA


def connect(path=None, migrate: bool = True) -> sqlite3.Connection:
    """migrate=False never writes: it raises if the schema is not the current one (used by page loads)."""
    path = path or DB_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if not migrate and version != SCHEMA_VERSION:
        conn.close()
        raise RuntimeError(f"database schema version {version}, expected {SCHEMA_VERSION}: use the import button to upgrade it")
    if version == 0:
        conn.executescript(SCHEMA)
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    else:
        while version in MIGRATIONS:
            step = MIGRATIONS[version]
            conn.executescript(step) if isinstance(step, str) else step(conn)
            version += 1
            conn.execute(f"PRAGMA user_version = {version}")
        if version != SCHEMA_VERSION:
            raise RuntimeError(f"database schema version {version}, expected {SCHEMA_VERSION}")
    return conn


def _text(d: Decimal) -> str:
    return format(d, "f")


def import_captures(conn: sqlite3.Connection, since: str | None = None) -> dict:
    """Parse the captures on disk and store the snapshots not stored yet. Snapshots are never modified.

    `problems` lists every problem found on disk, old ones included; `new_problems` only those about captures
    taken at or after `since` (UTC ISO text), so that a run is not blamed for an earlier failed capture."""
    parsed: Parsed = parse_captures()
    imported = present = 0
    with conn:
        for snap in parsed.snapshots:
            # A snapshot is identified by its capture instant, not by its content: the same prices captured twice
            # (closed markets, weekend) are two snapshots. Rows stored by the first import have a content-only digest.
            if conn.execute("SELECT 1 FROM snapshot WHERE captured_at_utc = ?", (snap.captured_at_utc,)).fetchone():
                present += 1
                if snap.total_value is not None:  # the only late fill: a total value that was unknown, never an overwrite
                    conn.execute(
                        "UPDATE snapshot SET total_value = ?, total_value_date = ?, sources = ? "
                        "WHERE captured_at_utc = ? AND total_value IS NULL",
                        (_text(snap.total_value), snap.total_value_date, json.dumps(snap.sources), snap.captured_at_utc),
                    )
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
                "position_count, source_digest, sources, total_value, total_value_date) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (snap.captured_at_utc, CURRENCY, _text(snap.summary["positions_value"]), _text(snap.summary["total_pnl_amount"]),
                 _text(snap.summary["total_pnl_ratio"]), len(snap.positions), snap.digest, json.dumps(snap.sources),
                 None if snap.total_value is None else _text(snap.total_value), snap.total_value_date),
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
        ledger_new = _store_ledger(conn, parsed)
        history_new = _store_history(conn, parsed)
        orders_new = _store_orders(conn, parsed)
    new_problems = [p for p in parsed.problems if since is None or p.at >= since]
    return {"imported": imported, "already_present": present, "ledger_new": ledger_new, "history_new": history_new,
            "orders_new": orders_new,            "problems": parsed.problems, "new_problems": new_problems}


def _store_history(conn: sqlite3.Connection, parsed: Parsed) -> int:
    """Every point of every value-history capture, insert-only (a re-import adds nothing)."""
    before = conn.total_changes
    conn.executemany(
        "INSERT OR IGNORE INTO value_history_point VALUES (?, ?, ?, ?, ?)",
        [(p["point_date"], _text(p["value"]), p["captured_at_utc"], p["source_file"], p["source_sha256"])
         for p in parsed.history_points],
    )
    return conn.total_changes - before


def _store_orders(conn: sqlite3.Connection, parsed: Parsed) -> int:
    """Insert-only: an order already stored is never modified; a difference is reported."""
    new = 0
    for row in parsed.orders:
        o = row.order
        values = (to_utc_text(o.createdAt), o.instrumentId, o.instrumentName, o.direction, o.orderType, _text(o.size),
                  _text(o.cashAmount), None if o.limitPrice is None else _text(o.limitPrice))
        stored = conn.execute(
            "SELECT created_at_utc, instrument_id, instrument_name, direction, order_type, size, cash_amount, limit_price "
            "FROM executed_order WHERE order_id = ?", (o.orderId,)).fetchone()
        if stored is None:
            conn.execute("INSERT INTO executed_order VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                         (o.orderId, *values, row.source_file, row.source_sha256))
            new += 1
        elif tuple(stored) != values:
            parsed.problems.append(Problem(f"order {o.orderId} differs from the stored one: kept the stored one",
                                           datetime.now(timezone.utc).isoformat()))
    return new


def orders_view(conn: sqlite3.Connection, name_filter: str = "") -> dict:
    """The stored orders (newest first, filtered on the instrument name) and a cross-check with the cash ledger.

    The ledger has one ORDER_EXECUTION entry per filled order (signed: a buy is negative). The totals are only compared
    when both counts are equal: otherwise the orders are known to be incomplete."""
    all_rows = [dict(r) for r in conn.execute("SELECT * FROM executed_order ORDER BY created_at_utc DESC, order_id")]
    needle = name_filter.strip().lower()
    rows = [r for r in all_rows if needle in r["instrument_name"].lower()]
    for r in rows:
        r["unit_price"] = Decimal(r["cash_amount"]) / Decimal(r["size"]) if Decimal(r["size"]) else None  # derived
    ledger = conn.execute("SELECT amount FROM ledger_entry WHERE type = ?", (_cfg.ledger.order_execution_type,)).fetchall()
    has_ledger = conn.execute("SELECT 1 FROM ledger_capture LIMIT 1").fetchone() is not None
    buys = sum((Decimal(r["cash_amount"]) for r in all_rows if r["direction"] == "BUY"), Decimal(0))
    sells = sum((Decimal(r["cash_amount"]) for r in all_rows if r["direction"] == "SELL"), Decimal(0))
    check = {"stored": len(all_rows), "ledger": len(ledger) if has_ledger else None, "buys": buys, "sells": sells,
             "net_invested": buys - sells}
    if has_ledger and len(ledger) == len(all_rows):
        check["ledger_net_invested"] = -sum((Decimal(r["amount"]) for r in ledger), Decimal(0))
    return {"rows": rows, "check": check}


def _store_ledger(conn: sqlite3.Connection, parsed: Parsed) -> int:
    """Insert-only: an entry already stored is never modified; a difference is reported."""
    new = 0
    for cap in parsed.ledger_captures:
        conn.execute(
            "INSERT OR IGNORE INTO ledger_capture VALUES (:captured_at_utc, :window_start, :window_end, :entry_count, "
            ":source_file, :source_sha256)", cap)
    for row in parsed.ledger:
        t = row.tx
        values = (to_utc_text(t.bookingDate), to_utc_text(t.valueDate), t.category, t.type, _text(t.delta.amount),
                  t.delta.currency, t.instrument.name if t.instrument else None)
        stored = conn.execute(
            "SELECT booking_at_utc, value_at_utc, category, type, amount, currency, instrument_name "
            "FROM ledger_entry WHERE reference_id = ?", (t.referenceId,)).fetchone()
        if stored is None:
            conn.execute("INSERT INTO ledger_entry VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                         (t.referenceId, *values, row.source_file, row.source_sha256))
            new += 1
        elif tuple(stored) != values:
            parsed.problems.append(Problem(f"ledger entry {t.referenceId} differs from the stored one: kept the stored one",
                                           datetime.now(timezone.utc).isoformat()))
    return new


CREDIT_TYPE = _cfg.ledger.credit_type  # observed on 18 entries; NOT all of them are deposits (see docs/decisions.md)


def credits(conn: sqlite3.Connection) -> list[dict]:
    """Every credit with the role the owner gave it (None = not classified yet), oldest first."""
    rows = conn.execute(
        "SELECT e.reference_id, e.booking_at_utc, e.amount, r.role FROM ledger_entry e "
        "LEFT JOIN ledger_role r USING (reference_id) WHERE e.type = ? ORDER BY e.booking_at_utc, e.reference_id",
        (CREDIT_TYPE,),
    ).fetchall()
    return [dict(r) for r in rows]


def set_role(conn: sqlite3.Connection, reference_id: str, role: str) -> None:
    """The owner's own decision, not captured data: it can be changed. Only credits can be classified."""
    if role not in ROLES:
        raise ValueError(f"unknown role {role!r}")
    row = conn.execute("SELECT type FROM ledger_entry WHERE reference_id = ?", (reference_id,)).fetchone()
    if row is None or row["type"] != CREDIT_TYPE:
        raise ValueError("not a credit of the ledger")
    with conn:
        conn.execute(
            "INSERT INTO ledger_role VALUES (?, ?, ?) ON CONFLICT(reference_id) DO UPDATE SET "
            "role = excluded.role, decided_at_utc = excluded.decided_at_utc",
            (reference_id, role, datetime.now(timezone.utc).isoformat()),
        )


def set_roles_unclassified(conn: sqlite3.Connection, role: str = "deposit") -> int:
    """The same decision for every credit that has no role yet (a role already chosen is never overwritten). Returns how many were classified."""
    if role not in ROLES:
        raise ValueError(f"unknown role {role!r}")
    with conn:
        cur = conn.execute("INSERT INTO ledger_role SELECT e.reference_id, ?, ? FROM ledger_entry e LEFT JOIN ledger_role r USING (reference_id) "
                           "WHERE e.type = ? AND r.reference_id IS NULL", (role, datetime.now(timezone.utc).isoformat(), CREDIT_TYPE))
    return cur.rowcount


def credit_totals(credit_rows: list[dict]) -> dict:
    by_role = {r: {"count": 0, "total": Decimal(0)} for r in (*ROLES, "unclassified")}
    for c in credit_rows:
        b = by_role[c["role"] or "unclassified"]
        b["count"] += 1
        b["total"] += Decimal(c["amount"])
    return by_role


def ledger_summary(conn: sqlite3.Connection) -> dict | None:
    """Totals over the stored ledger. None if no transactions capture was imported."""
    cap = conn.execute("SELECT * FROM ledger_capture ORDER BY captured_at_utc DESC LIMIT 1").fetchone()
    if cap is None:
        return None
    rows = conn.execute("SELECT category, type, amount, booking_at_utc FROM ledger_entry").fetchall()
    credit_rows = credits(conn)
    by_role = credit_totals(credit_rows)
    by_type: dict[str, list] = {}
    for r in rows:
        if r["category"] == _cfg.ledger.dividend_category:
            n, total = by_type.get(r["type"], [0, Decimal(0)])
            by_type[r["type"]] = [n + 1, total + Decimal(r["amount"])]
    return {
        "captured_at_utc": cap["captured_at_utc"], "window_start": cap["window_start"], "window_end": cap["window_end"],
        "first_entry": min(r["booking_at_utc"] for r in rows)[:10] if rows else None, "entries": len(rows),
        "credits": {"count": len(credit_rows), "total": sum((Decimal(c["amount"]) for c in credit_rows), Decimal(0)),
                    "by_role": by_role},
        "dividends": {"count": sum(n for n, _ in by_type.values()), "total": sum((t for _, t in by_type.values()), Decimal(0)),
                      "by_type": {k: {"count": n, "total": t} for k, (n, t) in sorted(by_type.items())}},
    }


def latest_snapshot_time(conn: sqlite3.Connection) -> str | None:
    return conn.execute("SELECT MAX(captured_at_utc) FROM snapshot").fetchone()[0]


def cash(snapshot: dict) -> Decimal | None:
    """Derived, not an IG field: last value-history point minus the positions value. None if no history was paired."""
    if snapshot["total_value"] is None:
        return None
    return Decimal(snapshot["total_value"]) - Decimal(snapshot["positions_value"])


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
