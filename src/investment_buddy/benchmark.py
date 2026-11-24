"""Daily bars of the reference ETFs, read from the frames that IG's chart websocket (TradingView's data service) sends.

The collector keeps those frames raw, one file per run (captures.FRAMES_DIR). Observed (docs/decisions.md, 2026-11-24):
a frame holds messages framed as `~m~<length>~m~<json>`; `symbol_resolved` names the listing and its price step;
`timescale_update` carries `s: [{i, v: [epoch seconds, open, high, low, close, volume]}]` per series. After a click on
the 6M range and some drags of the chart, the daily series reach back more than a year.

Only series whose bars are one trading day apart are kept (a weekly or intraday series is never stored as daily), and
only closed days (bar date before the capture date). A stored bar is never modified.
"""

import hashlib
import json
import re
import sqlite3
from datetime import date, datetime, timezone
from decimal import Decimal
from statistics import median

from investment_buddy.captures import FRAMES_DIR

_FRAME = re.compile(r"~m~(\d+)~m~")
DAY = 24 * 3600


def _messages(text: str):
    i = 0
    while i < len(text):
        m = _FRAME.match(text, i)
        if not m:
            return
        n = int(m.group(1))
        yield text[m.end():m.end() + n]
        i = m.end() + n


def _is_daily(epochs: list[float]) -> bool:
    """One bar per trading day: no gap under 20 hours and a median gap of about a day (weekends make some gaps longer)."""
    gaps = [b - a for a, b in zip(epochs, epochs[1:])]
    return len(gaps) >= 2 and min(gaps) >= 20 * 3600 and median(gaps) <= 30 * 3600


def parse_frames(lines: list[dict]) -> dict:
    """{symbol, decimals, bars: {epoch: (o, h, l, c, v)}, problems} from the frames of ONE instrument."""
    symbol = decimals = None
    series: dict[str, dict[float, list]] = {}
    for line in lines:
        for message in _messages(line["payload"]):
            try:
                d = json.loads(message)
            except ValueError:
                continue
            if not isinstance(d, dict):
                continue
            if d.get("m") == "symbol_resolved" and symbol is None:
                info = d["p"][2]
                symbol, decimals = info["pro_name"], len(str(info["pricescale"])) - 1
            elif d.get("m") == "timescale_update":
                for sid, body in d["p"][1].items():
                    for bar in body.get("s", []):
                        series.setdefault(sid, {})[bar["v"][0]] = bar["v"][1:]
    problems, bars = [], {}
    if symbol is None:
        return {"symbol": None, "decimals": None, "bars": {}, "problems": ["no symbol_resolved message"]}
    for sid, by_epoch in series.items():
        epochs = sorted(by_epoch)
        if not _is_daily(epochs):
            continue  # intraday, weekly or monthly series (the chart loads one for every range): not stored
        for e in epochs:
            if e in bars and bars[e] != by_epoch[e]:
                problems.append(f"{symbol}: two daily series disagree on the bar of {datetime.fromtimestamp(e, timezone.utc).date()}")
                continue
            bars[e] = by_epoch[e]
    if not bars:
        problems.append(f"{symbol}: no daily series in the frames")
    return {"symbol": symbol, "decimals": decimals, "bars": bars, "problems": problems}


def _price(x: float, decimals: int) -> str:
    return f"{x:.{decimals}f}"  # the chart sends float32 noise (68.059998 for 68.06): the price step of the symbol rounds it


def import_frames(conn: sqlite3.Connection) -> dict:
    """Stores the bars of every frames file not imported yet (one fetch per instrument and file)."""
    fetches = bars_new = 0
    problems: list[str] = []
    for path in sorted(FRAMES_DIR.glob("*.jsonl")) if FRAMES_DIR.exists() else []:
        by_instrument: dict[str, list[dict]] = {}
        for raw in path.read_text(encoding="utf-8").splitlines():
            line = json.loads(raw)
            by_instrument.setdefault(line["instrument_id"], []).append(line)
        for instrument_id, lines in by_instrument.items():
            if conn.execute("SELECT 1 FROM benchmark_fetch WHERE instrument_id = ? AND source_file = ?", (instrument_id, path.name)).fetchone():
                continue
            parsed = parse_frames(lines)
            problems += parsed["problems"]
            captured = max(line["at_utc"] for line in lines)
            closed = [(e, v) for e, v in sorted(parsed["bars"].items())
                      if datetime.fromtimestamp(e, timezone.utc).date() < datetime.fromisoformat(captured).date()]
            if not closed:
                continue
            digest = hashlib.sha256("\n".join(line["payload"] for line in lines).encode()).hexdigest()
            dates = [datetime.fromtimestamp(e, timezone.utc).date().isoformat() for e, _ in closed]
            with conn:
                fetch_id = conn.execute(
                    "INSERT INTO benchmark_fetch (instrument_id, symbol, captured_at_utc, bar_count, first_bar_date, last_bar_date, "
                    "source_file, source_sha256) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (instrument_id, parsed["symbol"], captured, len(closed), dates[0], dates[-1], path.name, digest)).lastrowid
                for (e, v), day in zip(closed, dates):
                    row = [_price(x, parsed["decimals"]) for x in v[:4]] + [format(Decimal(repr(v[4])).normalize(), "f")]
                    old = conn.execute("SELECT open, high, low, close FROM benchmark_bar WHERE instrument_id = ? AND bar_date = ?",
                                       (instrument_id, day)).fetchone()
                    if old is None:
                        conn.execute("INSERT INTO benchmark_bar VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (instrument_id, day, *row, fetch_id))
                        bars_new += 1
                    elif list(old) != row[:4]:
                        problems.append(f"{parsed['symbol']} {day}: the bar differs from the stored one, the stored one is kept")
            fetches += 1
    return {"fetches_new": fetches, "bars_new": bars_new, "problems": problems}


def fetched_today(conn: sqlite3.Connection, instrument_id: str) -> bool:
    """True if a fetch of this instrument was captured today (machine's local date): the once-a-day rule."""
    row = conn.execute("SELECT MAX(captured_at_utc) FROM benchmark_fetch WHERE instrument_id = ?", (instrument_id,)).fetchone()
    return bool(row[0]) and datetime.fromisoformat(row[0]).astimezone().date() == date.today()
