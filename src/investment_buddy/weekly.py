"""My week in figures, at the top of the Briefings page (docs/decisions.md, 2026-11-27): did the account do better than the passive alternative,
what did the owner do, what waits. Derived on read from what the database holds: nothing is fetched, nothing is written, no LLM is asked.

The return of the account is the time-weighted one of `performance.twr` (the deposits do not count as a gain). The return of a reference ETF is
the change of its close between the same two days, without any cost (the shadow portfolio of the Performance page pays a purchase cost, which
would bias a short window). Both are gross of tax and fees. The comparison is made at the last day every reference ETF has a price, as on the
Performance page. A short window proves nothing: it is shown with a note."""

import sqlite3
from bisect import bisect_right
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from investment_buddy import briefing, config, db, order_links, performance, portfolio


def _close(conn: sqlite3.Connection, instrument_id: str, day: date) -> Decimal | None:
    r = conn.execute("SELECT close FROM price_bar WHERE instrument_id = ? AND bar_date <= ? ORDER BY bar_date DESC LIMIT 1", (instrument_id, day.isoformat())).fetchone()
    return Decimal(r["close"]) if r else None


def _returns(conn: sqlite3.Connection, series: list, flows: list, days: int | None) -> dict:
    """The return of the account and of each reference ETF between the day `days` before the last priced day (the closest point on or before it) and
    that last day; the whole history when `days` is None."""
    end = series[-1][0]
    dates = [d for d, _ in series]
    start = dates[0] if days is None else dates[max(bisect_right(dates, end - timedelta(days=days)) - 1, 0)]
    mine = performance.twr([(d, v) for d, v in series if d >= start], flows)
    etfs = []
    for i in config.get().benchmark.instrument_ids:
        sym = conn.execute("SELECT symbol FROM price_fetch WHERE instrument_id = ? ORDER BY captured_at_utc DESC LIMIT 1", (i,)).fetchone()
        a, b = _close(conn, i, start), _close(conn, i, end)
        ret = float(b / a - 1) if a and b else None
        etfs.append({"symbol": sym["symbol"] if sym else i, "ret": ret, "diff": None if ret is None or mine is None else (mine - ret) * 100})
    span = (end - start).days
    return {"days": span, "from": start, "to": end, "mine": mine, "etfs": etfs, "short": span < config.get().weekly.min_days_to_judge}


def _orders(conn: sqlite3.Connection, since: date) -> dict:
    """The orders of the last days with what became of each: linked to a decision, the owner's own initiative, still to link, or history."""
    cutoff = config.get().order_links.legacy_before.isoformat()
    links: dict[str, set] = {}
    for r in conn.execute("SELECT order_id, execution_id FROM order_link"):
        links.setdefault(r["order_id"], set()).add(r["execution_id"] is not None)
    waiting = {r["order_id"] for r in order_links.proposals(conn)["rows"]}
    rows, bought, sold = [], Decimal(0), Decimal(0)
    for o in conn.execute("SELECT order_id, created_at_utc, instrument_name, direction, cash_amount FROM executed_order WHERE created_at_utc >= ? ORDER BY created_at_utc DESC",
                          (since.isoformat(),)):
        amount = abs(Decimal(o["cash_amount"]))
        bought, sold = (bought + amount, sold) if o["direction"] == "BUY" else (bought, sold + amount)
        state = ("history" if o["created_at_utc"][:10] < cutoff else "to_link" if o["order_id"] in waiting else
                 "decision" if True in links.get(o["order_id"], ()) else "own")
        rows.append({"when": o["created_at_utc"][:16].replace("T", " "), "name": o["instrument_name"], "side": o["direction"], "amount": amount, "state": state})
    return {"rows": rows, "bought": bought, "sold": sold, "to_link": sum(r["state"] == "to_link" for r in rows)}


def _decisions(conn: sqlite3.Connection, since: date) -> dict:
    counts = {"done": 0, "not_done": 0, "disagree": 0}
    for table in ("decision", "consensus_decision"):
        for r in conn.execute(f"SELECT choice, COUNT(*) AS n FROM {table} WHERE decided_at_utc >= ? GROUP BY choice", (since.isoformat(),)):
            counts[r["choice"]] += r["n"]
    open_ = conn.execute("SELECT COUNT(*) FROM execution e LEFT JOIN execution_close c USING (execution_id) WHERE c.execution_id IS NULL").fetchone()[0]
    return {"counts": counts, "open": open_}


def review(conn: sqlite3.Connection, as_of: date | None = None) -> dict | None:
    """{windows, orders, decisions, reminders, since}, or None without a value history. `windows` holds one entry per configured window, then the whole history."""
    series = [(date.fromisoformat(r["point_date"]), Decimal(r["value"])) for r in conn.execute(
        "SELECT h.point_date, h.value FROM value_history_point h JOIN (SELECT point_date, MAX(captured_at_utc) AS m "
        "FROM value_history_point GROUP BY point_date) x ON x.point_date = h.point_date AND x.m = h.captured_at_utc ORDER BY h.point_date")]
    if not series:
        return None
    as_of = as_of or datetime.now(timezone.utc).date()
    flows = [(performance._day(c["booking_at_utc"]), Decimal(c["amount"])) for c in db.credits(conn)]
    ids = list(config.get().benchmark.instrument_ids)  # the comparison is made where every reference ETF has a price
    last_bar = conn.execute(f"SELECT MIN(m) FROM (SELECT MAX(bar_date) AS m FROM price_bar WHERE instrument_id IN ({','.join('?' * len(ids))}) GROUP BY instrument_id)", ids).fetchone()[0]
    ref = [(d, v) for d, v in series if last_bar is None or d <= date.fromisoformat(last_bar)] or series
    ref_flows = [(d, a) for d, a in flows if d <= ref[-1][0]]
    since = as_of - timedelta(days=7)
    world = briefing._world(conn, as_of)
    today = briefing.today(conn, as_of)
    overdue = [r["name"] for r in (today["rules"] if today else []) if portfolio.FLAGS["review_overdue"] in r["flags"]]
    windows = []
    for n in [*config.get().weekly.windows, None]:
        w = _returns(conn, ref, ref_flows, n)
        if not windows or w["from"] != windows[-1]["from"]:  # a history shorter than a window: the same figures are not shown twice
            windows.append(w)
    return {"windows": windows, "since": since,
            "orders": _orders(conn, since), "decisions": _decisions(conn, since),
            "reminders": {"weekly_due": world["weekly_due"], "weekly_age": world["weekly_age"], "overdue": overdue}}
