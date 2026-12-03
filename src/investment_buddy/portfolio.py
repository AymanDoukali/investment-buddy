"""The pack of the portfolio review (phase 3, docs/decisions.md 2026-11-26): the whole account in one pack, built from the captures
already in the database (no contact with anyone).

Python goes first. It computes the radiography of the account (weights, caps, sectors, countries), flags the positions that deserve
a look (over a cap, a kill criterion met, results due, an old or missing analysis) and picks the few the model must judge in full;
the others get a glance (ok or look). The cost basis and the gains are left out on purpose: the model judges each position at today's
price, as in a deep dive. The refs of the tables are ISINs (the ticker code when IG gave none)."""

import hashlib
import json
import sqlite3
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pandas as pd

from investment_buddy import config, db, research, screener, screening

FLAGS = {"over_stock_cap": "over the cap of a stock", "over_sector_cap": "sector over its cap", "kill_met": "a kill criterion is met",
         "review_overdue": "review date passed", "earnings_soon": "results due soon", "stale_analysis": "analysis is old", "never_analysed": "never analysed"}
UNCLASSIFIED = "no sector known"


def _index(conn: sqlite3.Connection, universe: str, isins: set[str]) -> dict[str, dict]:
    """The rows of a TradingView capture for these ISINs (one listing each, the first)."""
    latest = screener.latest_run(conn, universe)
    if latest is None or "isin" not in latest[1]:
        return {}
    df = latest[1]
    return {r["isin"]: r for r in df[df["isin"].isin(isins)].drop_duplicates("isin").to_dict("records")}


def holdings(conn: sqlite3.Connection) -> dict | None:
    """The latest snapshot as the review sees it: {snapshot, total, cash, rows, sectors}. A row: ref, isin, name, kind, value, weight (% of
    the account), sector and country (TradingView's, by ISIN), pnl_amount and pnl_ratio (IG's, for the owner only), tv (the capture row).
    `sectors` is the weight of each known sector. None without a snapshot."""
    snap = db.latest_snapshot(conn)
    if snap is None:
        return None
    s = snap["snapshot"]
    total = Decimal(s["total_value"] or s["positions_value"])
    isins = {p["isin"] for p in snap["positions"] if p["isin"]}
    stocks, etfs = _index(conn, "stock", isins), _index(conn, "etf", isins)
    types = {r["instrument_id"]: r["instrument_type"] for r in conn.execute("SELECT instrument_id, instrument_type FROM instrument")}  # IG's own label, more complete than the captures
    rows = []
    for p in snap["positions"]:
        isin = p["isin"]
        tv = stocks.get(isin) or etfs.get(isin) or {}
        value = Decimal(p["current_value"])
        kind = {"ETF": "ETF", "STOCK": "stock"}.get(types.get(p["instrument_id"])) or ("stock" if isin in stocks else "ETF" if isin in etfs else "n/a")
        rows.append({"ref": isin or p["ticker_code"], "isin": isin, "name": p["name"], "kind": kind,
                     "value": value, "weight": float(value / total * 100), "sector": stocks[isin].get("sector") if isin in stocks else None,
                     "country": stocks[isin].get("country") if isin in stocks else None, "pnl_amount": p["pnl_amount"], "pnl_ratio": p["pnl_ratio"], "tv": tv})
    sectors: dict[str, float] = {}
    for r in rows:
        if isinstance(r["sector"], str) and r["sector"]:
            sectors[r["sector"]] = sectors.get(r["sector"], 0) + r["weight"]
        else:
            r["sector"] = None
    return {"snapshot": s, "total": total, "cash": db.cash(s), "rows": rows, "sectors": sectors}


def stock_cap(rows: list[dict], row: dict) -> float | None:
    """The cap of a position, in % of the account (owner's rules, 2026-11-26). An ETF has none (for now). A stock has the usual cap, except that
    one stock at a time may go up to the top cap: the stock that is not the only one above the usual cap has the usual one. Which stock
    that is is never decided: it is whichever is alone above the usual cap, so it can change from one day to the next."""
    sz = config.get().research.sizing
    if row["kind"] == "ETF":
        return None
    usual = float(sz.max_stock_weight_pct)
    others_above = any(r is not row and r["kind"] != "ETF" and r["weight"] > usual for r in rows)
    return usual if others_above else float(sz.top_stock_weight_pct)


def latest_answer(conn: sqlite3.Connection, isin: str) -> sqlite3.Row | None:
    """The latest valid answer of a stock that holds an advice: a deep dive, or its update after the results."""
    return conn.execute("SELECT r.answer_id, r.received_at_utc, r.model_label, r.parsed_json, r.pack_id FROM research_response r JOIN research_pack p USING (pack_id) "
                        "WHERE r.valid = 1 AND p.isin = ? AND (p.contract LIKE 'deep_dive/%' OR p.contract LIKE 'after_earnings/%') "
                        "ORDER BY r.answer_id DESC LIMIT 1", (isin,)).fetchone()


def analyses(conn: sqlite3.Connection, isins: list[str]) -> dict[str, dict]:
    """The latest advice of each ISIN (a deep dive, or its update after the results): date, model, action after Python's rules, conviction, thesis,
    whether a kill criterion is met in the latest data, review date. Positions never analysed are absent."""
    from investment_buddy import research_answer  # here: research_answer imports this module
    out = {}
    for isin in isins:
        r = latest_answer(conn, isin)
        if r is None:
            continue
        data = json.loads(r["parsed_json"])
        c = research_answer.card(conn, research_answer.pack_row(conn, r["pack_id"]), data)
        out[isin] = {"date": r["received_at_utc"][:10], "model": r["model_label"], "action": c["python_action"], "conviction": c["conviction"],
                     "thesis": data["result"].get("thesis", {}).get("variant_view") or data["result"]["decision"]["why"], "kill_met": any(t["met"] for t in c["kill"]),
                     "review_by": data["result"]["decision"]["review_by"],
                     # what the briefing needs to tell that a stock came back under the price the analysis was willing to pay
                     "said": c["action"], "max_buy_price": c["max_buy_price"], "close": c["close"], "currency": c["currency"], "expected_return": c["expected_return"],
                     # the conditions of the answer that the latest data meets, in words (a manual one is never met)
                     "met": {k: [f"{t['field']} {t['op']} {t['value']:g}" for t in c[k if k == "entry" else "kill"] if t["met"]] for k in ("entry", "kill")}}
    return out


def _day(tv: dict, field: str) -> date | None:
    v = tv.get(field)
    return None if v is None or pd.isna(v) else datetime.fromtimestamp(float(v), timezone.utc).date()


def attention(h: dict, known: dict[str, dict], as_of: date) -> list[dict]:
    """Every row of `h` with its flags and score, the first `max_reviewed` (most flagged, then heaviest) marked `reviewed`. Sorted so."""
    cfg = config.get().research
    rc, sz = cfg.portfolio_review, cfg.sizing
    heaviest = {s: {id(r) for r in sorted((r for r in h["rows"] if r["sector"] == s), key=lambda r: -r["weight"])[:rc.sector_flag_positions]}
                for s, w in h["sectors"].items() if w > float(sz.max_sector_weight_pct)}  # the sector flag would else fill the whole review
    for r in h["rows"]:
        f, a = [], known.get(r["isin"])
        cap = stock_cap(h["rows"], r)
        if cap is not None and r["weight"] > cap:
            f.append("over_stock_cap")
        if r["sector"] and id(r) in heaviest.get(r["sector"], ()):
            f.append("over_sector_cap")
        if a is None:
            f.append("never_analysed")
        else:
            if a["kill_met"]:
                f.append("kill_met")
            if date.fromisoformat(a["review_by"]) < as_of:
                f.append("review_overdue")
            if (as_of - date.fromisoformat(a["date"])).days > rc.stale_analysis_days:
                f.append("stale_analysis")
        due = _day(r["tv"], "earnings_release_next_date")
        if due and as_of <= due <= as_of + timedelta(days=rc.earnings_within_days):
            f.append("earnings_soon")
        r["flags"], r["score"] = f, sum(rc.flag_weights.get(k, 0) for k in f)
    ordered = sorted(h["rows"], key=lambda r: (-r["score"], -r["weight"]))
    for i, r in enumerate(ordered):
        r["reviewed"] = i < rc.max_reviewed
    return ordered


def radiography(h: dict) -> dict:
    """What Python knows of the account by itself: cash, the heaviest positions, the stocks over their cap, the weight by sector and by country."""
    sz = config.get().research.sizing
    top = sorted(h["rows"], key=lambda r: -r["weight"])
    groups: dict[str, float] = {}
    for r in h["rows"]:
        key = r["sector"] or ("ETFs (not looked through)" if r["kind"] == "ETF" else UNCLASSIFIED)
        groups[key] = groups.get(key, 0) + r["weight"]
    countries: dict[str, float] = {}
    for r in h["rows"]:
        if r["kind"] == "stock":
            key = r["country"] if isinstance(r["country"], str) and r["country"] else "n/a"
            countries[key] = countries.get(key, 0) + r["weight"]
    total = float(h["total"])
    return {"cash": None if h["cash"] is None else float(h["cash"]), "cash_pct": None if h["cash"] is None else float(h["cash"]) / total * 100,
            "top": top[:5], "over_stock": [{**r, "cap": c} for r in top if (c := stock_cap(h["rows"], r)) is not None and r["weight"] > c],
            "groups": sorted(groups.items(), key=lambda kv: -kv[1]), "sector_names": sorted(h["sectors"]), "sector_max": float(sz.max_sector_weight_pct),
            "stock_cap": float(sz.max_stock_weight_pct), "top_cap": float(sz.top_stock_weight_pct),
            "countries": sorted(countries.items(), key=lambda kv: -kv[1]), "known_sector_pct": sum(r["weight"] for r in h["rows"] if r["sector"]),
            "etf_pct": sum(r["weight"] for r in h["rows"] if r["kind"] == "ETF")}


def breakdown(h: dict) -> dict:
    """The weight of the account by group as bars for the Portfolio page: {bars: [{label, weight, kind, over}], cap, known_pct, etf_pct}. A group is a sector,
    the ETFs (not looked through), the stocks with no sector known, or the cash; only a sector has a cap, and `over` marks one above it."""
    r = radiography(h)
    names = set(r["sector_names"])
    bars = [{"label": g, "weight": w, "kind": "sector" if g in names else "etf" if g.startswith("ETFs") else "unknown", "over": g in names and w > r["sector_max"]}
            for g, w in r["groups"]]
    if r["cash_pct"] is not None:
        bars.append({"label": "Cash", "weight": r["cash_pct"], "kind": "cash", "over": False})
    return {"bars": sorted(bars, key=lambda b: -b["weight"]), "cap": r["sector_max"], "known_pct": r["known_sector_pct"], "etf_pct": r["etf_pct"]}


def candidates(conn: sqlite3.Connection, h: dict) -> list[dict]:
    """Where the cash could go: the watchlist and the best stocks of the latest screen (default profile), without what is held, what IG does
    not list, and what sits in a sector already at its cap. {ref (ISIN), name, ticker, sector, origin}."""
    cfg, held = config.get().research, {r["isin"] for r in h["rows"]}
    cap = float(cfg.sizing.max_sector_weight_pct)
    latest = screener.latest_run(conn)
    by_isin = {} if latest is None or "isin" not in latest[1] else {r["isin"]: r for r in latest[1].dropna(subset=["isin"]).drop_duplicates("isin").to_dict("records")}
    out, seen = [], set(held)

    def add(isin, name, ticker, origin):
        sector = (by_isin.get(isin) or {}).get("sector")
        sector = sector if isinstance(sector, str) and sector else None
        if isin and isin not in seen and not (sector and h["sectors"].get(sector, 0) >= cap):
            seen.add(isin)
            out.append({"ref": isin, "name": name or ticker or isin, "ticker": ticker or "n/a", "sector": sector, "origin": origin})
    for w in conn.execute("SELECT isin, ticker, name FROM watchlist_item ORDER BY added_at_utc"):
        add(w["isin"], w["name"], w["ticker"], "watchlist")
    if latest is not None and cfg.portfolio_review.screen_candidates:
        res = screener.evaluated(conn, latest[0]["run_id"], screening.default_profile())
        ranked = res[res["status"] == "ranked"].sort_values("rank")
        rows = latest[1].set_index("ticker")
        taken = 0
        for t, rank in zip(ranked["ticker"], ranked["rank"]):
            if taken >= cfg.portfolio_review.screen_candidates or t not in rows.index:
                continue
            r = rows.loc[t]
            before = len(out)
            if r.get("in_ig") is not False:
                add(r.get("isin"), r.get("description") if isinstance(r.get("description"), str) else None, t, f"screen rank {int(rank)}")
            taken += len(out) - before
    return out


def _cell(v) -> str:
    return "n/a" if v is None or (not isinstance(v, str) and pd.isna(v)) else str(v)


def _analysis_text(a: dict | None) -> str:
    if a is None:
        return "never analysed"
    return (f"{a['date']} {a['action']} ({a['conviction']}) by {a['model']}; thesis: {a['thesis'][:120]}; "
            f"{'a kill criterion is met; ' if a['kill_met'] else ''}review by {a['review_by']}")


def build_review_pack(conn: sqlite3.Connection) -> dict:
    """The pack and the prompt of the whole account. ValueError if there is no snapshot or no stock capture."""
    cfg = config.get().research
    rc = cfg.portfolio_review
    h = holdings(conn)
    if h is None:
        raise ValueError("no snapshot of the account yet: run a Sync")
    latest = screener.latest_run(conn)
    if latest is None:
        raise ValueError("no stock capture yet: capture one on the Screening page")
    s = h["snapshot"]
    as_of = s["captured_at_utc"]
    today = date.fromisoformat(as_of[:10])
    known = analyses(conn, [r["isin"] for r in h["rows"] if r["isin"]])
    rows = attention(h, known, today)
    radio = radiography(h)
    cur = s["currency"]
    cash = "n/a" if radio["cash"] is None else f"{radio['cash']:.2f} {cur} ({radio['cash_pct']:.1f} % of the account)"
    ex = research._table
    groups = ex(("group", "weight %", "note"), [(g, f"{w:.1f}", f"over the cap of {radio['sector_max']:g} %" if g in h["sectors"] and w > radio["sector_max"] else "")
                                                for g, w in radio["groups"]])
    countries = ex(("country", "weight % of the account"), [(c, f"{w:.1f}") for c, w in radio["countries"]]) if radio["countries"] else "none known"
    fields, etf_fields = rc.fields, rc.etf_fields
    judged = [r for r in rows if r["reviewed"]]
    flags = lambda r: ", ".join(FLAGS[k] for k in r["flags"]) or "none"  # noqa: E731
    judged_table = ex(("ref", "name", "kind", "weight %", "value " + cur, "sector", "country", "why it is here", "last analysis", *fields, *etf_fields),
                      [(r["ref"], r["name"], r["kind"], f"{r['weight']:.1f}", f"{r['value']:.2f}", _cell(r["sector"]), _cell(r["country"]), flags(r),
                        _analysis_text(known.get(r["isin"])), *(research._fmt(f, r["tv"].get(f)) or "n/a" for f in (*fields, *etf_fields))) for r in judged])
    other_table = ex(("ref", "name", "kind", "weight %", "sector", "why it is listed"),
                     [(r["ref"], r["name"], r["kind"], f"{r['weight']:.1f}", _cell(r["sector"]), flags(r)) for r in rows if not r["reviewed"]]) if len(judged) < len(rows) else "none"
    cands = candidates(conn, h)
    cand_table = ex(("ref", "name", "ticker", "sector", "origin"), [(c["ref"], c["name"], c["ticker"], _cell(c["sector"]), c["origin"]) for c in cands]) if cands else "none"
    age = (datetime.now(timezone.utc).date() - today).days
    missing = [f"{r['name']}: no TradingView data" for r in rows if not r["tv"]]
    bench = research._benchmark(conn)
    body = "\n\n".join([
        f"## Account\nIG snapshot of {as_of[:16].replace('T', ' ')} UTC: total {h['total']:.2f} {cur}, cash {cash}, {len(rows)} positions.\n"
        f"The cost basis and the gains are left out on purpose: judge each position at today's price. Values are in {cur}.",
        f"## Radiography (computed by the investor's software)\nThe cap of a stock is {radio['stock_cap']:g} % of the account, except that one stock at a time (never named: it may change) can go up to {radio['top_cap']:g} %; "
        f"an ETF has no cap. The cap of a sector is {radio['sector_max']:g} %. A cap only stops new buying, nothing is sold for it. Sectors are TradingView's, known for {radio['known_sector_pct']:.0f} % of the account; ETFs ({radio['etf_pct']:.0f} %) "
        f"are not looked through: their holdings are in none of these weights.\n{groups}\n\nBy country (stocks only):\n{countries}",
        f"## Positions to judge (picked by the investor's software: \"why it is here\" lists the flags)\n{judged_table}",
        f"## Other positions\n{other_table}",
        f"## Candidates for the cash (the watchlist and the best of the latest screen, minus what is held or in a sector at its cap)\n{cand_table}",
        f"## Benchmark\n{bench}",
        f"## Missing values\n{'; '.join(missing) if missing else 'none'}"])
    contract = rc.contract
    pack_id = hashlib.sha256(f"{contract}\n{body}".encode()).hexdigest()[:16]
    text = (f"# Research pack\n- pack_id: {pack_id}\n- contract: {contract}\n- as_of: {as_of[:10]} (IG snapshot of {as_of[:16].replace('T', ' ')} UTC)\n"
            f"- instrument: the investor's whole account\n- sources: positions, values and cash are IG's snapshot; the sectors and figures are TradingView's capture of "
            f"{latest[0]['captured_at_utc'][:10]}; the last analysis comes from the investor's earlier answers\n\n{body}")
    pack = {"pack_id": pack_id, "contract": contract, "run_id": latest[0]["run_id"], "ticker": "PORTFOLIO", "isin": None, "name": "the investor's whole account",
            "as_of": as_of, "held": True, "profile": None, "missing": missing, "text": text, "model_hint": rc.model_hint, "rows": rows, "radiography": radio,
            "candidates": cands, "snapshot_age_days": age, "old_snapshot": age > rc.max_snapshot_age_days}
    pack["prompt"] = research.build_prompt(pack, cur, bench)
    pack["tokens"] = len(pack["prompt"]) // 4
    return pack
