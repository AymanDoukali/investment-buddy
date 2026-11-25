import pandas as pd
from test_ig_catalog import item
from test_screening import stock

from investment_buddy import config, db, etf, ig_catalog, screener, screening
from investment_buddy.web import explain

EQUITY = config.get().screening.etf.filters.equity_asset_class
BOND = "b6e443a6c4a8a2e7918c5dbf3d45c796"


def listing(symbol, description, isin, aum=5e8, fee=0.2, asset_class=EQUITY, exchange="LSE"):
    return {"ticker": f"{exchange}:{symbol}", "name": symbol, "description": description, "isin": isin, "exchange": exchange, "currency": "USD",
            "aum": aum, "expense_ratio": fee, "asset_class": asset_class}


def test_etfs_are_joined_with_their_listing_then_filtered(tmp_path):
    conn = db.connect(tmp_path / "t.db")
    ig_catalog.store(conn, "ETF", [item(1, "Vanguard FTSE All-World UCITS ETF Accum USD", "VWRA"), item(2, "Big Bond UCITS ETF", "BOND"),
                                   item(3, "Tiny World UCITS ETF", "TINY"), item(4, "Dear World UCITS ETF", "DEAR"),
                                   item(5, "No Fee Data UCITS ETF", "NOFEE"), item(6, "Vanguard FTSE All-World UCITS ETF Accum USD", "VWRA.USD"),
                                   item(7, "Another Fund UCITS ETF", "CA"), item(8, "Mid World UCITS ETF", "MID")], "2026-11-25T10:00:00+00:00", 200)
    tv = pd.DataFrame([listing("VWCE", "Vanguard FTSE All-World UCITS ETF USD Accumulation", "IE00BK5BQT80", exchange="XETR"),  # same fund, other exchange and symbol
                       listing("VWRA", "Vanguard FTSE All-World UCITS ETF Accum USD", "IE00BK5BQT80", aum=9e9, fee=0.19),
                       listing("BOND", "Big Bond UCITS ETF", "IE0000000001", asset_class=BOND), listing("TINY", "Tiny World UCITS ETF", "IE0000000002", aum=5e7),
                       listing("DEAR", "Dear World UCITS ETF", "IE0000000003", fee=0.75), listing("NOFEE", "No Fee Data UCITS ETF", "IE0000000004", fee=None),
                       listing("CA", "A Canadian Real Estate Fund", "CA0000000005"), listing("MID", "Mid World UCITS ETF", "IE0000000006", aum=2e8)])
    res = etf.evaluate(ig_catalog.latest_items(conn, "ETF"), tv).set_index("code")
    assert list(res.index[:2]) == ["VWRA", "MID"] and list(res.loc[["VWRA", "MID"], "status"]) == ["kept", "kept"]  # kept first, the largest first
    assert res.loc["VWRA", "isin"] == "IE00BK5BQT80" and res.loc["VWRA", "aum"] == 9e9  # the listing that carries IG's code, not the XETR one
    assert res.loc["BOND", "reasons"] == "not an equity fund" and res.loc["TINY", "reasons"] == "AUM below the minimum"
    assert res.loc["DEAR", "reasons"] == "expense ratio above the maximum" and res.loc["NOFEE", "reasons"] == "missing expense_ratio"
    assert res.loc["VWRA.USD", "reasons"] == "not found on TradingView" and not res.loc["VWRA.USD", "matched"]  # a suffixed code is reported, not dropped
    assert res.loc["CA", "reasons"] == "not found on TradingView"  # same code, another fund: the name must agree too
    for label, _ in screening.reason_counts(res.reset_index()):
        assert explain.reason(label), label  # every reason of the page is explained


def test_an_etf_capture_is_a_run_of_its_own(tmp_path):
    conn = db.connect(tmp_path / "t.db")
    screener.store(conn, pd.DataFrame([stock("X:AAA")]), {}, "2026-11-25T10:00:00+00:00")
    screener.store(conn, pd.DataFrame([listing("VWRA", "Vanguard", "IE1")]), {}, "2026-11-25T11:00:00+00:00", "etf")
    assert list(screener.latest_run(conn)[1]["ticker"]) == ["X:AAA"] and list(screener.latest_run(conn, "etf")[1]["ticker"]) == ["LSE:VWRA"]
    assert "in_ig" not in screener.latest_run(conn, "etf")[1]  # the stock catalogue only marks stocks
    only_etf = db.connect(tmp_path / "e.db")
    screener.store(only_etf, pd.DataFrame([listing("VWRA", "Vanguard", "IE1")]), {}, "2099-01-01T00:00:00+00:00", "etf")
    assert screener.captured_today(only_etf) is False  # the once-a-day rule of the stock capture ignores an ETF capture


def test_the_migration_to_v13_marks_the_old_captures_as_stock(tmp_path):
    path = tmp_path / "old.db"
    conn = db.connect(path)
    screener.store(conn, pd.DataFrame([stock("X:AAA")]), {}, "2026-11-25T10:00:00+00:00")
    conn.execute("ALTER TABLE screener_run DROP COLUMN universe")
    conn.execute("PRAGMA user_version = 12")
    conn.commit()
    conn.close()
    conn = db.connect(path)  # migrates 12 -> 13
    assert [r[0] for r in conn.execute("SELECT universe FROM screener_run")] == ["stock"] and conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
