"""The advice on a stock, updated after its results (phase 3, docs/decisions.md 2026-11-27): prompt P5.

A stock that published its results since the last advice (a deep dive, or an earlier update) gets a short pack: that advice, the data of today
(IG's prices, the TradingView capture, the position) and nothing else (no screen, no peers). The answer redoes the decision and the forecast and says
what the results changed; it goes through the same card, journal and track record as a deep dive. An advice too old to be updated is refused: a full
deep dive is what the stock needs then. Nothing is fetched here."""

import json
import sqlite3
from datetime import date, datetime, timedelta, timezone

from investment_buddy import config, portfolio, research, research_answer, screener, watchlist


def _trigger(t: dict) -> str:
    return f"{t['field']} {t['op']} {t['value']:g}: {t['why']}" if "field" in t else t["manual"]


def _previous(conn: sqlite3.Connection, ans: sqlite3.Row) -> str:
    """The advice given, as a block of the pack. The cost basis of the position is not in it (it never was)."""
    pack, data = research_answer.pack_row(conn, ans["pack_id"]), json.loads(ans["parsed_json"])
    r, d, f = data["result"], data["result"]["decision"], data["result"]["forecast"]
    price = research.pack_price(pack["pack_text"])
    rows = [("given on", ans["received_at_utc"][:10]), ("action", d["action"]), ("conviction", d["conviction"]), ("max_buy_price", d["max_buy_price"] if d["max_buy_price"] is not None else "n/a"),
            ("close then", f"{price[0]:g} {price[1]} on {price[2]}" if price else "n/a"), ("p_beat_benchmark", f["p_beat_benchmark"]),
            ("fair_value", f"{f['fair_value']['low']:g} to {f['fair_value']['high']:g}"), ("review_by", d["review_by"]), ("why", d["why"])]
    lines = ["## Previous advice", research._table(("field", "value"), rows), "",
             research._table(("case", "p", "price", "driver"), [(s["case"], s["p"], f"{s['price']:g}", s["driver"]) for s in f["scenarios"]]), "",
             "Kill criteria then:", *(f"- {_trigger(t)}" for t in d["kill_criteria"])]
    if "thesis" in r:
        lines += ["", "Thesis then:", *(f"- {k}: {v}" for k, v in r["thesis"].items())]
    return "\n".join(lines)


def build_pack(conn: sqlite3.Connection, isin: str, now: datetime | None = None) -> dict:
    """The pack and the prompt of the update of the latest advice on this ISIN. ValueError (with the reason) if there is no advice, or if it is too
    old to be updated; the errors of research.build_pack (no capture, no IG prices) pass through."""
    cfg = config.get().research
    ans = portfolio.latest_answer(conn, isin)
    if ans is None:
        raise ValueError("no analysis of this stock yet: run a deep dive first")
    age = ((now or datetime.now(timezone.utc)) - datetime.fromisoformat(ans["received_at_utc"])).days
    if age > cfg.portfolio_review.stale_analysis_days:
        raise ValueError(f"the last analysis of this stock is {age} days old (limit {cfg.portfolio_review.stale_analysis_days}): run a full deep dive instead")
    return research.build_pack(conn, isin=isin, contract=cfg.after_earnings.contract, previous=_previous(conn, ans))


def published(conn: sqlite3.Connection, h: dict, followed: list[dict], as_of: date, known: dict[str, dict]) -> list[dict]:
    """The held or followed stocks whose last results (TradingView's date, in the latest capture) were published within `published_days` and that no
    analysis made since holds yet: {date, name, isin, held, refresh}. `refresh`: the advice is recent enough to be updated, else a deep dive is needed."""
    days, stale = config.get().research.after_earnings.published_days, config.get().research.portfolio_review.stale_analysis_days
    latest = screener.latest_run(conn)
    stocks = [(r["name"], r["isin"], r["tv"], True) for r in h["rows"]]
    stocks += [(w["name"] or w["ticker"] or w["isin"], w["isin"], watchlist._tv_row(latest[1], w["isin"], w["ticker"]) if latest else None, False) for w in followed]
    out = []
    for name, isin, tv, held in stocks:
        day = portfolio._day(tv, "earnings_release_date") if tv else None
        if not isin or day is None or not as_of - timedelta(days=days) <= day <= as_of:
            continue
        a = known.get(isin)
        if a and a["date"] >= day.isoformat():
            continue  # an advice given since the results already holds them
        out.append({"date": day.isoformat(), "name": name, "isin": isin, "held": held,
                    "refresh": bool(a) and (as_of - date.fromisoformat(a["date"])).days <= stale})
    return sorted(out, key=lambda x: x["date"], reverse=True)
