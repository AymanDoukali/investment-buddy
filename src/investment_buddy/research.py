"""Research packs (phase 3, docs/decisions.md 2026-11-25): what Python prepares for an LLM used through its web interface.

A pack is the data of one decision, dated and sourced, rendered as compact Markdown tables; the prompt wraps it with the
rules, the task and the output contract of its version (prompts/<name>_<version>.md). Nothing is sent anywhere from here:
the owner copies the prompt. A pack is stored when it is copied (insert-only, keyed by the hash of its content), so that an
answer pasted back later can be tied to the exact data it came from."""

import hashlib
import math
import sqlite3
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pandas as pd

from investment_buddy import config, db, follow, screener, screening, watchlist


def _fmt(field: str, v) -> str | None:
    """A value of the capture as the pack shows it; None if it is missing."""
    if v is None or (not isinstance(v, str) and pd.isna(v)) or v == "":
        return None
    if isinstance(v, str):
        return v
    if field.endswith("_date"):  # TradingView gives epoch seconds
        return datetime.fromtimestamp(float(v), timezone.utc).date().isoformat()
    for size, unit in ((1e12, "T"), (1e9, "B"), (1e6, "M")):
        if abs(v) >= size:
            return f"{v / size:.3g} {unit}"
    return f"{v:.4g}"


def _table(header: tuple, rows: list) -> str:
    cell = lambda c: str(c).replace("|", "/")  # noqa: E731 (a pipe would break the Markdown table)
    return "\n".join(["| " + " | ".join(header) + " |", "|" + "---|" * len(header),
                      *("| " + " | ".join(cell(c) for c in r) + " |" for r in rows)])


def _row(df: pd.DataFrame, ticker: str | None, isin: str | None) -> dict | None:
    """The row of a stock: by full ticker (NASDAQ:SEZL), by bare symbol (SEZL, case ignored; several listings are an error), or by ISIN."""
    if ticker and (df["ticker"] == ticker).any():
        return df[df["ticker"] == ticker].iloc[0].to_dict()
    if ticker and ":" not in ticker:
        same = df[df["ticker"].str.split(":").str[-1].str.upper() == ticker.upper()]
        if len(same) > 1:
            raise ValueError(f"{ticker} is listed on several exchanges: type one of {', '.join(same['ticker'])}")
        if len(same) == 1:
            return same.iloc[0].to_dict()
    return watchlist._tv_row(df, isin, ticker) if isin else None


def _screen_block(res: pd.DataFrame, ticker: str, name: str, p: config.Profile) -> str:
    scope = "sector and country" if p.peer_scope == "sector_country" else "sector"
    lines = [f"Profile: {name} (percentiles inside the {scope} of the stock; components: {', '.join(p.components)})."]
    if ticker not in res.index:
        return "\n".join([*lines, "Not evaluated by this profile."])
    r = res.loc[ticker]
    if r["status"] == "ranked":
        comps = ", ".join(f"{n} {r['score_' + n]:.0%}" for n in p.components if f"score_{n}" in r and pd.notna(r[f"score_{n}"]))
        lines.append(f"Ranked {int(r['rank'])} of {int((res['status'] == 'ranked').sum())}; score {r['score']:.0%} ({comps}).")
    else:
        lines.append(f"Rejected by the screen: {r['reasons']}.")
    if r["flags"]:
        lines.append(f"Warnings: {r['flags']}.")
    return "\n".join(lines)


def _peers(df: pd.DataFrame, res: pd.DataFrame, row: dict, n: int, fields: list[str]) -> str:
    """The n stocks of the same sector and country whose market cap is the closest (same capture)."""
    same = df[(df["sector"] == row.get("sector")) & (df["country"] == row.get("country")) & (df["ticker"] != row["ticker"])]
    caps = pd.to_numeric(same.get("market_cap_basic"), errors="coerce")
    cap = row.get("market_cap_basic")
    if not n or same.empty:
        return "No peer of the same sector and country in the capture."
    if cap and not pd.isna(cap):
        same = same.loc[(caps.apply(lambda c: math.log(c) if c and c > 0 else math.inf) - math.log(cap)).abs().sort_values().index[:n]]
    else:
        same = same.loc[caps.sort_values(ascending=False).index[:n]]

    def rank(t: str) -> str:
        if t not in res.index:
            return "n/a"
        return f"{int(res.loc[t, 'rank'])}" if res.loc[t, "status"] == "ranked" else "rejected"
    return _table(("ticker", *fields, "screen rank"), [(r["ticker"], *(_fmt(f, r.get(f)) or "n/a" for f in fields), rank(r["ticker"]))
                                                       for r in same.to_dict("records")])


def _position_block(conn: sqlite3.Connection, isin: str | None) -> tuple[str, bool]:
    snap = db.latest_snapshot(conn)
    if snap is None:
        return "No snapshot of the account yet.", False
    s = snap["snapshot"]
    total = Decimal(s["total_value"] or s["positions_value"])
    cash = db.cash(s)
    account = (f"Account (IG snapshot of {s['captured_at_utc'][:10]}): total {total:.2f} {s['currency']}, cash "
               f"{f'{cash:.2f}' if cash is not None else 'n/a'} {s['currency']}, {len(snap['positions'])} positions.")
    pos = next((p for p in snap["positions"] if isin and p["isin"] == isin), None)
    if pos is None:
        return f"Held: no.\n{account}", False
    value = Decimal(pos["current_value"])
    return (f"Held: yes. Quantity {pos['quantity']}, value {value:.2f} {s['currency']} at IG's price {pos['last_price']} {s['currency']}, "
            f"weight {value / total * 100:.1f} % of the account. The cost basis is left out on purpose.\n{account}"), True


def _benchmark(conn: sqlite3.Connection) -> str:
    """The main reference ETF (the first of config.yaml): its last IG close and its change over a year, if the bars reach back."""
    bid = config.get().benchmark.instrument_ids[0]
    sym = conn.execute("SELECT symbol FROM price_fetch WHERE instrument_id = ? ORDER BY captured_at_utc DESC LIMIT 1", (bid,)).fetchone()
    name = sym["symbol"] if sym else bid
    last = conn.execute("SELECT bar_date, close FROM price_bar WHERE instrument_id = ? ORDER BY bar_date DESC LIMIT 1", (bid,)).fetchone()
    if last is None:
        return f"{name} (no stored close)"
    year = follow._bar_close(conn, bid, (date.fromisoformat(last["bar_date"]) - timedelta(days=365)).isoformat())
    change = f"{float(last['close']) / year[1] * 100 - 100:+.1f} % over a year" if year else "change over a year unknown"
    return f"{name} (IG daily closes in EUR: {float(last['close']):.2f} on {last['bar_date']}, {change})"


def build_pack(conn: sqlite3.Connection, ticker: str | None = None, isin: str | None = None,
               profile: str = screening.DEFAULT, contract: str | None = None) -> dict:
    """The pack and the prompt of one stock of the latest stock capture. Raises ValueError if the stock is not there."""
    cfg = config.get().research
    contract = contract or cfg.deep_dive.contract
    latest = screener.latest_run(conn)
    if latest is None:
        raise ValueError("no stock capture yet: capture one on the Screening page")
    run, df = latest
    row = _row(df, ticker, isin)
    if row is None:
        raise ValueError(f"{ticker or isin} is not in the latest stock capture of {run['captured_at_utc'][:10]} "
                         "(an ETF, a stock below the capture floor, or a secondary listing)")
    p = screening.load_profile(conn, profile)
    res = screener.evaluated(conn, run["run_id"], p).set_index("ticker")
    missing, parts = [], []
    for title, fields in cfg.deep_dive.sections.items():
        values = [(f, _fmt(f, row.get(f))) for f in fields]
        missing += [f for f, v in values if v is None]
        parts.append(f"## {title}\n" + _table(("field", "value"), [(f, v or "n/a") for f, v in values]))
    position, held = _position_block(conn, row.get("isin"))
    bench = _benchmark(conn)  # part of the hashed body: the prompt quotes it, so the same pack_id always means the same prompt
    parts += [f"## Screen\n{_screen_block(res, row['ticker'], profile, p)}",
              f"## Peers (same sector and country, closest market cap)\n{_peers(df, res, row, cfg.peers, cfg.deep_dive.peer_fields)}",
              f"## Position in the investor's account\n{position}",
              f"## Benchmark\n{bench}",
              f"## Missing values\n{', '.join(missing) if missing else 'none'}"]
    name = row.get("description") or row.get("name") or row["ticker"]
    as_of = run["captured_at_utc"]
    body = "\n\n".join(parts)
    pack_id = hashlib.sha256(f"{contract}\n{body}".encode()).hexdigest()[:16]
    text = (f"# Research pack\n- pack_id: {pack_id}\n- contract: {contract}\n- as_of: {as_of[:10]} (TradingView capture of "
            f"{as_of[:16].replace('T', ' ')} UTC)\n- instrument: {name} ({row['ticker']}, {row.get('isin') or 'no ISIN'})\n\n{body}")
    pack = {"pack_id": pack_id, "contract": contract, "run_id": run["run_id"], "ticker": row["ticker"], "isin": row.get("isin"),
            "name": name, "as_of": as_of, "held": held, "profile": profile, "missing": missing, "text": text, "model_hint": cfg.deep_dive.model_hint}
    pack["prompt"] = build_prompt(pack, row.get("currency") or "n/a", bench)
    pack["tokens"] = len(pack["prompt"]) // 4  # rough estimate: about 4 characters per token in English
    return pack


def prompt_path(contract: str):
    return config.get().path("prompts") / f"{contract.replace('/', '_')}.md"


def build_prompt(pack: dict, currency: str, benchmark: str) -> str:
    cfg = config.get().research
    as_of = date.fromisoformat(pack["as_of"][:10])
    values = {"PACK": pack["text"], "PACK_ID": pack["pack_id"], "CONTRACT": pack["contract"], "AS_OF": as_of.isoformat(),
              "HORIZON": str(cfg.horizon_months), "LANGUAGE": cfg.language, "CURRENCY": currency, "BENCHMARK": benchmark,
              "INSTRUMENT": f"{pack['name']} ({pack['ticker']})",
              "REVIEW_EXAMPLE": (as_of + timedelta(days=cfg.horizon_months * 15)).isoformat()}  # half the horizon
    text = prompt_path(pack["contract"]).read_text(encoding="utf-8")
    for key, value in values.items():
        text = text.replace("{{" + key + "}}", value)
    if "{{" in text:
        raise ValueError(f"unknown placeholder in {prompt_path(pack['contract']).name}: {text[text.index('{{'):][:30]}")
    return text


def store(conn: sqlite3.Connection, pack: dict) -> bool:
    """Keep a pack and its exact prompt (the one copied). True if it was new; a pack is never changed after it is stored."""
    with conn:
        cur = conn.execute(
            "INSERT OR IGNORE INTO research_pack (pack_id, contract, run_id, ticker, isin, as_of_utc, stored_at_utc, pack_text, prompt_text, prompt_sha256, profile) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (pack["pack_id"], pack["contract"], pack["run_id"], pack["ticker"], pack["isin"], pack["as_of"],
             datetime.now(timezone.utc).isoformat(), pack["text"], pack["prompt"], hashlib.sha256(pack["prompt"].encode()).hexdigest(), pack["profile"]))
    return cur.rowcount == 1
