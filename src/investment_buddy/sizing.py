"""The order Python suggests next to a decision (phase 3, docs/decisions.md 2026-11-26): an amount in euros, never a quantity,
because the owner places his orders on IG as an amount. The LLM gives an action and a conviction; the size is computed here.

BUY and ADD aim at a target weight of the account that depends on the conviction, limited by the maximum weight of a stock, the
maximum weight of the sector and the cash. The caps only stop new buying: a position already above a cap is never sold for it.
TRIM sells down to a target weight too, but the conviction of a sale is the confidence in selling: the surer the model, the lower the
target (the table of BUY and ADD read the other way round). EXIT sells the whole position. An order below the minimum amount is not proposed."""

import sqlite3
from decimal import ROUND_DOWN, Decimal

from investment_buddy import config, db, screener

ZERO = Decimal(0)
SELLING = {"low": "high", "medium": "medium", "high": "low"}  # conviction of a TRIM -> the conviction whose target weight it aims at
LIMIT_NOTES = {  # what stopped a buy at this amount, then what blocks it when nothing is left
    "target": ("to reach the target weight", "already at or above the target weight"),
    "stock": ("capped by the maximum weight of a stock", "the maximum weight of a stock is reached"),
    "sector": ("capped by the maximum weight of the sector", "the maximum weight of the sector is reached"),
    "cash": ("capped by the available cash", "no cash available"),
}


def _sector_value(conn: sqlite3.Connection, snap: dict, sector: str | None) -> Decimal | None:
    """The value held in a sector, the sector of each position being TradingView's (by ISIN, latest stock capture). None without a sector;
    a position whose ISIN is not in the capture (an ETF, a delisted stock) has no sector and counts for none."""
    latest = screener.latest_run(conn)
    if sector is None or latest is None:
        return None
    sectors = dict(zip(latest[1]["isin"], latest[1]["sector"]))
    return sum((Decimal(p["current_value"]) for p in snap["positions"] if sectors.get(p["isin"]) == sector), ZERO)


def suggest(conn: sqlite3.Connection, isin: str | None, sector: str | None, action: str, conviction: str) -> dict:
    """{kind: buy | sell | none, amount (euros, whole, or None), note (a fixed English phrase), weight_now, weight_after (% of the account),
    sector, sector_weight, sector_max, target_pct}."""
    cfg = config.get().research.sizing
    out = {"kind": "none", "amount": None, "note": "no snapshot of the account yet", "weight_now": None, "weight_after": None, "sector": sector,
           "sector_weight": None, "sector_max": float(cfg.max_sector_weight_pct), "target_pct": float(cfg.target_weight_pct[conviction])}
    snap = db.latest_snapshot(conn)
    if snap is None:
        return out
    s = snap["snapshot"]
    total = Decimal(s["total_value"] or s["positions_value"])
    cash = db.cash(s)  # None when the account's total was not captured: the cash limit cannot be applied
    held = sum((Decimal(p["current_value"]) for p in snap["positions"] if isin and p["isin"] == isin), ZERO)
    weight = lambda v: float(v / total * 100)  # noqa: E731
    sector_value = _sector_value(conn, snap, sector)
    out["weight_now"] = out["weight_after"] = weight(held)
    out["sector_weight"] = None if sector_value is None else weight(sector_value)
    target = total * cfg.target_weight_pct[conviction] / 100

    if action in ("BUY", "ADD"):
        rooms = {"target": target - held, "stock": total * cfg.max_stock_weight_pct / 100 - held}
        if sector_value is not None:
            rooms["sector"] = total * cfg.max_sector_weight_pct / 100 - sector_value
        if cash is not None:
            rooms["cash"] = cash
        limit, room = min(rooms.items(), key=lambda kv: kv[1])
        amount = room.to_integral_value(rounding=ROUND_DOWN)
        if room <= 0:
            out["note"] = LIMIT_NOTES[limit][1]
        elif amount < cfg.min_order_eur:
            out["note"] = "below the minimum order"
        else:
            out.update(kind="buy", amount=amount, note=LIMIT_NOTES[limit][0], weight_after=weight(held + amount))
    elif action == "TRIM":
        target = total * cfg.target_weight_pct[SELLING[conviction]] / 100
        out["target_pct"] = float(cfg.target_weight_pct[SELLING[conviction]])
        amount = (held - target).to_integral_value(rounding=ROUND_DOWN)
        if held <= target:
            out["note"] = "already at or below the target weight"
        elif amount < cfg.min_order_eur:
            out["note"] = "below the minimum order"
        else:
            out.update(kind="sell", amount=amount, note="to reach the target weight", weight_after=weight(held - amount))
    elif action == "EXIT":
        if held <= 0:
            out["note"] = "no position to sell"
        else:
            out.update(kind="sell", amount=held.quantize(Decimal("0.01"), rounding=ROUND_DOWN), note="the whole position", weight_after=0.0)
    else:
        out["note"] = "no order for this action"
    return out
