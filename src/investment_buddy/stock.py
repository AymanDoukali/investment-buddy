"""One stock on one page: what the account holds, the latest advice, the chart and whether it is followed.

Display only: every figure comes from a function another page already uses (holdings, the latest advice, the price series of
History, the watchlist), nothing is computed twice. A stock is known when the account holds or held it, when it was analysed or
when it is in the watchlist; any other ISIN gives None."""

import sqlite3
from datetime import date

from investment_buddy import db, history, portfolio, watchlist


def view(conn: sqlite3.Connection, isin: str) -> dict | None:
    item = watchlist.detail(conn, isin)  # None when the stock is not followed
    inst = conn.execute("SELECT * FROM instrument WHERE isin = ?", (isin,)).fetchone()
    answer = portfolio.latest_answer(conn, isin)
    pack = conn.execute("SELECT ticker FROM research_pack WHERE isin = ? ORDER BY stored_at_utc DESC LIMIT 1", (isin,)).fetchone()
    if not (item or inst or answer or pack):
        return None
    held = None
    holdings = portfolio.holdings(conn)
    row = next((r for r in holdings["rows"] if r["isin"] == isin), None) if holdings else None
    if row:
        snap = db.latest_snapshot(conn)
        p = next(p for p in snap["positions"] if p["isin"] == isin)
        held = {**row, "quantity": p["quantity"], "last_price": p["last_price"], "average_price": p["average_price"], "book_cost": p["book_cost"],
                "at": snap["snapshot"]["captured_at_utc"]}
    series = next((i for i in history.price_series(conn)["instruments"] if inst and i["id"] == inst["instrument_id"]), None)
    name = (item and (item["ig_name"] or item["name"] or item["tv"]["name"])) or (inst and inst["name"]) or (pack and pack["ticker"]) or isin
    advice = portfolio.analyses(conn, [isin]).get(isin)
    if advice:
        advice["pack_id"], advice["answer_id"] = answer["pack_id"], answer["answer_id"]
        advice["age_days"] = (date.today() - date.fromisoformat(advice["date"])).days
    return {"isin": isin, "name": name, "ticker": (inst and inst["ticker_code"]) or (item and item["ticker"]) or (pack and pack["ticker"]) or "",
            "held": held, "followed": item, "advice": advice, "series": series}
