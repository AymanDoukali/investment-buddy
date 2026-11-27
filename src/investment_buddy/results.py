"""The Results page (docs/decisions.md 2026-11-27): the advice updated after the results, one line per stock, and what still waits for an update.

Derived on read from the packs of the contract `after_earnings` (nothing stored, nothing fetched). A stock shows its latest update; the earlier ones are
listed under it. The advice of an update is the joint opinion when several models count, else the first valid answer (as the Track record does)."""

import re
import sqlite3
from datetime import date, datetime, timezone

from investment_buddy import after_earnings, portfolio, research, research_answer

THESIS = ("intact", "weakened", "broken")


def _entry(conn: sqlite3.Connection, p: sqlite3.Row) -> dict | None:
    """One update: its pack and the advice it gave next to the advice it replaced. None if no answer to it is valid."""
    v = research_answer.view(conn, p["pack_id"])
    if not any(a["valid"] for a in v["answers"]):
        return None
    first = next(a for a in reversed(v["answers"]) if a["valid"])  # answers come newest first
    c, joint = first["card"], (v["consensus"] if v["consensus"] and v["consensus"]["n"] else None)
    before = next((r[1] for r in research.pack_table(p["pack_text"], "Previous advice") if r[0] == "action"), None)
    name = re.search(r"^- instrument: (.*) \(", p["pack_text"], re.M)
    return {"pack_id": p["pack_id"], "isin": p["isin"], "ticker": p["ticker"], "name": name.group(1) if name else p["ticker"], "date": first["received_at_utc"][:10],
            "model": "+".join(x["model"] for x in joint["voters"]) if joint else first["model_label"], "before": before,
            "said": joint["action"] if joint else c["action"], "action": joint["python_action"] if joint else c["python_action"],
            "conviction": joint["conviction"] if joint else c["conviction"], "thesis": c["earnings"]["thesis_status"], "guidance": c["earnings"]["guidance"],
            "expected_return": joint["expected_return"]["median"] if joint else c["expected_return"],
            "p_beat": joint["p_beat"]["median"] if joint else c["p_beat"], "currency": c["currency"], "hit": c["earnings"]["kill_criteria_hit"], "answers": sum(a["valid"] for a in v["answers"])}


def due(conn: sqlite3.Connection, as_of: date | None = None) -> list[dict]:
    """The stocks that published results and wait for an update (the list of the briefing of the day)."""
    h = portfolio.holdings(conn)
    if h is None:
        return []
    held = {r["isin"] for r in h["rows"] if r["isin"]}
    followed = [dict(r) for r in conn.execute("SELECT isin, ticker, name FROM watchlist_item ORDER BY added_at_utc DESC, isin") if r["isin"] not in held]
    known = portfolio.analyses(conn, [*held, *(w["isin"] for w in followed)])
    return after_earnings.published(conn, h, followed, as_of or datetime.now(timezone.utc).date(), known)


def listing(conn: sqlite3.Connection) -> dict:
    """{due, rows, counts}: `rows` one per stock, the latest update first, each with `earlier` (the updates it replaced, newest first); `counts` the
    states of the thesis in the latest updates."""
    entries = [e for p in conn.execute("SELECT * FROM research_pack WHERE contract LIKE 'after_earnings/%' ORDER BY stored_at_utc DESC") if (e := _entry(conn, p))]
    by_stock: dict = {}
    for e in sorted(entries, key=lambda e: e["date"], reverse=True):
        by_stock.setdefault(e["isin"] or e["ticker"], []).append(e)
    rows = sorted(({**xs[0], "earlier": xs[1:]} for xs in by_stock.values()), key=lambda r: r["date"], reverse=True)
    return {"due": due(conn), "rows": rows, "counts": {t: sum(r["thesis"] == t for r in rows) for t in THESIS}}
