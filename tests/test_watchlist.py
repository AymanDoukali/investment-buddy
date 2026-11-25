from datetime import date, timedelta

import pandas as pd
import pytest
from test_screening import stock

from investment_buddy import collect, db, screener, watchlist

ISIN = "US8168511090"
IG_ID = "982e8d20-bbef-4156-86ab-2ae3979ad2a2"


def test_watchlist_is_keyed_by_isin_and_shows_the_latest_capture(tmp_path):
    conn = db.connect(tmp_path / "t.db")
    assert watchlist.add(conn, " us8168511090 ", "NASDAQ:SEZL", "Sezzle", "screening:default")
    assert not watchlist.add(conn, ISIN)  # already there: nothing is overwritten
    for bad in ("SEZL", "US816851109", ""):
        with pytest.raises(ValueError):
            watchlist.add(conn, bad)
    row = {**stock("NASDAQ:SEZL", close=100), "isin": ISIN, "currency": "USD", "change": 1.5}
    screener.store(conn, pd.DataFrame([row, {**stock("NYSE:X"), "isin": "US0000000000"}]), {}, "2026-11-25T10:00:00+00:00")
    item = watchlist.view(conn)["items"][0]
    assert item["in_capture"] and item["tv"]["close"] == 100 and item["tv"]["change"] == 1.5
    assert item["tv"]["Perf.YTD"] is None and item["ig"] is None  # a missing figure is None, never nan
    watchlist.remove(conn, ISIN)
    assert watchlist.view(conn)["items"] == []


def test_ig_search_results_bars_and_the_recheck_of_what_was_not_found(tmp_path):
    conn = db.connect(tmp_path / "t.db")
    watchlist.add(conn, ISIN)
    assert watchlist.to_find(conn) == [ISIN]
    with pytest.raises(ValueError):
        watchlist.record_search(conn, ISIN, "found")  # a found instrument comes with its details
    watchlist.record_search(conn, ISIN, "not_found")
    assert watchlist.to_find(conn) == []  # searched just now: not again before recheck_not_found_days
    conn.execute("UPDATE watchlist_item SET ig_checked_at_utc = '2020-01-01T00:00:00+00:00'")
    assert watchlist.to_find(conn) == [ISIN]
    watchlist.record_search(conn, ISIN, "found", {"id": IG_ID, "name": "Sezzle Inc", "type": "STOCK", "chart_symbol": "NASDAQ:SEZL"})
    assert watchlist.to_find(conn) == [] and watchlist.found_ids(conn) == [IG_ID]
    assert watchlist.needs_deep_history(conn, IG_ID)  # no bar yet
    day = date.today() - timedelta(days=1)
    conn.execute("INSERT INTO price_fetch (instrument_id, symbol, captured_at_utc, bar_count, first_bar_date, last_bar_date, source_file, source_sha256) "
                 "VALUES (?, 'X:Y', '2026-01-01T00:00:00+00:00', 2, ?, ?, 'f', 'h')", (IG_ID, (day - timedelta(days=40)).isoformat(), day.isoformat()))
    for d, close in ((day - timedelta(days=40), "50"), (day, "60")):
        conn.execute("INSERT INTO price_bar VALUES (?, ?, '1', '2', '0.5', ?, '10', 1)", (IG_ID, d.isoformat(), close))
    assert not watchlist.needs_deep_history(conn, IG_ID)
    item = watchlist.detail(conn, ISIN)
    assert item["ig"]["close"] == 60 and abs(item["ig"]["month"] - 20) < 1e-9 and [p["y"] for p in item["chart"]] == [50, 60]


class FakePage:
    """Stands for the browser: typing an ISIN makes the search answer `results`; a page of an instrument makes its details arrive."""

    def __init__(self, t, results, details):
        self.t, self.results, self.details = t, results, details

    def goto(self, url, wait_until=None):
        instrument_id = url.rsplit("/", 1)[-1]
        if instrument_id in self.details:
            self.t["detail_info"][instrument_id] = self.details[instrument_id]

    def locator(self, selector):
        page = self
        return type("L", (), {"first": type("F", (), {"fill": lambda self, isin, timeout=None: page.t.update(search_result=page.results)})()})()

    def wait_for_timeout(self, ms):
        pass


def _resolve(results, details):
    t = {"search_for": None, "search_result": None, "detail_info": {}}
    return collect._resolve(FakePage(t, results, details), t, ISIN)


def test_an_instrument_is_found_only_when_its_details_carry_the_same_isin():
    other = {"id": "a" * 8 + "-0000-0000-0000-" + "0" * 12}
    info = lambda isin: {"isin": isin, "name": "Sezzle Inc", "instrumentType": "STOCK", "tradingViewSymbol": "NASDAQ:SEZL"}  # noqa: E731
    status, found = _resolve([other, {"id": IG_ID}], {other["id"]: info("US0000000000"), IG_ID: info(ISIN)})
    assert status == "found" and found["id"] == IG_ID and found["chart_symbol"] == "NASDAQ:SEZL"
    assert _resolve([other], {other["id"]: info("US0000000000")}) == ("ambiguous", None)  # a result, but another ISIN: never attached
    assert _resolve([], {}) == ("not_found", None)
