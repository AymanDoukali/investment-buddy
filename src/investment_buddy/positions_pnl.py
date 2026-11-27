"""What each instrument brought to the account: realized gain, unrealized gain, dividends, and what the same cash flows
would have made in the main reference ETF. Derived on read, nothing is stored.

Everything is read at one instant, the snapshot closest to the last stored bar of the reference ETF (the latest snapshot
taken on or before that day, else the latest one): positions at that snapshot, orders and dividends booked up to it, the
reference ETF at that day's close. Realized + unrealized = value + sales - purchases for every instrument (costs.py keeps
the transaction tax inside the cost), so the rows add up to the account's gain except for what is not explained.
Dividends carry only the instrument's NAME in IG's data, so they are matched by name; an unmatched name is listed apart.
"""

import sqlite3
from bisect import bisect_left
from datetime import date, datetime
from decimal import Decimal

from investment_buddy import config, costs

ZERO = Decimal(0)


def same_flows_in_etf(flows: list[tuple[date, str, Decimal]], bars: list[dict], cost: Decimal) -> Decimal | None:
    """Gain of the same cash flows put into the ETF. A purchase buys at the mean of open and close of the first bar on or
    after its day (the last bar if later), paying `cost`; a sale sells the same way at no cost, so the units can go
    negative (it is a comparison of flows, not a portfolio). Valued at the close of the last bar.
    flows: (day, "BUY" | "SELL", amount); bars: [{"day": date, "open": Decimal, "close": Decimal}] oldest first."""
    if not bars or (flows and flows[0][0] < bars[0]["day"]):
        return None
    days = [b["day"] for b in bars]
    units = bought = sold = ZERO
    for day, side, amount in flows:
        bar = bars[min(bisect_left(days, day), len(bars) - 1)]
        price = (bar["open"] + bar["close"]) / 2
        if side == "BUY":
            units += amount * (1 - cost) / price
            bought += amount
        else:
            units -= amount / price
            sold += amount
    return units * bars[-1]["close"] + sold - bought


def positions_view(conn: sqlite3.Connection) -> dict:
    cfg = config.get()
    cv = costs.cost_view(conn)
    reference_id = cfg.benchmark.instrument_ids[0]
    all_bars = [{"day": date.fromisoformat(r["bar_date"]), "open": Decimal(r["open"]), "close": Decimal(r["close"])} for r in conn.execute(
        "SELECT bar_date, open, close FROM price_bar WHERE instrument_id = ? ORDER BY bar_date", (reference_id,))]
    symbol = conn.execute("SELECT symbol FROM price_fetch WHERE instrument_id = ? ORDER BY captured_at_utc DESC LIMIT 1",
                          (reference_id,)).fetchone()
    snaps = conn.execute("SELECT snapshot_id, captured_at_utc, total_value FROM snapshot ORDER BY captured_at_utc").fetchall()
    if not snaps:
        return {"has_data": False}
    ref_day = all_bars[-1]["day"] if all_bars else None
    chosen = [s for s in snaps if ref_day and datetime.fromisoformat(s["captured_at_utc"]).date() <= ref_day] or snaps
    snap = chosen[-1]
    at = datetime.fromisoformat(snap["captured_at_utc"])
    bars = [b for b in all_bars if b["day"] <= at.date()]
    positions = {r["instrument_id"]: dict(r) for r in conn.execute(
        "SELECT p.*, i.name FROM position p JOIN instrument i USING (instrument_id) WHERE p.snapshot_id = ?", (snap["snapshot_id"],))}
    names = {**cv["names"], **{i: p["name"] for i, p in positions.items()}}
    by_name = {n: i for i, n in names.items()}

    rows: dict[str, dict] = {}

    def row(instrument_id: str) -> dict:
        return rows.setdefault(instrument_id, {
            "id": instrument_id, "name": names.get(instrument_id, instrument_id), "bought": ZERO, "sold": ZERO, "realized": ZERO,
            "unrealized": ZERO, "dividends": ZERO, "tax": ZERO, "flows": [], "qty": ZERO, "avg": None})

    for o in conn.execute("SELECT order_id, instrument_id, direction FROM executed_order"):
        f = cv["fees"][o["order_id"]]
        if datetime.fromisoformat(f["at"]) > at:
            continue
        r = row(o["instrument_id"])
        r["flows"].append((datetime.fromisoformat(f["at"]).date(), o["direction"], f["paid"]))
        if o["direction"] == "BUY":
            r["bought"] += f["paid"]
            r["tax"] += f["fee"] or ZERO
        else:
            r["sold"] += f["paid"]
    for instrument_id, events in cv["events"].items():
        done = [e for e in events if datetime.fromisoformat(e["at"]) <= at]
        if done:
            r = row(instrument_id)
            r["realized"] = sum((e["gain"] for e in done if e["gain"] is not None), ZERO)
            r["qty"], r["avg"] = done[-1]["qty"], done[-1]["avg"]
    no_cost = []
    for instrument_id, p in positions.items():
        r = row(instrument_id)
        cost = r["avg"] * Decimal(p["quantity"]) if r["avg"] is not None else None
        if cost is None:  # not rebuilt from the orders: IG's own book cost is the fallback
            cost, r["qty"] = Decimal(p["book_cost"]), Decimal(p["quantity"])
            no_cost.append(p["name"])
        r["unrealized"], r["value"] = Decimal(p["current_value"]) - cost, Decimal(p["current_value"])
    unmatched = ZERO
    for d in conn.execute("SELECT instrument_name, amount, booking_at_utc FROM ledger_entry WHERE category = ?", (cfg.ledger.dividend_category,)):
        if datetime.fromisoformat(d["booking_at_utc"]) > at:
            continue
        if d["instrument_name"] in by_name:
            row(by_name[d["instrument_name"]])["dividends"] += Decimal(d["amount"])
        else:
            unmatched += Decimal(d["amount"])

    for r in rows.values():
        r["total"] = r["realized"] + r["unrealized"] + r["dividends"]
        r["etf_gain"] = same_flows_in_etf(sorted(r["flows"]), bars, cfg.benchmark.shadow_cost_rate)
        r["vs_etf"] = None if r["etf_gain"] is None else r["total"] - r["etf_gain"]
        r["held"] = r["qty"] > 0
    isins = {r["instrument_id"]: r["isin"] for r in conn.execute("SELECT instrument_id, isin FROM instrument")}  # for the link to the page of the stock
    for r in rows.values():
        r["isin"] = isins.get(r["id"])
    ordered = sorted(rows.values(), key=lambda r: (r["total"], r["name"]))
    credited = sum((Decimal(r["amount"]) for r in conn.execute(
        "SELECT amount FROM ledger_entry WHERE type = ? AND booking_at_utc <= ?", (cfg.ledger.credit_type, snap["captured_at_utc"]))), ZERO)
    account_gain = None if snap["total_value"] is None else Decimal(snap["total_value"]) - credited
    total = sum((r["total"] for r in ordered), ZERO) + unmatched
    return {
        "has_data": True, "rows": ordered, "at": snap["captured_at_utc"], "etf": symbol["symbol"] if symbol else None,
        "etf_day": bars[-1]["day"] if bars else None, "cost": cfg.benchmark.shadow_cost_rate, "no_cost": no_cost,
        "unmatched_dividends": unmatched, "total": total, "account_gain": account_gain,
        "unexplained": None if account_gain is None else account_gain - total,
        "sum": {k: sum((r[k] for r in ordered), ZERO) for k in ("bought", "sold", "realized", "unrealized", "dividends", "tax")},
        "sum_vs_etf": sum((r["vs_etf"] for r in ordered if r["vs_etf"] is not None), ZERO),
        "vs_etf_missing": sum(1 for r in ordered if r["vs_etf"] is None),
    }
