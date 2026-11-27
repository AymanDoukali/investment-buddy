"""What each advice was worth since its date (phase 3, docs/decisions.md 2026-11-27): one line per deep dive, the stock against the world ETF.

Everything is read from what is stored, nothing is fetched and nothing is stored: the price at the advice is the IG close written in the pack,
the price now is the latest IG daily bar of the stock (the Sync refreshes it), the world ETF is the first reference ETF of the config, from the
same IG bars (all in euros). The advice is the joint opinion if several models count, else the first valid answer. An advice to buy is right if
the stock beat the ETF since, an advice to sell or avoid is right if it lagged; HOLD and WATCH are not judged."""

import sqlite3
from datetime import date

from investment_buddy import config, follow, research, research_answer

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


def view(conn: sqlite3.Connection) -> dict:
    """{rows (newest first), judged, right, enough, bench_day}. A row: pack_id, ticker, date, action, conviction, done, then_day, then, now_day, now,
    stock, world (returns in %), gap (points), days, verdict."""
    cfg = config.get().track_record
    ids = config.get().benchmark.instrument_ids
    rows = []
    for p in research_answer.packs(conn, 10_000):
        v = research_answer.view(conn, p["pack_id"]) if p["valid"] and p["contract"].startswith("deep_dive/") else None
        if v is None:
            continue
        joint = v["consensus"] if v["consensus"] and v["consensus"]["n"] else None
        first = next(a for a in reversed(v["answers"]) if a["valid"])  # answers come newest first
        action, conviction = (joint["python_action"], joint["conviction"]) if joint else (first["card"]["python_action"], first["card"]["conviction"])
        done = any(d["choice"] == "done" for d in (joint["decisions"] if joint else []) + [d for a in v["answers"] if a["valid"] for d in a["decisions"]])
        row = {"pack_id": p["pack_id"], "ticker": p["ticker"], "date": p["as_of_utc"][:10], "action": action, "conviction": conviction, "done": done,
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
        rows.append(row)
    judged = [r for r in rows if r["verdict"] in ("right", "wrong")]
    return {"rows": rows, "judged": len(judged), "right": sum(r["verdict"] == "right" for r in judged), "enough": len(judged) >= cfg.min_judged}
