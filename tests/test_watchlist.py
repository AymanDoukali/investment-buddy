import pandas as pd
import pytest
from test_screening import stock

from investment_buddy import db, screener, watchlist


def test_watchlist_keys_by_isin_and_shows_the_latest_capture(tmp_path):
    conn = db.connect(tmp_path / "t.db")
    assert watchlist.add(conn, " us8168511090 ", "NASDAQ:SEZL", "Sezzle", "screening:default")
    assert not watchlist.add(conn, "US8168511090")  # already there: nothing is overwritten
    for bad in ("SEZL", "US816851109", ""):
        with pytest.raises(ValueError):
            watchlist.add(conn, bad)
    with pytest.raises(ValueError):
        watchlist.set_ig_id(conn, "US8168511090", "not-an-id")
    watchlist.set_ig_id(conn, "US8168511090", "982E8D20-bbef-4156-86ab-2ae3979ad2a2")
    row = {**stock("NASDAQ:SEZL", close=100), "isin": "US8168511090", "currency": "USD", "change": 1.5}
    screener.store(conn, pd.DataFrame([row, {**stock("NYSE:X"), "isin": "US0000000000"}]), {}, "2026-11-25T10:00:00+00:00")
    item = watchlist.view(conn)["items"][0]
    assert item["ig_instrument_id"] == "982e8d20-bbef-4156-86ab-2ae3979ad2a2" and item["in_capture"]
    assert item["tv"]["close"] == 100 and item["tv"]["change"] == 1.5 and item["tv"]["Perf.YTD"] is None  # a missing figure is None, never nan
    watchlist.remove(conn, "US8168511090")
    assert watchlist.view(conn)["items"] == []


def test_database_of_schema_9_is_upgraded_with_its_bars_kept(tmp_path):
    path = tmp_path / "old.db"
    conn = db.connect(path)
    conn.execute("INSERT INTO price_fetch (instrument_id, symbol, captured_at_utc, bar_count, first_bar_date, last_bar_date, source_file, source_sha256) "
                 "VALUES ('i', 'X:Y', '2026-01-01T00:00:00+00:00', 1, '2025-12-31', '2025-12-31', 'f', 'h')")
    conn.execute("INSERT INTO price_bar VALUES ('i', '2025-12-31', '1', '2', '0.5', '1.5', '10', 1)")
    conn.execute("ALTER TABLE price_bar RENAME TO benchmark_bar")
    conn.execute("ALTER TABLE price_fetch RENAME TO benchmark_fetch")
    conn.execute("DROP TABLE watchlist_item")
    conn.execute("PRAGMA user_version = 9")
    conn.commit()
    conn.close()
    conn = db.connect(path)
    assert conn.execute("SELECT close FROM price_bar").fetchone()[0] == "1.5"
    assert conn.execute("SELECT COUNT(*) FROM watchlist_item").fetchone()[0] == 0
    assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
