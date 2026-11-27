"""The briefing of the day, at the top of the portfolio page (docs/decisions.md, 2026-11-27): what the database already says and the owner may
have to act on. Nothing is fetched, nothing is written and no LLM is asked. A section with nothing in it is empty; all empty means `calm`.

The owner's questions, in this order: is the data fresh, is a rule of mine broken, did a stock I follow come back under the price an analysis
was willing to pay, what moved, which results are due this week, which stock published results since my last advice on it, did a condition of an analysis of a stock I follow come true (to buy, or the thesis is wrong),
what waits for my answer (orders to link, a stock capture nobody sorted)."""

import sqlite3
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from investment_buddy import after_earnings, config, market_brief, order_links, portfolio, research_answer, screener, watchlist

RULES = ("over_stock_cap", "over_sector_cap", "kill_met", "review_overdue")  # the flags of portfolio.attention that break a rule of the owner
BUYS = ("BUY", "WATCH")  # what an analysis said when it gave a price to buy at (max_buy_price is for BUY, ADD and WATCH only; ADD is a held stock)


def _moves(conn: sqlite3.Connection, h: dict) -> dict:
    """The held stocks whose last price moved by `move_pct` or more since the previous snapshot, the biggest first."""
    cur, threshold = h["snapshot"], config.get().briefing.move_pct
    prev = conn.execute("SELECT snapshot_id, captured_at_utc FROM snapshot WHERE (captured_at_utc, snapshot_id) < (?, ?) "
                        "ORDER BY captured_at_utc DESC, snapshot_id DESC LIMIT 1", (cur["captured_at_utc"], cur["snapshot_id"])).fetchone()
    if prev is None:
        return {"since": None, "rows": []}
    before = {r["instrument_id"]: Decimal(r["last_price"]) for r in conn.execute("SELECT instrument_id, last_price FROM position WHERE snapshot_id = ?", (prev["snapshot_id"],))}
    stocks = {r["isin"] for r in h["rows"] if r["kind"] == "stock" and r["isin"]}
    items = []
    for r in conn.execute("SELECT p.instrument_id, p.last_price, i.name, i.isin FROM position p JOIN instrument i USING (instrument_id) WHERE p.snapshot_id = ?",
                          (cur["snapshot_id"],)):
        old = before.get(r["instrument_id"])
        if r["isin"] in stocks and old:
            change = (Decimal(r["last_price"]) / old - 1) * 100
            if abs(change) >= threshold:
                items.append({"name": r["name"], "isin": r["isin"], "change": float(change)})
    return {"since": prev["captured_at_utc"][:16].replace("T", " "), "rows": sorted(items, key=lambda m: -abs(m["change"]))}


def _week(conn: sqlite3.Connection, h: dict, followed: list[dict], as_of: date) -> dict:
    """The results due in the next `week_days` days, of the held stocks and of the watchlist, from the latest TradingView capture."""
    last = as_of + timedelta(days=config.get().briefing.week_days)
    latest = screener.latest_run(conn)
    items = []
    for r in h["rows"]:
        d = portfolio._day(r["tv"], "earnings_release_next_date")
        if d and as_of <= d <= last:
            items.append({"date": d.isoformat(), "name": r["name"], "isin": r["isin"], "held": True})
    for w in followed:
        row = watchlist._tv_row(latest[1], w["isin"], w["ticker"]) if latest else None
        d = portfolio._day(row, "earnings_release_next_date") if row else None
        if d and as_of <= d <= last:
            items.append({"date": d.isoformat(), "name": w["name"] or w["ticker"] or w["isin"], "isin": w["isin"], "held": False})
    return {"capture": latest[0]["captured_at_utc"][:10] if latest else None, "rows": sorted(items, key=lambda i: i["date"])}


def _triage(conn: sqlite3.Connection, as_of: date) -> dict | None:
    """The latest stock capture, when it is recent enough to be worth sorting and no triage of it has a valid answer yet; else None."""
    latest = screener.latest_run(conn)
    if latest is None or (as_of - date.fromisoformat(latest[0]["captured_at_utc"][:10])).days > config.get().research.guardrails.max_pack_age_days:
        return None
    done = conn.execute("SELECT 1 FROM research_pack p JOIN research_response r USING (pack_id) WHERE p.contract LIKE 'triage/%' AND p.run_id = ? AND r.valid = 1 LIMIT 1",
                        (latest[0]["run_id"],)).fetchone()
    return None if done else {"capture": latest[0]["captured_at_utc"][:10]}


def _world(conn: sqlite3.Connection, as_of: date) -> dict:
    """The latest daily world briefing (the first valid answer, compact) and whether a new daily or weekly one is due. Not an action: `calm` ignores it."""
    mc = config.get().research.market_brief
    packs = market_brief.listing(conn)
    day = next((p for p in packs if p["window"] == "daily" and p["valid"]), None)
    week = next((p for p in packs if p["window"] == "weekly" and p["valid"]), None)
    shown = None
    if day:
        card = next(a for a in reversed(research_answer.view(conn, day["pack_id"])["answers"]) if a["valid"])["card"]
        shown = {"pack_id": day["pack_id"], "age_days": (as_of - date.fromisoformat(day["date"])).days, "one_line": card["one_line"], "events": card["events"]}
    week_age = (as_of - date.fromisoformat(week["date"])).days if week else None
    return {"daily": shown, "daily_due": shown is None or shown["age_days"] > mc.window_days["daily"] - 1,
            "weekly_age": week_age, "weekly_due": week_age is None or week_age >= mc.window_days["weekly"]}


def today(conn: sqlite3.Connection, as_of: date | None = None) -> dict | None:
    """{data, rules, chances, moves, week, todo, calm}, or None without a snapshot. See the module's docstring for what each holds."""
    h = portfolio.holdings(conn)
    if h is None:
        return None
    as_of = as_of or datetime.now(timezone.utc).date()
    rc = config.get().research.portfolio_review
    held = {r["isin"] for r in h["rows"] if r["isin"]}
    followed = [dict(r) for r in conn.execute("SELECT isin, ticker, name FROM watchlist_item ORDER BY added_at_utc DESC, isin") if r["isin"] not in held]
    known = portfolio.analyses(conn, [*held, *(w["isin"] for w in followed)])

    age = (as_of - date.fromisoformat(h["snapshot"]["captured_at_utc"][:10])).days
    rules = [{"name": r["name"], "isin": r["isin"], "weight": r["weight"], "flags": [portfolio.FLAGS[f] for f in r["flags"] if f in RULES]}
             for r in portfolio.attention(h, known, as_of) if any(f in RULES for f in r["flags"])]
    chances = [{"name": w["name"] or w["ticker"] or w["isin"], "isin": w["isin"], "close": a["close"], "max": a["max_buy_price"], "currency": a["currency"],
                "expected_return": a["expected_return"], "age_days": (as_of - date.fromisoformat(a["date"])).days}
               for w in followed if (a := known.get(w["isin"])) and a["said"] in BUYS and a["max_buy_price"] is not None and a["close"] <= a["max_buy_price"]
               and a["expected_return"] > 0 and (as_of - date.fromisoformat(a["date"])).days <= rc.stale_analysis_days]
    reached = [{"name": w["name"] or w["ticker"] or w["isin"], "isin": w["isin"], "entry": a["met"]["entry"], "kill": a["met"]["kill"]}
               for w in followed if (a := known.get(w["isin"])) and (a["met"]["entry"] or a["met"]["kill"]) and (as_of - date.fromisoformat(a["date"])).days <= rc.stale_analysis_days]
    out = {"data": [{"days": age}] if age > rc.max_snapshot_age_days else [], "rules": rules, "chances": chances, "reached": reached, "moves": _moves(conn, h),
           "week": _week(conn, h, followed, as_of), "published": after_earnings.published(conn, h, followed, as_of, known), "world": _world(conn, as_of), "todo": {"orders": len(order_links.proposals(conn)["rows"]), "stale": order_links.stale(conn), "triage": _triage(conn, as_of)}}
    out["calm"] = not (out["data"] or rules or chances or reached or out["todo"]["triage"] or out["moves"]["rows"] or out["week"]["rows"] or out["published"] or out["todo"]["orders"] or out["todo"]["stale"])
    return out
