"""What a suggested order costs (phase 3, docs/decisions.md 2026-11-27): information next to the order, never a change of its amount.

A sale: the gain it realizes (the part of the position sold, at the weighted average cost rebuilt from the orders, IG's book cost when the
orders do not rebuild it), the tax it ADDS to the year (the flat tax with the losses of the year and the carried ones, as the Performance page
computes it; a loss adds nothing now and is carried) and the cash left after that tax. A purchase: the transaction tax, only when the same
instrument was bought before, at the rate observed on those purchases (the rate depends on the instrument: no rule by country is assumed).
The dividends of the year offset the losses and are offset by them (owner, 2026-11-27), so they count in that tax. Derived on read, nothing is stored."""

import sqlite3
from datetime import datetime, timezone
from decimal import Decimal

from investment_buddy import costs, db, performance

ZERO = Decimal(0)


def _buy(conn: sqlite3.Connection, cv: dict, isin: str, amount: Decimal) -> dict:
    row = conn.execute("SELECT instrument_id FROM instrument WHERE isin = ?", (isin,)).fetchone()
    b = next((b for b in cv["by_instrument"] if row and b["instrument_id"] == row["instrument_id"]), None)
    if b is None or b["rate"] is None:
        return {"kind": "buy", "rate": None}
    return {"kind": "buy", "rate": b["rate"], "fee": amount * b["rate"], "orders": b["orders"]}


def _sell(conn: sqlite3.Connection, cv: dict, isin: str, amount: Decimal) -> dict | None:
    snap = db.latest_snapshot(conn)
    p = next((p for p in snap["positions"] if p["isin"] == isin), None) if snap else None
    if p is None or Decimal(p["current_value"]) <= 0:
        return None
    events = cv["events"].get(p["instrument_id"])
    avg = events[-1]["avg"] if events else None
    value = Decimal(p["current_value"])
    share = min(amount / value, Decimal(1))
    cost = (avg * Decimal(p["quantity"]) if avg is not None else Decimal(p["book_cost"])) * share
    gain = amount - cost
    realized, dividends = performance.realized_by_year(cv), performance.dividends_by_year(conn)
    year = datetime.now(timezone.utc).astimezone().year
    before = sum((r["tax"] for r in performance.tax_years(realized, dividends)), ZERO)
    after = sum((r["tax"] for r in performance.tax_years({**realized, year: realized.get(year, ZERO) + gain}, dividends)), ZERO)
    return {"kind": "sell", "gain": gain, "tax": after - before, "net": amount - (after - before), "book_cost_used": avg is None}


def estimate(conn: sqlite3.Connection, isin: str | None, order: dict) -> dict | None:
    """The costs of a suggested buy or sale (see the module's text); None for anything else or when the position cannot be found."""
    if not isin or order["kind"] not in ("buy", "sell") or order["amount"] is None:
        return None
    cv = costs.cost_view(conn)
    return _buy(conn, cv, isin, order["amount"]) if order["kind"] == "buy" else _sell(conn, cv, isin, order["amount"])
