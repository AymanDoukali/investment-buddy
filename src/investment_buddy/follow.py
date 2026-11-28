"""Follow-up of the followed screens: what entered and left them at each capture, and how the best stocks of each
capture did afterwards. Everything is derived on read from the stored evaluations and captures.

Prices are TradingView's `close` of each capture, in the listing's unit: the effect of the exchange rate is ignored on
purpose (owner's decision, 2026-11-25). The reference ETFs are IG's closes of the last closed day on or before each date."""

import json
import sqlite3
from datetime import datetime
from statistics import mean

from investment_buddy import config, screener


def top_n() -> int:
    return config.get().screening.follow.top_n


def _evals(conn: sqlite3.Connection, name: str) -> list[sqlite3.Row]:
    """The evaluations of a screen, newest capture first."""
    return conn.execute(
        "SELECT e.eval_id, e.run_id, e.config_json, r.captured_at_utc FROM screen_evaluation e JOIN screener_run r USING (run_id) "
        "WHERE e.name = ? ORDER BY r.captured_at_utc DESC, e.eval_id DESC", (name,)).fetchall()


def latest_eval(conn: sqlite3.Connection, name: str) -> sqlite3.Row | None:
    evals = _evals(conn, name)
    return evals[0] if evals else None


def _members(conn: sqlite3.Connection, eval_id: int) -> dict[str, tuple[int, float]]:
    return {r["ticker"]: (r["rank"], r["score"])
            for r in conn.execute("SELECT ticker, rank, score FROM screen_member WHERE eval_id = ?", (eval_id,))}


def _fields(conn: sqlite3.Connection, run_id: int, tickers) -> dict[str, dict]:
    """The stored fields of some tickers in one capture (a ticker absent from it is absent from the answer)."""
    tickers = list(tickers)
    marks = ",".join("?" * len(tickers))
    return {r["ticker"]: json.loads(r["fields_json"]) for r in conn.execute(
        f"SELECT ticker, fields_json FROM screener_row WHERE run_id = ? AND ticker IN ({marks})", (run_id, *tickers))}


def changes(conn: sqlite3.Connection, name: str, n: int | None = None) -> dict | None:
    """Entries and exits of the screen between its last two evaluations: for the top N, and for the whole ranked set.
    A left stock comes with why: still ranked but lower, rejected (with the reasons), or missing from the capture.
    None if the screen was evaluated fewer than twice."""
    n = n or top_n()
    evals = _evals(conn, name)[:2]
    if len(evals) < 2:
        return None
    new, old = evals
    cur, prev = _members(conn, new["eval_id"]), _members(conn, old["eval_id"])
    top = lambda m: {t for t, (rank, _) in m.items() if rank <= n}  # noqa: E731
    entered_top, left_top = top(cur) - top(prev), top(prev) - top(cur)
    entered_set, left_set = set(cur) - set(prev), set(prev) - set(cur)

    # why a stock left: the newest capture evaluated again with the settings stored for it (deterministic)
    res = screener.evaluated(conn, new["run_id"], config.Profile.model_validate_json(new["config_json"]),
                             datetime.fromisoformat(new["captured_at_utc"])).set_index("ticker")

    def why(t: str) -> str:
        if t not in res.index:
            return "not in the latest capture"
        r = res.loc[t]
        return f"still ranked, rank {int(r['rank'])}" if r["status"] == "ranked" else r["reasons"]

    info = _fields(conn, new["run_id"], entered_top | entered_set | left_top | left_set)
    info |= {t: v for t, v in _fields(conn, old["run_id"], [t for t in left_top | left_set if t not in info]).items()}
    row = lambda t, rank, extra=None: {"ticker": t, "name": info.get(t, {}).get("description") or info.get(t, {}).get("name"), "sector": info.get(t, {}).get("sector"),  # noqa: E731
                                       "rank": rank, **(extra or {})}
    by_rank = lambda m, ts: sorted(ts, key=lambda t: m[t][0])  # noqa: E731
    return {
        "name": name, "n": n, "new_at": new["captured_at_utc"], "old_at": old["captured_at_utc"],
        "config_changed": new["config_json"] != old["config_json"],  # a new version of the screen: moves are not all market rotation
        "entered_top": [row(t, cur[t][0], {"was": prev.get(t, (None,))[0]}) for t in by_rank(cur, entered_top)],
        "left_top": [row(t, prev[t][0], {"why": why(t)}) for t in by_rank(prev, left_top)],
        "entered_set": [row(t, cur[t][0]) for t in by_rank(cur, entered_set)],
        "left_set": [row(t, prev[t][0], {"why": why(t)}) for t in by_rank(prev, left_set)],
        "size_new": len(cur), "size_old": len(prev),
    }


def _num(x) -> float | None:
    return float(x) if isinstance(x, (int, float)) and x > 0 else None


def _bar_close(conn: sqlite3.Connection, instrument_id: str, day: str) -> tuple[str, float] | None:
    """Close of the last stored bar on or before a date (UTC, ISO text): nothing is interpolated."""
    r = conn.execute("SELECT bar_date, close FROM price_bar WHERE instrument_id = ? AND bar_date <= ? "
                     "ORDER BY bar_date DESC LIMIT 1", (instrument_id, day)).fetchone()
    return (r["bar_date"], float(r["close"])) if r else None


def follow_view(conn: sqlite3.Connection, n: int | None = None) -> dict:
    """For each followed screen and each of its captures: the average change of its top N since then (equal weights, the
    stocks priced in both captures), next to the reference ETFs over the same dates."""
    n = n or top_n()
    latest = conn.execute("SELECT run_id, captured_at_utc FROM screener_run WHERE universe = 'stock' ORDER BY captured_at_utc DESC LIMIT 1").fetchone()
    names = [r[0] for r in conn.execute("SELECT DISTINCT name FROM screen_evaluation ORDER BY name")]
    refs = []
    for i in config.get().benchmark.instrument_ids:
        sym = conn.execute("SELECT symbol FROM price_fetch WHERE instrument_id = ? ORDER BY captured_at_utc DESC LIMIT 1", (i,)).fetchone()
        refs.append({"id": i, "symbol": sym["symbol"].split(":")[-1] if sym else i[:8]})
    screens = []
    for name in names if latest else []:
        rows = []
        for ev in reversed(_evals(conn, name)):  # oldest first
            members = _members(conn, ev["eval_id"])
            top = sorted((t for t, (rank, _) in members.items() if rank <= n), key=lambda t: members[t][0])
            earlier = ev["run_id"] != latest["run_id"]
            entry, now = _fields(conn, ev["run_id"], top), (_fields(conn, latest["run_id"], top) if earlier else {})
            items = []
            for t in top:
                p0, p1 = _num(entry.get(t, {}).get("close")), _num(now.get(t, {}).get("close"))
                items.append({"ticker": t, "name": entry.get(t, {}).get("name"), "rank": members[t][0], "entry": p0, "now": p1,
                              "change": p1 / p0 - 1 if p0 and p1 else None})
            priced = [i["change"] for i in items if i["change"] is not None]
            bench = []
            for r in refs:
                a, b = _bar_close(conn, r["id"], ev["captured_at_utc"][:10]), _bar_close(conn, r["id"], latest["captured_at_utc"][:10])
                bench.append(b[1] / a[1] - 1 if earlier and a and b and a[0] != b[0] else None)
            rows.append({"at": ev["captured_at_utc"], "days": (datetime.fromisoformat(latest["captured_at_utc"]) - datetime.fromisoformat(ev["captured_at_utc"])).total_seconds() / 86400,
                         "size": len(top), "priced": len(priced), "mean": mean(priced) if priced else None, "stocks": items, "bench": bench})
        screens.append({"name": name, "rows": rows})
    return {"n": n, "refs": refs, "screens": screens, "latest_at": latest["captured_at_utc"] if latest else None}
