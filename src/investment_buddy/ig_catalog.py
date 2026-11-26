"""IG's own list of instruments (stocks and ETFs), captured from the search of the platform and matched with the screening.

Run it from the Sync page (button) or with `python -m investment_buddy.ig_catalog [--visible]`. It uses the collector's
browser profile: the application's own search call gives the session headers, which stay in memory (never printed, never
written), then the same request is repeated page by page (200 per page, a pause between two requests, no retry, stop at the
first answer that is not 200). It never logs in: with an expired session it stops and asks for a sync first.

A capture is refused when IG's own count is not reached: a partial list would mark real instruments as missing on IG."""

import argparse
import json
import re
import sqlite3
import time
from datetime import datetime, timezone
from urllib.parse import urlsplit

import pandas as pd

from investment_buddy import config, db
from investment_buddy.captures import PROFILE_DIR

_cfg = config.get().catalog
_HEADERS = {"accept", "accept-language", "content-type", "ig-account-id", "x-device-user-agent", "x-ig-device_locale", "x-security-token"}


# --- matching with TradingView ----------------------------------------------------------------------------------------

def _name_key(name: str | None) -> str:
    """A company name without case, punctuation or legal form: "Nvidia Corp." and "NVIDIA Corporation" give the same text."""
    text = re.sub(r"(?<=\w)\.(?=\w)", "", (name if isinstance(name, str) else "").lower()).replace("&", " and ")  # "S.p.A." -> "spa"; a name missing from a capture is NaN
    words = re.findall(r"[a-z0-9]+", text)
    return " ".join(w for w in words if w not in _cfg.name_noise_words)


def _compatible(a: str, b: str) -> bool:
    """Same name, or one is the start of the other ("Alphabet Inc" and "Alphabet Inc Class A"); never an empty or tiny text."""
    short, long = sorted((a, b), key=len)
    return len(short) >= 3 and long.startswith(short)


def latest_items(conn: sqlite3.Connection, instrument_type: str) -> list[sqlite3.Row]:
    last = conn.execute("SELECT catalog_id FROM ig_catalog_run WHERE instrument_type = ? ORDER BY captured_at_utc DESC LIMIT 1",
                        (instrument_type,)).fetchone()
    return [] if last is None else conn.execute("SELECT * FROM ig_catalog_item WHERE catalog_id = ?", (last["catalog_id"],)).fetchall()


def latest_id(conn: sqlite3.Connection, instrument_type: str = "STOCK") -> int | None:
    """The id of the newest capture of a type (what a cached result depends on besides the stocks themselves)."""
    last = conn.execute("SELECT catalog_id FROM ig_catalog_run WHERE instrument_type = ? ORDER BY captured_at_utc DESC LIMIT 1", (instrument_type,)).fetchone()
    return None if last is None else last["catalog_id"]


def _matches(items: list[sqlite3.Row], df: pd.DataFrame) -> list[bool]:
    """Per row of a TradingView capture: IG lists an instrument with the same code and a compatible name."""
    by_code: dict[str, list[str]] = {}
    for it in items:
        by_code.setdefault(it["ticker_code"].strip().upper(), []).append(_name_key(it["name"]))
    descriptions = df["description"] if "description" in df else pd.Series("", index=df.index)
    return [any(_compatible(_name_key(d), n) for n in by_code.get(str(code).strip().upper(), ())) for code, d in zip(df["name"], descriptions)]


def mark(conn: sqlite3.Connection, df: pd.DataFrame) -> pd.DataFrame:
    """The capture with a column `in_ig`: True when IG lists a stock with the same code and a compatible name, False when it does
    not, None for every row while no stock catalogue was captured (unknown is not "not on IG"). Derived on read, from the
    latest catalogue."""
    out = df.copy()
    items = latest_items(conn, "STOCK")
    if not items or "name" not in df:
        out["in_ig"] = None
        return out
    out["in_ig"] = _matches(items, df)
    return out


def codes(conn: sqlite3.Connection, instrument_type: str) -> list[str]:
    """The distinct ticker codes of the latest catalogue of a type, sorted (what the scanner is asked for)."""
    return sorted({it["ticker_code"].strip().upper() for it in latest_items(conn, instrument_type)})


def known_isins(conn: sqlite3.Connection) -> list[str]:
    """The ISINs of what the owner holds or watches: IG's by definition, even when the catalogue's code or name does not match."""
    return sorted({r[0] for r in conn.execute("SELECT isin FROM instrument UNION SELECT isin FROM watchlist_item") if r[0]})


def keep(conn: sqlite3.Connection, df: pd.DataFrame, instrument_type: str) -> pd.DataFrame:
    """What IG offers, in a TradingView answer: the rows with a code and a compatible name of the latest catalogue of this type, plus the
    rows of an ISIN the owner holds or watches. One row per ISIN: first the rows that match the catalogue (the code IG shows), then the
    primary listing. A row without ISIN is kept."""
    items = latest_items(conn, instrument_type)
    d = df.assign(_ig=_matches(items, df) if len(df) else [], _held=df["isin"].isin(known_isins(conn)) if "isin" in df else False)
    d = d[d["_ig"] | d["_held"]]
    d = d.sort_values(["_ig", "is_primary"] if "is_primary" in d else ["_ig"], ascending=False, kind="stable")
    has_isin = d["isin"].notna() if "isin" in d else pd.Series(False, index=d.index)
    return pd.concat([d[has_isin].drop_duplicates("isin"), d[~has_isin]]).drop(columns=["_ig", "_held"]).reset_index(drop=True)


def presence(conn: sqlite3.Connection, code: str, description: str | None, types: tuple[str, ...] = ("STOCK", "ETF")) -> dict:
    """Does IG list this instrument, from the latest catalogue of each type asked? {status: yes | no | unknown, at, and for a yes: ig_id, name,
    type}. `unknown` = no catalogue of these types was ever captured (unknown is not "not at IG"). The rule is that of `mark`: the same code
    and a compatible name. Derived on read: a new catalogue capture changes the answer."""
    runs = [(t, r) for t in types if (r := conn.execute("SELECT catalog_id, captured_at_utc FROM ig_catalog_run WHERE instrument_type = ? "
                                                          "ORDER BY captured_at_utc DESC LIMIT 1", (t,)).fetchone())]
    if not runs:
        return {"status": "unknown", "at": None}
    key = _name_key(description if isinstance(description, str) else "")
    for kind, run in runs:
        for it in conn.execute("SELECT ig_id, name FROM ig_catalog_item WHERE catalog_id = ? AND UPPER(TRIM(ticker_code)) = ?",
                               (run["catalog_id"], str(code).strip().upper())):
            if _compatible(key, _name_key(it["name"])):
                return {"status": "yes", "at": run["captured_at_utc"], "ig_id": it["ig_id"], "name": it["name"], "type": kind}
    return {"status": "no", "at": max(r["captured_at_utc"] for _, r in runs)}


# --- storage ----------------------------------------------------------------------------------------------------------

def store(conn: sqlite3.Connection, instrument_type: str, items: list[dict], at: str, page_size: int) -> int:
    with conn:
        run = conn.execute("INSERT INTO ig_catalog_run (captured_at_utc, instrument_type, page_size, row_count) VALUES (?, ?, ?, ?)",
                           (at, instrument_type, page_size, len(items))).lastrowid
        conn.executemany(
            "INSERT INTO ig_catalog_item VALUES (?, ?, ?, ?, ?, ?, ?)",
            [(run, i["id"], i["name"], i["tickerCode"], json.dumps(i.get("sectors") or [], ensure_ascii=False),
              json.dumps(i.get("countries") or [], ensure_ascii=False), i.get("dividendTreatment")) for i in items])  # `logoURL` is signed: not kept
    return run


def split_usable(items: list[dict]) -> tuple[list[dict], list[dict]]:
    """(usable, ignored): an instrument without ticker code or name cannot be matched, so it is not stored (but it is reported)."""
    usable = [i for i in items if (i.get("tickerCode") or "").strip() and (i.get("name") or "").strip()]
    return usable, [i for i in items if i not in usable]


def view(conn: sqlite3.Connection) -> list[dict]:
    """For the Sync page: per type, the last capture, its size and whether a new one is due."""
    out = []
    for t in _cfg.types:
        last = conn.execute("SELECT captured_at_utc, row_count FROM ig_catalog_run WHERE instrument_type = ? ORDER BY captured_at_utc DESC LIMIT 1", (t,)).fetchone()
        days = (datetime.now(timezone.utc) - datetime.fromisoformat(last["captured_at_utc"])).days if last else None
        out.append({"type": t, "at": last["captured_at_utc"] if last else None, "rows": last["row_count"] if last else None, "days": days,
                    "due": days is None or days >= _cfg.reminder_days})
    return out


# --- the capture itself -----------------------------------------------------------------------------------------------

def _body(instrument_type: str, page: int) -> str:
    empty = {"values": []}
    return json.dumps({"pageNumber": page, "pageSize": _cfg.page_size,
                       "filters": {"instrumentType": instrument_type, "country": empty, "dividendTreatment": empty, "provider": empty, "sector": empty}})


def pages(ctx, url: str, headers: dict, instrument_type: str):
    """Every page of one type, in order. Stops with an error at the first answer that is not 200 or that disagrees with IG's own count."""
    page = 0
    while True:
        r = ctx.request.post(url, headers=headers, data=_body(instrument_type, page))
        if r.status != 200:
            raise RuntimeError(f"IG answered {r.status} for page {page} of {instrument_type}: the capture is stopped, nothing is stored for this type")
        data = json.loads(r.body())
        yield data
        if page + 1 >= data["meta"]["totalPages"] or not data["instruments"]:
            return
        page += 1
        if page >= _cfg.max_pages:
            raise RuntimeError(f"more than {_cfg.max_pages} pages for {instrument_type}: stopped")
        time.sleep(_cfg.pause_seconds)


def capture_type(ctx, url: str, headers: dict, instrument_type: str) -> tuple[list[dict], str]:
    at = datetime.now(timezone.utc).isoformat()
    items: dict[str, dict] = {}
    announced = None
    for data in pages(ctx, url, headers, instrument_type):
        announced = data["meta"]["totalResults"]
        counted = {f["value"]: f["count"] for f in data.get("filters", {}).get("instrumentType", [])}
        if instrument_type in counted and counted[instrument_type] != announced:
            raise RuntimeError(f"{instrument_type}: the page announces {announced} results but IG's own filter counts {counted[instrument_type]}")
        for i in data["instruments"]:
            items.setdefault(i["id"], i)
    if announced is None or len(items) < announced:
        raise RuntimeError(f"{instrument_type}: {len(items)} distinct instruments received of {announced} announced, the capture is refused")
    return list(items.values()), at


def capture(visible: bool = False) -> list[dict]:
    """Capture every type of config.yaml. Returns what was stored; raises on the first problem (the types done before stay stored)."""
    headers: dict = {}
    stored = []

    def on_request(req):
        if req.method == "POST" and urlsplit(req.url).path.endswith("/instruments/search") and not headers:
            try:
                h = {k: v for k, v in req.all_headers().items() if k.lower() in _HEADERS}
            except Exception:  # noqa: BLE001 (request cancelled while the page navigates: wait for the next search request)
                return
            headers.update(url=req.url, h=h)  # set together, so a half-filled `headers` never ends the wait

    from playwright.sync_api import sync_playwright  # only a capture needs the browser, not the pages that read the catalogue

    cfg = config.get()
    conn = db.connect()
    try:
        with sync_playwright() as p:
            ctx = p.chromium.launch_persistent_context(str(PROFILE_DIR), channel=cfg.browser.channel, headless=cfg.browser.headless and not visible)
            try:
                ctx.on("request", on_request)
                page = ctx.pages[0] if ctx.pages else ctx.new_page()
                page.goto(cfg.ig.pages.discover, wait_until="domcontentloaded")
                try:
                    page.locator(cfg.ig.search_input).first.fill("a", timeout=cfg.collector.wait_timeout_seconds * 1000)  # the app's own search
                except Exception as e:  # noqa: BLE001 (the page is not usable whatever the reason: stop with a clear message)
                    raise RuntimeError(f"search box not found on {urlsplit(page.url).netloc}{urlsplit(page.url).path}: the session may have expired, run a sync first") from e
                deadline = time.monotonic() + cfg.collector.wait_timeout_seconds
                while not headers and time.monotonic() < deadline:
                    page.wait_for_timeout(cfg.browser.poll_interval_ms)
                if not headers:
                    raise RuntimeError("the platform did not send a search request: nothing to copy the session from")
                for t in _cfg.types:
                    items, at = capture_type(ctx, headers["url"], {**headers["h"], "Referer": cfg.ig.pages.instrument.split("/eu/")[0] + "/"}, t)
                    items, ignored = split_usable(items)
                    store(conn, t, items, at, _cfg.page_size)
                    stored.append({"type": t, "rows": len(items), "ignored": len(ignored)})
                    print(f"{t}: {len(items)} instruments stored", flush=True)
                    if ignored:  # the Sync page shows the lines that contain "ignored"
                        shown = "; ".join(f"{i.get('name')!r} (id {i['id']})" for i in ignored[:20])
                        print(f"{t}: {len(ignored)} ignored, no ticker code or no name: {shown}{' ...' if len(ignored) > 20 else ''}", flush=True)
                    time.sleep(_cfg.pause_seconds)
            finally:
                ctx.close()
    finally:
        conn.close()
    return stored


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--visible", action="store_true", help="show the Edge window for this run")
    capture(parser.parse_args().visible)


if __name__ == "__main__":
    main()
