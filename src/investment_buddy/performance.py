"""How the account did: gain, returns and an estimate of the tax. Derived on read, nothing is stored.

Every credit of the ledger (deposit or other, whatever role the owner gave it) is money coming in from outside, so it
is a flow, not a return. Dividends and the transaction tax are inside the value, so they are inside the gain.
The tax is an estimate of the French flat tax on realized gains (sales at the weighted average cost); dividends are not
in it. Rates (returns) are floats for display; amounts stay Decimal.
"""

import sqlite3
from bisect import bisect_left, bisect_right
from datetime import date, datetime
from decimal import Decimal

from investment_buddy import config, costs, db

_T = config.get().tax
ZERO = Decimal(0)


def _day(iso: str, tz=None) -> date:
    return datetime.fromisoformat(iso).astimezone(tz).date()


def twr(points: list[tuple[date, Decimal]], flows: list[tuple[date, Decimal]]) -> float | None:
    """Time-weighted return between the first and the last point. A flow dated d is in that day's value (end of day),
    so the day's return is (value - flow) / previous value - 1. A missing day is chained across, never filled."""
    growth, started = 1.0, False
    for (d0, v0), (d1, v1) in zip(points, points[1:]):
        if v0 <= 0:
            continue
        flow = sum((a for d, a in flows if d0 < d <= d1), ZERO)
        growth *= float((v1 - flow) / v0)
        started = True
    return growth - 1 if started else None


def xirr(flows: list[tuple[date, Decimal]], end: date, value: Decimal) -> float | None:
    """Annualized money-weighted return: the rate that makes the flows (money in) grow to the final value."""
    if not flows or value <= 0:
        return None

    def gap(rate: float) -> float:
        return sum(float(a) * (1 + rate) ** ((end - d).days / 365) for d, a in flows) - float(value)

    lo, hi = -0.99, 100.0  # gap() grows with the rate, so a bisection finds the root
    if gap(lo) > 0 or gap(hi) < 0:
        return None
    for _ in range(200):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if gap(mid) < 0 else (lo, mid)
    return (lo + hi) / 2


def tax_years(realized: dict[int, Decimal], dividends: dict[int, Decimal] | None = None) -> list[dict]:
    """Per year: net realized gain, losses of earlier years used against it, tax due (debit), losses still to carry
    and the tax they could save later (credit). Gains and losses of one year offset each other first. The dividends of
    the year are taxed apart at the same rate (owner, 2026-11-27): a loss does not offset them."""
    dividends = dividends or {}
    carry: list[list] = []  # [year of the loss, amount left], oldest first
    rows = []
    for year in sorted({*realized, *dividends}):
        carry = [c for c in carry if year - c[0] <= _T.loss_carryforward_years]
        net, used = realized.get(year, ZERO), ZERO
        if net > 0:
            for c in carry:
                take = min(c[1], net - used)
                c[1] -= take
                used += take
            carry = [c for c in carry if c[1] > 0]
        elif net < 0:
            carry.append([year, -net])
        left = sum((c[1] for c in carry), ZERO)
        paid = dividends.get(year, ZERO)
        rows.append({"year": year, "net": net, "loss_used": used, "tax": (net - used) * _T.rate if net > 0 else ZERO,
                     "loss_left": left, "credit_left": left * _T.rate, "dividends": paid, "dividend_tax": paid * _T.rate if paid > 0 else ZERO})
    return rows


def realized_by_year(cv: dict, tz=None) -> dict[int, Decimal]:
    """The realized gain of each calendar year, from the sales of the rebuilt positions (costs.cost_view)."""
    realized: dict[int, Decimal] = {}
    for events in cv["events"].values():
        for e in events:
            if e["gain"] is not None:
                year = datetime.fromisoformat(e["at"]).astimezone(tz).year
                realized[year] = realized.get(year, ZERO) + e["gain"]
    return realized


def dividends_by_year(conn: sqlite3.Connection, tz=None) -> dict[int, Decimal]:
    """The dividends of the ledger, as credited, by calendar year."""
    out: dict[int, Decimal] = {}
    for r in conn.execute("SELECT booking_at_utc, amount FROM ledger_entry WHERE category = ?", (config.get().ledger.dividend_category,)):
        year = datetime.fromisoformat(r["booking_at_utc"]).astimezone(tz).year
        out[year] = out.get(year, ZERO) + Decimal(r["amount"])
    return out


def _shadow(conn: sqlite3.Connection, instrument_id: str, flows: list[tuple[date, Decimal]], dates: list[date], end: date) -> dict | None:
    """The same credits on the same dates, put into a reference ETF: each credit buys at the mean of the open and the
    close of the first trading day on or after it, paying the cost rate of config.yaml. It is valued at the close of the
    latest stored bar (days without a bar keep the last close, nothing is interpolated). None if no bar is stored."""
    bars = conn.execute("SELECT bar_date, open, close FROM price_bar WHERE instrument_id = ? ORDER BY bar_date", (instrument_id,)).fetchall()
    fetch = conn.execute("SELECT symbol FROM price_fetch WHERE instrument_id = ? ORDER BY captured_at_utc DESC LIMIT 1", (instrument_id,)).fetchone()
    if not bars:
        return None
    days = [date.fromisoformat(b["bar_date"]) for b in bars]
    if flows and flows[0][0] < days[0]:
        return {"symbol": fetch["symbol"], "error": f"the stored prices start on {days[0]}, after the first credit ({flows[0][0]})"}
    cost = config.get().benchmark.shadow_cost_rate
    buys = []  # (credit date, units bought or None if no bar yet, amount)
    for d, amount in flows:
        k = bisect_left(days, d)
        buys.append((d, None, amount) if k == len(days) else
                    (d, amount * (1 - cost) / ((Decimal(bars[k]["open"]) + Decimal(bars[k]["close"])) / 2), amount))

    def value_on(x: date) -> Decimal | None:
        k = bisect_right(days, x) - 1
        if k < 0:
            return None
        units = sum((u for d, u, _ in buys if d <= x and u is not None), ZERO)
        waiting = sum((a for d, u, a in buys if d <= x and u is None), ZERO)  # credited after the last bar: still cash
        return units * Decimal(bars[k]["close"]) + waiting

    points = [(x, v) for x in dates if (v := value_on(x)) is not None]
    value = value_on(end)
    invested = sum((a for _, a in flows), ZERO)
    gain = value - invested
    calendar = [flows[0][0].fromordinal(n) for n in range(flows[0][0].toordinal(), end.toordinal() + 1)] if flows else []
    chart = [{"t": x.isoformat(), "y": float(v)} for x in calendar if (v := value_on(x)) is not None]  # display only
    return {"chart": chart, "symbol": fetch["symbol"], "value": value, "gain": gain, "gain_ratio": gain / invested if invested else None,
            "gain_after_tax": gain - max(gain, ZERO) * _T.rate, "twr": twr(points, flows), "xirr": xirr(flows, end, value),
            "priced_until": days[-1], "error": None}


def _tax_view(conn: sqlite3.Connection, cv: dict, tz=None) -> dict:
    realized, dividends = realized_by_year(cv, tz), dividends_by_year(conn, tz)
    snap = db.latest_snapshot(conn)
    unrealized, no_cost = ZERO, []
    if snap:
        for p in snap["positions"]:
            events = cv["events"].get(p["instrument_id"])
            cost = events[-1]["avg"] * Decimal(p["quantity"]) if events and events[-1]["avg"] is not None else None
            if cost is None:  # not rebuilt from the orders: IG's own book cost is the fallback
                cost = Decimal(p["book_cost"])
                no_cost.append(p["name"])
            unrealized += Decimal(p["current_value"]) - cost
    year = datetime.fromisoformat(snap["snapshot"]["captured_at_utc"]).astimezone(tz).year if snap else date.today().year
    rows = tax_years(realized, dividends)
    now = tax_years({**realized, year: realized.get(year, ZERO) + unrealized}, dividends)
    due = sum((r["tax"] + r["dividend_tax"] for r in rows), ZERO)
    due_if_sold = sum((r["tax"] + r["dividend_tax"] for r in now), ZERO)
    return {"rows": rows, "realized": sum(realized.values(), ZERO), "unrealized": unrealized, "year": year, "no_cost": no_cost,
            "due": due, "due_if_sold": due_if_sold, "rate": _T.rate, "years": _T.loss_carryforward_years,
            "carry_left": rows[-1]["loss_left"] if rows else ZERO, "credit_left": rows[-1]["credit_left"] if rows else ZERO}


def performance_data(conn: sqlite3.Connection, tz=None) -> dict:
    series = [(date.fromisoformat(r["point_date"]), Decimal(r["value"])) for r in conn.execute(
        "SELECT h.point_date, h.value FROM value_history_point h JOIN (SELECT point_date, MAX(captured_at_utc) AS m "
        "FROM value_history_point GROUP BY point_date) x ON x.point_date = h.point_date AND x.m = h.captured_at_utc "
        "ORDER BY h.point_date")]
    credits = db.credits(conn)
    if not series or not credits:
        return {"has_data": False}
    end, value = series[-1]
    flows = [(_day(c["booking_at_utc"], tz), Decimal(c["amount"])) for c in credits if _day(c["booking_at_utc"], tz) <= end]
    totals = {k: sum((Decimal(c["amount"]) for c in credits if c["role"] == k), ZERO) for k in ("deposit", "other")}
    totals["unclassified"] = sum((Decimal(c["amount"]) for c in credits if c["role"] is None), ZERO)
    invested = sum((a for _, a in flows), ZERO)
    cv = costs.cost_view(conn)
    tax = _tax_view(conn, cv, tz)
    gain = value - invested
    dividends = Decimal(conn.execute("SELECT COALESCE(SUM(CAST(amount AS REAL)), 0) FROM ledger_entry WHERE category = ?",
                                     (config.get().ledger.dividend_category,)).fetchone()[0]).quantize(Decimal("0.01"))
    # The comparison is made on one date: the reference prices stop at the last closed day, so the portfolio is read at that date too.
    ids = list(config.get().benchmark.instrument_ids)  # only the reference ETFs: other instruments (watchlist) must not move the comparison date
    last_bar = conn.execute(f"SELECT MIN(m) FROM (SELECT MAX(bar_date) AS m FROM price_bar WHERE instrument_id IN ({','.join('?' * len(ids))}) "
                            "GROUP BY instrument_id)", ids).fetchone()[0]
    ref_series = [(d, v) for d, v in series if d <= date.fromisoformat(last_bar)] if last_bar else series
    ref_series = ref_series or series
    ref_end, ref_value = ref_series[-1]
    ref_flows = [(d, a) for d, a in flows if d <= ref_end]
    ref_gain = ref_value - sum((a for _, a in ref_flows), ZERO)
    ref = {"end": ref_end, "value": ref_value, "gain": ref_gain, "gain_after_tax": ref_gain - tax["due_if_sold"],
           "twr": twr(ref_series, ref_flows), "xirr": xirr(ref_flows, ref_end, ref_value)}
    steps, running = [], ZERO
    for d, a in flows:
        running += a
        steps.append({"t": d.isoformat(), "y": float(running)})
    steps.append({"t": end.isoformat(), "y": float(running)})  # the level lasts up to the latest day
    shadows = [s for i in config.get().benchmark.instrument_ids if (s := _shadow(conn, i, ref_flows, [d for d, _ in ref_series], ref_end))]
    return {
        "chart": {"shadows": [{"symbol": s["symbol"], "chart": s.get("chart", [])} for s in shadows], "portfolio": [{"t": d.isoformat(), "y": float(v)} for d, v in series], "money_in": steps,
                  "height": config.get().history.chart_height_px, "colors": config.get().history.palette(),
                  "currency": config.get().general.currency},
        "has_data": True, "end": end, "ref": ref, "value": value, "first_point": series[0][0], "points": len(series),
        "span_days": (end - flows[0][0]).days if flows else 0, "first_flow": flows[0][0] if flows else None,
        "invested": invested, "totals": totals, "gain": gain, "gain_ratio": gain / invested if invested else None,
        "gain_after_tax": gain - tax["due_if_sold"], "dividends": dividends,
        "unexplained": gain - tax["realized"] - tax["unrealized"] - dividends, "transaction_tax": cv["fee_total"],
        "twr": twr(series, flows), "xirr": xirr(flows, end, value), "tax": tax,
        "gaps": (end - series[0][0]).days + 1 - len(series),
        "shadows": shadows,
        "shadow_cost": config.get().benchmark.shadow_cost_rate,
    }
