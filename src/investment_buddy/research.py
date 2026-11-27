"""Research packs (phase 3, docs/decisions.md 2026-11-25): what Python prepares for an LLM used through its web interface.

A pack is the data of one decision, dated and sourced, rendered as compact Markdown tables; the prompt wraps it with the
rules, the task and the output contract of its version (prompts/<name>_<version>.md). Nothing is sent anywhere from here:
the owner copies the prompt. A pack is stored when it is copied (insert-only, keyed by the hash of its content), so that an
answer pasted back later can be tied to the exact data it came from.

Sources (owner's decision, 2026-11-25): the prices are IG's (daily closes of the instrument the owner would buy, in euros) and
every price figure is computed by indicators.py from them; the accounts, ratios and market capitalisation are TradingView's.
A stock IG does not offer, or whose prices were not fetched yet, gets no pack (NoIgPrices says why)."""

import hashlib
import math
import re
import sqlite3
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pandas as pd

from investment_buddy import benchmark, config, db, follow, ig_catalog, indicators, screener, screening, watchlist

PRICE_LINE = re.compile(r"^- price: close (\S+) (\S+) on (\d{4}-\d{2}-\d{2})", re.M)


def _name(row: dict) -> str:
    """The name of a stock row (a field missing from the capture is NaN, which `or` would take for a name)."""
    return next((v for v in (row.get("description"), row.get("name")) if isinstance(v, str) and v), row["ticker"])


class NoIgPrices(ValueError):
    """The stock has no IG price history. `args[0]` says what is missing; `addable` = adding it to the watchlist is the next step."""

    def __init__(self, why: str, row: dict, addable: bool):
        super().__init__(why)
        self.isin, self.ticker, self.name, self.addable = row.get("isin"), row["ticker"], _name(row), addable


class NotAtIg(ValueError):
    """IG's latest catalogue does not list this stock: no run on IG is worth making."""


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


# --- IG's prices -------------------------------------------------------------------------------------------------------

def _bars(conn: sqlite3.Connection, instrument_id: str) -> list[dict]:
    rows = conn.execute("SELECT bar_date, high, low, close FROM price_bar WHERE instrument_id = ? ORDER BY bar_date", (instrument_id,)).fetchall()
    return [{"day": date.fromisoformat(r["bar_date"]), "high": float(r["high"]), "low": float(r["low"]), "close": float(r["close"]),
             "close_text": r["close"]} for r in rows]


def ig_prices(conn: sqlite3.Connection, isin: str | None) -> tuple[sqlite3.Row, list[dict]] | tuple[None, str]:
    """(the watchlist item of the stock, its IG daily bars), or (None, why) when there is nothing to compute from."""
    if not isin:
        return None, "the capture has no ISIN for this stock, so IG cannot be searched"
    item = conn.execute("SELECT * FROM watchlist_item WHERE isin = ?", (isin,)).fetchone()
    if item is None:
        return None, "not in the watchlist: IG was never asked about this stock"
    why = {"to_find": "in the watchlist, but no Sync has searched it on IG yet",
           "not_found": "IG does not offer it: the search by ISIN found nothing",
           "ambiguous": "IG's search by ISIN was ambiguous: it cannot be matched"}.get(item["ig_status"])
    if why:
        return None, why
    bars = _bars(conn, item["ig_instrument_id"])
    return (item, bars) if bars else (None, "found on IG, but its prices were not fetched yet: run a Sync")


def ig_figures(conn: sqlite3.Connection, isin: str | None) -> dict | None:
    """The price figures of the latest stored IG bars of a stock; None without them."""
    item, bars = ig_prices(conn, isin)
    return indicators.figures(bars) if item is not None else None


def pack_table(pack_text: str, title: str) -> list[list[str]]:
    """The rows (cells) of the Markdown table under `## <title>...` of a stored pack, the header left out."""
    m = re.search(r"^## " + re.escape(title) + r"[^\n]*\n(.*?)(?=^## |\Z)", pack_text, re.S | re.M)
    lines = [line for line in (m.group(1).splitlines() if m else []) if line.startswith("|")]
    return [[c.strip() for c in line.strip().strip("|").split("|")] for line in lines[2:]]  # the header and its rule come first


def pack_refs(pack_text: str, title: str) -> list[str]:
    """The refs (first column) of the positions or candidates of a portfolio pack."""
    return [row[0] for row in pack_table(pack_text, title)]


def pack_price(pack_text: str) -> tuple[float, str, str] | None:
    """(close, currency, day) of the price line of a stored pack: what the prices of an answer are judged against."""
    m = PRICE_LINE.search(pack_text)
    return (float(m.group(1)), m.group(2), m.group(3)) if m else None


# --- blocks of the pack --------------------------------------------------------------------------------------------------

def _price_block(item: sqlite3.Row, bars: list[dict], fig: dict, as_of: date) -> str:
    cur = config.get().general.currency
    cfg = config.get().research.indicators
    show = lambda k, v: "n/a" if v is None else (f"{v:+.1f}" if k.startswith("change_") else f"{v:.1f}" if k.startswith("volatility_") else f"{v:.0f}" if k.startswith("rsi") else f"{v:.2f}")  # noqa: E731
    rows = [(k, show(k, v)) for k, v in fig.items()]
    rows[0] = ("close", bars[-1]["close_text"])  # as IG gave it, not rounded
    lines = [f"## Prices (IG, daily closes of {item['ig_chart_symbol']}, in {cur})",
             _table(("field", "value"), [*rows, ("last_bar", bars[-1]["day"].isoformat()), ("days_of_history", len(bars))])]
    if (as_of - bars[-1]["day"]).days > cfg.stale_days:
        lines.append(f"Warning: the last IG bar is {(as_of - bars[-1]['day']).days} days older than the TradingView capture of this pack.")
    return "\n".join(lines)


def _screen_block(res: pd.DataFrame | None, ticker: str, name: str | None, p: config.Profile | None) -> str:
    if res is None:
        return "No screen was applied: the investor chose this stock himself."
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


def _peers(df: pd.DataFrame, res: pd.DataFrame | None, row: dict, n: int, fields: list[str]) -> str:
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
    header = ("ticker", *fields, *(("screen rank",) if res is not None else ()))
    return _table(header, [(r["ticker"], *(_fmt(f, r.get(f)) or "n/a" for f in fields), *((rank(r["ticker"]),) if res is not None else ()))
                           for r in same.to_dict("records")])


def _stock_row(conn: sqlite3.Connection, ticker: str | None, isin: str | None) -> tuple[dict, pd.DataFrame, dict]:
    """(the latest stock capture, its rows, the row of the stock). ValueError if there is no capture or the stock is not in it."""
    latest = screener.latest_run(conn)
    if latest is None:
        raise ValueError("no stock capture yet: capture one on the Screening page")
    run, df = latest
    row = _row(df, ticker, isin)
    if row is None:
        raise ValueError(f"{ticker or isin} is not in the latest stock capture of {run['captured_at_utc'][:10]} "
                         "(an ETF, a stock below the capture floor, or a secondary listing)")
    return run, df, row


def plan(conn: sqlite3.Connection, ticker: str | None, isin: str | None) -> dict:
    """What preparing the pack of a stock needs, without contacting anyone: the stock must be in the latest TradingView capture and in
    IG's latest catalogue (NotAtIg if that lists it nowhere). {row, presence, instrument_id (IG's), last (day of the last IG fetch),
    fresh}. `fresh`: IG's prices of today are stored, so the pack can be built at once; otherwise the owner's click fetches them."""
    run, df, row = _stock_row(conn, ticker, isin)
    description = row.get("description") if isinstance(row.get("description"), str) else None
    pres = ig_catalog.presence(conn, str(row["name"]), description, ("STOCK",))
    if pres["status"] == "no":
        raise NotAtIg(f"{row['ticker']} is not in IG's catalogue of {pres['at'][:10]}: IG does not offer it, so there is nothing to analyse")
    item = conn.execute("SELECT * FROM watchlist_item WHERE isin = ?", (row.get("isin"),)).fetchone() if row.get("isin") else None
    known = item["ig_instrument_id"] if item and item["ig_status"] == "found" else None
    instrument_id = known or pres.get("ig_id")
    if not instrument_id:
        raise ValueError("IG's catalogue was never captured, so the IG id of this stock is unknown: capture it on the Sync page first")
    last = conn.execute("SELECT MAX(captured_at_utc) FROM price_fetch WHERE instrument_id = ?", (instrument_id,)).fetchone()[0]
    return {"row": row, "name": _name(row), "presence": pres, "instrument_id": instrument_id, "last": last[:10] if last else None,
            "fresh": bool(known) and benchmark.fetched_today(conn, instrument_id)}


ID = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")


def capture_argv(plan_: dict) -> list[str]:
    """The command of the short IG run for this stock (a subprocess: Playwright never runs inside the web server)."""
    isin = plan_["row"].get("isin")
    if not ID.fullmatch(plan_["instrument_id"]) or not isin or not watchlist.ISIN.fullmatch(isin):
        raise ValueError("the IG id or the ISIN of this stock is not usable")
    return ["-m", "investment_buddy.collect", "--instrument", plan_["instrument_id"], "--isin", isin,
            "--ticker", plan_["row"]["ticker"], "--name", plan_["name"]]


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
               profile: str | None = None, contract: str | None = None, previous: str | None = None) -> dict:
    """The pack and the prompt of one stock of the latest stock capture. `profile` (a screen) is optional. `previous` (the text of the advice
    already given, see after_earnings.py) makes it the pack of an update after the results: that block comes first, the screen and the peers are left out.
    Raises ValueError if the stock is not in the capture, NoIgPrices if IG has no price history of it."""
    cfg = config.get().research
    contract = contract or cfg.deep_dive.contract
    run, df, row = _stock_row(conn, ticker, isin)
    item, bars = ig_prices(conn, row.get("isin"))
    if item is None:
        raise NoIgPrices(bars, row, addable=bars.startswith("not in the watchlist"))
    as_of = run["captured_at_utc"]
    fig = indicators.figures(bars)
    p = res = None
    if profile:
        p = screening.load_profile(conn, profile)
        res = screener.evaluated(conn, run["run_id"], p).set_index("ticker")
    missing, parts = [k for k, v in fig.items() if v is None], [*([previous] if previous else []), _price_block(item, bars, fig, date.fromisoformat(as_of[:10]))]
    for title, fields in cfg.deep_dive.sections.items():
        values = [(f, _fmt(f, row.get(f))) for f in fields]
        missing += [f for f, v in values if v is None]
        parts.append(f"## {title}\n" + _table(("field", "value"), [(f, v or "n/a") for f, v in values]))
    position, held = _position_block(conn, row.get("isin"))
    bench = _benchmark(conn)  # part of the hashed body: the prompt quotes it, so the same pack_id always means the same prompt
    if not previous:
        parts += [f"## Screen\n{_screen_block(res, row['ticker'], profile, p)}",
                  f"## Peers (same sector and country, closest market cap)\n{_peers(df, res, row, cfg.peers, cfg.deep_dive.peer_fields)}"]
    parts += [f"## Position in the investor's account\n{position}",
              f"## Benchmark\n{bench}",
              f"## Missing values\n{', '.join(missing) if missing else 'none'}"]
    name = _name(row)
    body = "\n\n".join(parts)
    pack_id = hashlib.sha256(f"{contract}\n{body}".encode()).hexdigest()[:16]
    cur = config.get().general.currency
    text = (f"# Research pack\n- pack_id: {pack_id}\n- contract: {contract}\n- as_of: {as_of[:10]} (TradingView capture of "
            f"{as_of[:16].replace('T', ' ')} UTC)\n- instrument: {name} ({row['ticker']}, {row.get('isin') or 'no ISIN'})\n"
            f"- sources: the price table is IG's, every other table is TradingView's capture\n"
            f"- price: close {bars[-1]['close_text']} {cur} on {bars[-1]['day'].isoformat()} (IG, {item['ig_chart_symbol']})\n\n{body}")
    pack = {"pack_id": pack_id, "contract": contract, "run_id": run["run_id"], "ticker": row["ticker"], "isin": row.get("isin"),
            "name": name, "as_of": as_of, "held": held, "profile": profile or None, "missing": missing, "text": text,
            "model_hint": (cfg.after_earnings if previous else cfg.deep_dive).model_hint, "close": bars[-1]["close"], "price_day": bars[-1]["day"].isoformat()}
    pack["prompt"] = build_prompt(pack, cur, bench)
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
              "REVIEW_EXAMPLE": (as_of + timedelta(days=cfg.horizon_months * 15)).isoformat(),  # half the horizon
              **pack.get("values", {})}  # what only one prompt needs (the world briefing's window)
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
