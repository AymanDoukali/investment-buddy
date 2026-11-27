"""What each order really cost, and the position rebuilt from the orders. Derived on read, nothing is stored.

IG gives no id shared by an order and its cash ledger entry, and `cashAmount` of an order leaves out the transaction
tax that the ledger debits (the owner confirmed it is the only transaction cost). So each order is paired with the
ledger entry that fits it (amount within the tax range, booked close to the order), and fee = ledger - order amount.
A wrong pairing can only move a fee from one order to another, never change the total (every pair is one-to-one).
"""

import sqlite3
from datetime import datetime, timedelta
from decimal import Decimal

from investment_buddy import config

_C = config.get().costs
ZERO = Decimal(0)


def _t(iso: str) -> datetime:
    return datetime.fromisoformat(iso)


def pair_orders(orders: list[dict], ledger: list[dict]) -> dict[str, dict]:
    """order_id -> ledger row. Most constrained order first (fewest candidates), then the nearest in time."""
    before, after = timedelta(seconds=-_C.pairing_before_seconds), timedelta(days=_C.pairing_after_days)
    amounts = [Decimal(row["amount"]) for row in ledger]
    booked = [_t(row["booking_at_utc"]) for row in ledger]
    candidates: dict[str, list[tuple[timedelta, int]]] = {}
    for o in orders:
        cash, created = Decimal(o["cash_amount"]), _t(o["created_at_utc"])
        found = []
        for i, a in enumerate(amounts):
            gap = booked[i] - created
            if not before <= gap <= after:
                continue
            if o["direction"] == "SELL":
                fits = a > 0 and abs(a - cash) <= _C.rounding_slack
            else:
                fits = a < 0 and cash - _C.rounding_slack <= -a <= cash * (1 + _C.max_fee_rate) + _C.rounding_slack
            if fits:
                found.append((abs(gap), i))
        candidates[o["order_id"]] = sorted(found)
    used: set[int] = set()
    paired: dict[str, dict] = {}
    todo = sorted(orders, key=lambda o: (o["created_at_utc"], o["order_id"]))
    while todo:
        live = [(sum(1 for _, i in candidates[o["order_id"]] if i not in used), n, o) for n, o in enumerate(todo)]
        live = [x for x in live if x[0] > 0]
        if not live:
            break
        _, _, o = min(live, key=lambda x: (x[0], x[1]))
        _, i = next(c for c in candidates[o["order_id"]] if c[1] not in used)
        used.add(i)
        paired[o["order_id"]] = ledger[i]
        todo.remove(o)
    return paired


def cost_view(conn: sqlite3.Connection) -> dict:
    orders = [dict(r) for r in conn.execute("SELECT * FROM executed_order")]
    ledger = [dict(r) for r in conn.execute(
        "SELECT reference_id, booking_at_utc, amount FROM ledger_entry WHERE type = ?", (config.get().ledger.order_execution_type,))]
    paired = pair_orders(orders, ledger) if ledger else {}
    fees, warnings = {}, []
    for o in orders:
        cash, row = Decimal(o["cash_amount"]), paired.get(o["order_id"])
        if row is None:  # no ledger entry fits: the order amount is used and no fee is claimed
            fees[o["order_id"]] = {"fee": None, "paid": cash, "at": o["created_at_utc"]}
        else:
            paid = abs(Decimal(row["amount"]))
            fees[o["order_id"]] = {"fee": paid - cash if o["direction"] == "BUY" else ZERO, "paid": paid, "at": row["booking_at_utc"]}
    events = _replay(orders, fees, warnings)
    names = {o["instrument_id"]: o["instrument_name"] for o in orders}
    by_instrument: dict[str, dict] = {}
    for o in orders:
        if o["direction"] != "BUY":
            continue
        b = by_instrument.setdefault(o["instrument_id"], {"instrument_id": o["instrument_id"], "name": names[o["instrument_id"]], "orders": 0, "bought": ZERO, "fee": ZERO})
        b["orders"] += 1
        b["bought"] += Decimal(o["cash_amount"])
        b["fee"] += fees[o["order_id"]]["fee"] or ZERO
    for b in by_instrument.values():
        b["rate"] = b["fee"] / b["bought"] if b["bought"] else None
    return {
        "fees": fees, "events": events, "names": names, "warnings": warnings,
        "unpaired": [o["order_id"] for o in orders if o["order_id"] not in paired] if ledger else [],
        "fee_total": sum((f["fee"] or ZERO for f in fees.values()), ZERO),
        "by_instrument": sorted(by_instrument.values(), key=lambda b: (-b["fee"], b["name"])),
    }


def _replay(orders: list[dict], fees: dict, warnings: list[str]) -> dict[str, list[dict]]:
    """Per instrument, the position after each order, in execution order (booking time of the ledger entry, else the
    creation time). Average cost = what was paid (tax included) / quantity; a sale lowers the quantity at the average."""
    events: dict[str, list[dict]] = {}
    qty: dict[str, Decimal] = {}
    cost: dict[str, Decimal] = {}
    for o in sorted(orders, key=lambda o: (fees[o["order_id"]]["at"], o["order_id"])):
        i, size, f = o["instrument_id"], Decimal(o["size"]), fees[o["order_id"]]
        q, c = qty.get(i, ZERO), cost.get(i, ZERO)
        gain = None
        if o["direction"] == "BUY":
            q, c = q + size, c + f["paid"]
        else:
            if size > q:
                warnings.append(f"{o['instrument_name']}: sold {size} but only {q} held before ({f['at'][:10]})")
            avg = c / q if q else ZERO
            gain = f["paid"] - avg * size  # realized: what the sale paid minus the average cost of what left
            q = max(q - size, ZERO)
            c = avg * q
        qty[i], cost[i] = q, c
        events.setdefault(i, []).append({
            "at": f["at"], "side": o["direction"], "size": size, "unit_paid": f["paid"] / size if size else None,
            "qty": q, "avg": c / q if q else None, "gain": gain})
    return events


def quantity_check(events: dict[str, list[dict]], positions: list[dict], at: str) -> dict:
    """Rebuilt quantity of each position of a snapshot against IG's, up to the snapshot's capture time."""
    wrong = []
    for p in positions:
        held = [e for e in events.get(p["instrument_id"], []) if _t(e["at"]) <= _t(at)]
        rebuilt = held[-1]["qty"] if held else ZERO
        if abs(rebuilt - Decimal(p["quantity"])) > Decimal("1e-7"):
            wrong.append(p["name"])
    return {"positions": len(positions), "matching": len(positions) - len(wrong), "wrong": wrong}
