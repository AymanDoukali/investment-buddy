"""Series for the History page. Display only: values become floats for plotting, nothing is computed from them.

A price or a total is dated by the instant of its snapshot. A day without snapshot is a gap: the line is broken
there and the day is listed, never interpolated (CLAUDE.md 3.9). Days are calendar days in the machine's timezone.
"""

import sqlite3
from datetime import date, datetime, timedelta
from decimal import Decimal

from investment_buddy import config, db


def _local(iso: str, tz=None) -> datetime:
    return datetime.fromisoformat(iso).astimezone(tz)


def _x(iso: str, tz=None) -> str:
    """Local wall-clock text, the form Plotly's date axis reads without a timezone suffix."""
    return _local(iso, tz).strftime("%Y-%m-%d %H:%M:%S")


def missing_days(timestamps: list[str], tz=None) -> list[str]:
    """Calendar days strictly between the first and the last snapshot that have no snapshot."""
    present = {_local(t, tz).date() for t in timestamps}
    if len(present) < 2:
        return []
    first, last = min(present), max(present)
    days = [first + timedelta(days=n) for n in range(1, (last - first).days)]
    return [d.isoformat() for d in days if d not in present]


def with_gaps(points: list[dict], present_days: set[date]) -> list[dict]:
    """Insert an empty point between two consecutive points when a day between them has no data, so the line breaks.

    Points carry a local `t` ("YYYY-MM-DD HH:MM:SS" or "YYYY-MM-DD") and any number of value keys."""
    out: list[dict] = []
    for point in points:
        if out:
            a, b = date.fromisoformat(out[-1]["t"][:10]), date.fromisoformat(point["t"][:10])
            if any(a + timedelta(days=n) not in present_days for n in range(1, (b - a).days)):
                out.append({"t": point["t"], **{k: None for k in point if k != "t"}})
        out.append(point)
    return out


def _cumulative_deposits(conn: sqlite3.Connection, tz=None) -> list[dict]:
    rows = conn.execute(
        "SELECT e.booking_at_utc, e.amount FROM ledger_entry e JOIN ledger_role r USING (reference_id) "
        "WHERE r.role = 'deposit' ORDER BY e.booking_at_utc, e.reference_id").fetchall()
    total, points = Decimal(0), []
    for r in rows:
        total += Decimal(r["amount"])
        points.append({"t": _x(r["booking_at_utc"], tz), "y": float(total)})
    return points


def total_value_series(conn: sqlite3.Connection, tz=None) -> dict:
    all_times = [r[0] for r in conn.execute("SELECT captured_at_utc FROM snapshot ORDER BY captured_at_utc")]
    snapshot_days = {_local(t, tz).date() for t in all_times}
    snapshots = [{"t": _x(r["captured_at_utc"], tz), "y": float(r["total_value"])} for r in conn.execute(
        "SELECT captured_at_utc, total_value FROM snapshot WHERE total_value IS NOT NULL ORDER BY captured_at_utc")]
    # one value per day: the one of the latest capture that contained that day
    ig = [{"t": r["point_date"], "y": float(r["value"])} for r in conn.execute(
        "SELECT h.point_date, h.value FROM value_history_point h JOIN (SELECT point_date, MAX(captured_at_utc) AS m "
        "FROM value_history_point GROUP BY point_date) x ON x.point_date = h.point_date AND x.m = h.captured_at_utc "
        "ORDER BY h.point_date")]
    deposits = _cumulative_deposits(conn, tz)
    last_x = max((s[-1]["t"] for s in (snapshots, ig, deposits) if s), default=None)
    if deposits and last_x and last_x > deposits[-1]["t"]:
        deposits.append({"t": last_x, "y": deposits[-1]["y"]})  # the step keeps its level up to the right edge
    return {
        "ig_daily": with_gaps(ig, {date.fromisoformat(p["t"]) for p in ig}),
        "snapshots": with_gaps(snapshots, snapshot_days),
        "deposits": deposits,
        "unclassified_credits": db.credit_totals(db.credits(conn))["unclassified"]["count"],
    }


def price_series(conn: sqlite3.Connection, tz=None) -> dict:
    all_times = [r[0] for r in conn.execute("SELECT captured_at_utc FROM snapshot ORDER BY captured_at_utc")]
    snapshot_days = {_local(t, tz).date() for t in all_times}
    rows = conn.execute(
        "SELECT p.instrument_id, i.name, i.ticker_code, s.captured_at_utc, p.last_price, p.average_price, p.current_value "
        "FROM position p JOIN snapshot s USING (snapshot_id) JOIN instrument i USING (instrument_id) "
        "ORDER BY s.captured_at_utc").fetchall()
    by_id: dict[str, dict] = {}
    for r in rows:
        item = by_id.setdefault(r["instrument_id"], {"id": r["instrument_id"], "label": f"{r['ticker_code']} - {r['name']}",
                                                      "points": [], "latest_value": Decimal(0)})
        item["points"].append({"t": _x(r["captured_at_utc"], tz), "price": float(r["last_price"]), "avg": float(r["average_price"])})
        item["latest_value"] = Decimal(r["current_value"])  # rows are in time order: the last one is the latest
    instruments = sorted(by_id.values(), key=lambda i: i["label"])
    default = max(instruments, key=lambda i: i["latest_value"])["id"] if instruments else None
    for i in instruments:
        i["points"] = with_gaps(i["points"], snapshot_days)
        del i["latest_value"]
    return {"instruments": instruments, "default": default}


def history_data(conn: sqlite3.Connection, tz=None) -> dict:
    cfg = config.get().history
    timestamps = [r[0] for r in conn.execute("SELECT captured_at_utc FROM snapshot ORDER BY captured_at_utc")]
    total = total_value_series(conn, tz)
    return {
        "total": total,
        "positions": price_series(conn, tz),
        "missing_days": missing_days(timestamps, tz),
        "snapshot_count": len(timestamps),
        "has_data": len(timestamps) >= 2 or len(total["ig_daily"]) >= 2,
        "currency": config.get().general.currency,
        "height": cfg.chart_height_px,
        "colors": cfg.colors.model_dump(),
    }
