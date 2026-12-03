"""What each advice was worth since its date (phase 3, docs/decisions.md 2026-11-27): one line per deep dive (or update after the results), the stock against the world ETF.

The owner ticks the packs to evaluate (`evaluate`); the page first refreshes the IG prices of those stocks (`refresh_plan`, a short run per stock
that is not fresh), then reads what is stored. Nothing is stored by the evaluation itself. The price at the advice is the IG close written in the
pack, the price now is the latest IG daily bar of the stock, the world ETF is the first reference ETF of the config, from the same IG bars (all in
euros). The advice is the joint opinion if several models count, else the first valid answer. An advice to buy is right if
the stock beat the ETF since, an advice to sell or avoid is right if it lagged; HOLD and WATCH are not judged."""

import sqlite3
from datetime import date

from investment_buddy import benchmark, config, follow, research, research_answer

BUYING = ("BUY", "ADD")
SELLING = ("TRIM", "EXIT", "AVOID")


def _verdict(action: str, gap: float | None, days: int | None) -> str:
    if gap is None:
        return "no price"
    if action not in BUYING + SELLING:
        return "not judged"
    if days < config.get().track_record.min_days:
        return "too early"
    return "right" if (gap > 0) == (action in BUYING) else "wrong"


def _last_bar(conn: sqlite3.Connection, instrument_id: str) -> tuple[str, float] | None:
    r = conn.execute("SELECT bar_date, close FROM price_bar WHERE instrument_id = ? ORDER BY bar_date DESC LIMIT 1", (instrument_id,)).fetchone()
    return (r["bar_date"], float(r["close"])) if r else None


def packs(conn: sqlite3.Connection) -> list[dict]:
    """The deep dives with a valid answer, newest first, for the owner to tick: pack_id, ticker, date, answers, last_bar (the day of the latest
    IG bar of the stock, None if there is none). Light: no card is built."""
    out = []
    for p in research_answer.packs(conn, 10_000):
        if p["valid"] and p["contract"].startswith(("deep_dive/", "after_earnings/")):
            bar = conn.execute("SELECT MAX(b.bar_date) FROM price_bar b JOIN watchlist_item w ON w.ig_instrument_id = b.instrument_id "
                               "JOIN research_pack r ON r.isin = w.isin WHERE r.pack_id = ?", (p["pack_id"],)).fetchone()[0]
            out.append({"pack_id": p["pack_id"], "ticker": p["ticker"], "name": p["name"], "date": p["as_of_utc"][:10], "answers": p["valid"], "last_bar": bar})
    return out


def refresh_plan(conn: sqlite3.Connection, pack_id: str) -> dict | None:
    """What the short IG run of this stock needs (the shape of research.plan: instrument_id, row {isin, ticker}, name), None if IG's prices of today are stored already.
    Raises ValueError when the stock cannot be priced by IG (never searched there, not found)."""
    pack = research_answer.pack_row(conn, pack_id)
    item = conn.execute("SELECT * FROM watchlist_item WHERE isin = ?", (pack["isin"],)).fetchone() if pack and pack["isin"] else None
    if item is None or item["ig_status"] != "found" or not item["ig_instrument_id"]:
        raise ValueError(f"{pack['ticker'] if pack else pack_id}: IG has no price series for this stock (not in the watchlist, or not found on IG)")
    if benchmark.fetched_today(conn, item["ig_instrument_id"]):
        return None
    return {"instrument_id": item["ig_instrument_id"], "row": {"isin": pack["isin"], "ticker": pack["ticker"]}, "name": item["ig_name"] or pack["ticker"]}


def evaluate(conn: sqlite3.Connection, pack_id: str) -> dict | None:
    """One line: pack_id, ticker, date, action, conviction, done, then_day, then, now_day, now, stock, world (returns in %), gap (points), days,
    verdict. None if the pack has no valid answer."""
    v = research_answer.view(conn, pack_id)
    if v is None or not any(a["valid"] for a in v["answers"]):
        return None
    ids = config.get().benchmark.instrument_ids
    joint = v["consensus"] if v["consensus"] and v["consensus"]["n"] else None
    first = next(a for a in reversed(v["answers"]) if a["valid"])  # answers come newest first
    action, conviction = (joint["python_action"], joint["conviction"]) if joint else (first["card"]["python_action"], first["card"]["conviction"])
    done = any(d["choice"] == "done" for d in (joint["decisions"] if joint else []) + [d for a in v["answers"] if a["valid"] for d in a["decisions"]])
    row = {"pack_id": pack_id, "ticker": v["pack"]["ticker"], "name": v["name"], "date": v["pack"]["as_of_utc"][:10], "action": action, "conviction": conviction, "done": done,
           "then_day": None, "then": None, "now_day": None, "now": None, "stock": None, "world": None, "gap": None, "days": None}
    then = research.pack_price(v["pack"]["pack_text"])  # IG's close the advice was given at; the first prompt versions have none
    item = conn.execute("SELECT ig_instrument_id FROM watchlist_item WHERE isin = ?", (v["pack"]["isin"],)).fetchone() if v["pack"]["isin"] else None
    now = _last_bar(conn, item["ig_instrument_id"]) if item and item["ig_instrument_id"] else None
    if then and now and now[0] > then[2]:
        w_then, w_now = follow._bar_close(conn, ids[0], then[2]), follow._bar_close(conn, ids[0], now[0])
        if w_then and w_now:
            row.update(then_day=then[2], then=then[0], now_day=now[0], now=now[1], stock=(now[1] / then[0] - 1) * 100, world=(w_now[1] / w_then[1] - 1) * 100)
            row["gap"] = row["stock"] - row["world"]
            row["days"] = (date.fromisoformat(now[0]) - date.fromisoformat(then[2])).days
    row["verdict"] = _verdict(action, row["gap"], row["days"])
    return row


def summary(rows: list[dict]) -> dict:
    """{judged, right, enough} over evaluated lines."""
    judged = [r for r in rows if r["verdict"] in ("right", "wrong")]
    return {"judged": len(judged), "right": sum(r["verdict"] == "right" for r in judged), "enough": len(judged) >= config.get().track_record.min_judged}
