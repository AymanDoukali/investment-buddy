"""The world briefing (docs/decisions.md, 2026-11-27): the political and economic news that can move the lines of the account, in a few lines, with the
lines it concerns and the direction of the effect. A model with the web writes it; Python only prepares the pack (what the account holds and where
it is exposed) and checks the answer. Daily or weekly: one contract, the window of the news differs, and the weekly one also lists what is due in the
next `calendar_days` days. The pack is built from the captures already in the database (no contact with anyone); it is stored in `research_pack`
with the ticker `BRIEF` and its window ("daily" or "weekly") as its profile. The refs of the table "Lines" are ISINs (the ticker code when IG gave none)."""

import hashlib
import json
import sqlite3
from datetime import datetime, timedelta, timezone

from investment_buddy import config, portfolio, research, screener, watchlist

TICKER = "BRIEF"
WINDOWS = ("daily", "weekly")


def _known_results(h: dict, followed: list[dict], capture, today, last) -> list[tuple]:
    """(ref, name, date) of the results due from today to `last`, of the lines whose date the TradingView capture knows."""
    out = []
    for r in h["rows"]:
        d = portfolio._day(r["tv"], "earnings_release_next_date")
        if d and today <= d <= last:
            out.append((r["ref"], r["name"], d))
    for w in followed:
        row = watchlist._tv_row(capture, w["isin"], w["ticker"])
        d = portfolio._day(row, "earnings_release_next_date") if row else None
        if d and today <= d <= last:
            out.append((w["isin"], w["name"] or w["ticker"] or w["isin"], d))
    return sorted(out, key=lambda x: x[2])


def build_brief_pack(conn: sqlite3.Connection, window: str) -> dict:
    """The pack and the prompt of a daily or weekly briefing. ValueError without a snapshot or a stock capture, or for an unknown window."""
    if window not in WINDOWS:
        raise ValueError(f"the window of a briefing is one of: {', '.join(WINDOWS)}")
    mc, cur = config.get().research.market_brief, config.get().general.currency
    h = portfolio.holdings(conn)
    if h is None:
        raise ValueError("no snapshot of the account yet: run a Sync")
    latest = screener.latest_run(conn)
    if latest is None:
        raise ValueError("no stock capture yet: capture one on the Screening page")
    now = datetime.now(timezone.utc)
    today = now.date()
    start = today - timedelta(days=mc.window_days[window])
    end = today + timedelta(days=mc.calendar_days)
    held = {r["isin"] for r in h["rows"] if r["isin"]}
    followed = [dict(w) for w in conn.execute("SELECT isin, ticker, name FROM watchlist_item ORDER BY added_at_utc, isin") if w["isin"] not in held]
    cell = portfolio._cell
    lines = [(r["ref"], r["name"], r["kind"], f"{r['weight']:.1f}", cell(r["sector"]), cell(r["country"])) for r in sorted(h["rows"], key=lambda r: -r["weight"])]
    for w in followed:
        row = watchlist._tv_row(latest[1], w["isin"], w["ticker"]) or {}
        lines.append((w["isin"], w["name"] or w["ticker"] or w["isin"], "watchlist", "0", cell(row.get("sector")), cell(row.get("country"))))
    radio, ex = portfolio.radiography(h), research._table
    cash = "n/a" if radio["cash_pct"] is None else f"{radio['cash_pct']:.1f} % of the account"
    groups = ex(("group", "weight %"), [(g, f"{w:.1f}") for g, w in radio["groups"]])
    countries = ex(("country", "weight % of the account"), [(c, f"{w:.1f}") for c, w in radio["countries"]]) if radio["countries"] else "none known"
    if window == "weekly":
        known = _known_results(h, followed, latest[1], today, end)
        results = ex(("ref", "name", "date"), [(r, n, d.isoformat()) for r, n, d in known]) if known else "none"
        results_block = f"## Results already known (TradingView capture of {latest[0]['captured_at_utc'][:10]}, not repeated in the calendar)\n{results}\n\n"
        window_text = f"the news of the last {mc.window_days[window]} days ({start} to {today}), and the calendar of the next {mc.calendar_days} days ({today} to {end})."
        calendar_rule = (f"what is due from {today} to {end} that can move the lines: central bank meetings, inflation, employment and growth releases of the "
                         f"regions that matter to them, the results and dividends of the lines that the table \"Results already known\" does not give. "
                         f"Give a date only when it is announced: leave out what you cannot date.")
    else:
        results_block = ""
        window_text = f"the news of the last {mc.window_days[window]} days ({start} to {today})."
        calendar_rule = "leave it empty: a daily briefing has no calendar."
    body = (f"## Window\n{window} briefing: {window_text}\n\n"
            f"## Account\nIG snapshot of {h['snapshot']['captured_at_utc'][:16].replace('T', ' ')} UTC, total {h['total']:.2f} {cur}, cash {cash}, {len(h['rows'])} positions. "
            f"The cost basis and the gains are left out on purpose.\nBy sector (ETFs are not looked through):\n{groups}\n\nBy country (stocks only):\n{countries}\n\n"
            f"## Lines (the positions and the watchlist: the only refs you may name)\n{ex(('ref', 'name', 'kind', 'weight %', 'sector', 'country'), lines)}\n\n"
            f"{results_block}## Benchmark\n{research._benchmark(conn)}")
    contract = mc.contract
    pack_id = hashlib.sha256(f"{contract}\n{body}".encode()).hexdigest()[:16]
    text = (f"# Research pack\n- pack_id: {pack_id}\n- contract: {contract}\n- as_of: {today} (the day of the briefing)\n- instrument: the investor's account\n"
            f"- sources: positions, weights and cash are IG's snapshot; the sectors and countries are TradingView's capture\n\n{body}")
    name = f"the {window} briefing of the investor's account"
    pack = {"pack_id": pack_id, "contract": contract, "run_id": latest[0]["run_id"], "ticker": TICKER, "isin": None, "name": name, "as_of": now.isoformat(timespec="seconds"),
            "held": True, "profile": window, "missing": [], "text": text, "model_hint": mc.model_hint, "lines": len(lines),
            "values": {"WINDOW": window, "WINDOW_TEXT": window_text, "MAX_EVENTS": str(mc.max_events[window]), "CALENDAR_RULE": calendar_rule}}
    pack["prompt"] = research.build_prompt(pack, cur, research._benchmark(conn))
    pack["tokens"] = len(pack["prompt"]) // 4
    return pack


def listing(conn: sqlite3.Connection) -> list[dict]:
    """Every briefing stored, newest first: pack_id, date, window, the number of answers and of valid ones, and what the first valid answer says
    (one_line, events). The first valid answer is the one shown by default."""
    out = []
    for p in conn.execute("SELECT pack_id, as_of_utc, profile FROM research_pack WHERE ticker = ? ORDER BY as_of_utc DESC, stored_at_utc DESC", (TICKER,)).fetchall():
        answers = conn.execute("SELECT valid, parsed_json FROM research_response WHERE pack_id = ? ORDER BY answer_id", (p["pack_id"],)).fetchall()
        first = next((json.loads(a["parsed_json"])["result"] for a in answers if a["valid"]), None)
        out.append({"pack_id": p["pack_id"], "date": p["as_of_utc"][:10], "window": p["profile"], "answers": len(answers), "valid": sum(a["valid"] for a in answers),
                    "one_line": first["one_line"] if first else None, "events": len(first["events"]) if first else None})
    return out
