"""The pack of the triage of a screen (phase 3, docs/decisions.md 2026-11-27): the best ranked stocks of a profile, held ones left out, built from the
captures already in the database (no contact with anyone). The model sorts them before the investor spends a full analysis on any of them; the refs
of the table are the tickers."""

import hashlib
import sqlite3

from investment_buddy import config, db, research, screener, screening

TICKER = "SCREEN"  # the ticker of a triage pack in `research_pack`


def build_triage_pack(conn: sqlite3.Connection, profile_name: str = screening.DEFAULT) -> dict:
    """Raises ValueError without a stock capture, with an unknown profile, or when fewer than two stocks are left to sort."""
    tc = config.get().research.triage
    latest = screener.latest_run(conn)
    if latest is None:
        raise ValueError("no stock capture yet: capture one on the Screening page")
    run, capture = latest
    ranked = screener.evaluated(conn, run["run_id"], screening.load_profile(conn, profile_name))
    ranked = ranked[(ranked["status"] == "ranked") & ranked["in_ig"].map(lambda v: v is not False)]  # what IG does not offer is not worth a sort
    snap = db.latest_snapshot(conn)
    held = {p["isin"] for p in snap["positions"] if p["isin"]} if snap else set()
    top = ranked[~ranked["isin"].isin(held)].head(tc.top_n) if "isin" in ranked else ranked.head(tc.top_n)
    if len(top) < 2:
        raise ValueError(f"fewer than two ranked stocks left to sort in the screen '{profile_name}' (held stocks are left out)")
    by_ticker = {r["ticker"]: r for r in capture.to_dict("records")}  # the evaluation keeps only the figures of the screen: the others come from the capture
    rows = [{**by_ticker.get(r["ticker"], r), "rank": r["rank"], "score": r["score"]} for r in top.to_dict("records")]
    show = lambda f, r: research._fmt(f, r.get(f)) or "n/a"  # noqa: E731
    table = research._table(("ref", "name", "sector", "country", "rank", "score", *tc.fields),
                            [(r["ticker"], research._name(r), show("sector", r), show("country", r), f"{r['rank']:.0f}", f"{r['score'] * 100:.0f}",
                              *(show(f, r) for f in tc.fields)) for r in rows])
    missing = [f"{r['ticker']}: {f}" for r in rows for f in tc.fields if show(f, r) == "n/a"]
    bench = research._benchmark(conn)
    body = "\n\n".join([f"## Stocks to sort (the {len(rows)} best ranked of the screen '{profile_name}', the stocks the investor holds left out)\n{table}",
                        f"## Benchmark\n{bench}", f"## Missing values\n{'; '.join(missing) if missing else 'none'}"])
    contract = tc.contract
    pack_id = hashlib.sha256(f"{contract}\n{body}".encode()).hexdigest()[:16]
    as_of = run["captured_at_utc"]
    name = f"the {len(rows)} best ranked stocks of the screen '{profile_name}'"
    text = (f"# Research pack\n- pack_id: {pack_id}\n- contract: {contract}\n- as_of: {as_of[:10]} (TradingView capture of {as_of[:16].replace('T', ' ')} UTC)\n"
            f"- instrument: {name}\n- sources: ranks, scores and figures are TradingView's capture, scored by the investor's software with the profile '{profile_name}'\n\n{body}")
    pack = {"pack_id": pack_id, "contract": contract, "run_id": run["run_id"], "ticker": TICKER, "isin": None, "name": name, "as_of": as_of, "held": False,
            "profile": profile_name, "missing": missing, "text": text, "model_hint": tc.model_hint, "refs": [r["ticker"] for r in rows],
            "rows": [{"ref": r["ticker"], "name": research._name(r), "rank": r["rank"]} for r in rows]}
    pack["prompt"] = research.build_prompt(pack, config.get().general.currency, bench)
    pack["tokens"] = len(pack["prompt"]) // 4
    return pack
