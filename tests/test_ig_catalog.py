import json

import pandas as pd
import pytest
from test_screening import NOW, profile, stock

from investment_buddy import db, ig_catalog, screener, screening
from investment_buddy.web import explain


def item(i, name, code):
    return {"id": f"id-{i}", "name": name, "tickerCode": code, "sectors": ["Finance"], "countries": ["France"], "dividendTreatment": "ACCUMULATING",
            "logoURL": "https://example/signed?sig=x"}


def tv(code, description):
    return {**stock(f"X:{code}"), "name": code, "description": description}


def test_stocks_are_matched_by_code_and_a_compatible_name(tmp_path):
    conn = db.connect(tmp_path / "t.db")
    # code and name pairs as IG and TradingView write them (observed 2026-11-25 on the owner's instruments)
    ig_catalog.store(conn, "STOCK", [item(1, "NVIDIA Corp", "NVDA"), item(2, "Eni SpA", "ENI"), item(3, "Western Digital Corp", "WDC"),
                                     item(4, "Alphabet Inc", "GOOGL"), item(5, "Carrefour SA", "CA")], "2026-11-25T10:00:00+00:00", 200)
    df = pd.DataFrame([tv("NVDA", "NVIDIA Corporation"), tv("ENI", "Eni S.p.A."), tv("WDC", "Western Digital Corporation"),
                       tv("GOOGL", "Alphabet Inc. Class A"), tv("CA", "Canadian Apartment Properties"), tv("ZZZ", "Not at IG Inc.")])
    assert list(ig_catalog.mark(conn, df)["in_ig"]) == [True, True, True, True, False, False]  # same code, other company: not a match
    assert list(ig_catalog.mark(conn, df.head(0))["in_ig"]) == []


def test_an_instrument_without_code_or_name_is_ignored_not_stored(tmp_path):
    conn = db.connect(tmp_path / "t.db")  # IG's real answer had a null tickerCode (2026-11-25): the first capture crashed on it
    usable, ignored = ig_catalog.split_usable([item(1, "Alpha Inc", None), item(2, "Beta Inc", "BBB"), item(3, None, "CCC"), item(4, "Delta Inc", " ")])
    assert [i["id"] for i in usable] == ["id-2"] and [i["id"] for i in ignored] == ["id-1", "id-3", "id-4"]
    ig_catalog.store(conn, "STOCK", usable, "2026-11-25T10:00:00+00:00", 200)
    assert conn.execute("SELECT COUNT(*) FROM ig_catalog_item").fetchone()[0] == 1


def test_without_a_catalogue_in_ig_is_unknown_and_the_filter_rejects_nothing(tmp_path):
    conn = db.connect(tmp_path / "t.db")
    df = pd.DataFrame([tv("AAA", "Alpha Inc"), tv("BBB", "Beta Inc")])
    assert ig_catalog.mark(conn, df)["in_ig"].isna().all()
    p = profile().model_copy(update={"only_in_ig": True})
    assert (screening.evaluate(ig_catalog.mark(conn, df), p, NOW)["status"] == "ranked").all()
    ig_catalog.store(conn, "STOCK", [item(1, "Alpha Inc", "AAA")], "2026-11-25T10:00:00+00:00", 200)
    res = screening.evaluate(ig_catalog.mark(conn, df), p, NOW).set_index("name")
    assert res.loc["AAA", "status"] == "ranked" and res.loc["AAA", "in_ig"]
    assert res.loc["BBB", "status"] == "rejected" and res.loc["BBB", "reasons"] == "not on IG"
    assert explain.reason("not on IG")
    off = screening.evaluate(ig_catalog.mark(conn, df), profile(), NOW)  # the filter is a choice of the profile
    assert (off["status"] == "ranked").all() and set(off["in_ig"]) == {True, False}


def test_a_stored_capture_carries_the_column_and_logos_are_not_kept(tmp_path):
    conn = db.connect(tmp_path / "t.db")
    ig_catalog.store(conn, "STOCK", [item(1, "Alpha Inc", "AAA")], "2026-11-25T10:00:00+00:00", 200)
    assert "logo" not in " ".join(r[0] for r in conn.execute("SELECT sql FROM sqlite_master WHERE name = 'ig_catalog_item'"))
    screener.store(conn, pd.DataFrame([tv("AAA", "Alpha Inc"), tv("BBB", "Beta Inc")]), {}, "2026-11-25T11:00:00+00:00")
    _, loaded = screener.latest_run(conn)
    assert dict(zip(loaded["name"], loaded["in_ig"])) == {"AAA": True, "BBB": False}
    assert ig_catalog.view(conn)[1]["rows"] == 1 and ig_catalog.view(conn)[0]["at"] is None  # ETF never captured, STOCK once


class Answer:
    def __init__(self, status, data):
        self.status, self._data = status, data

    def body(self):
        return json.dumps(self._data).encode()


class Ctx:
    """The browser's request client with IG's answers prepared: pages of a list of instruments."""
    def __init__(self, pages, status=200):
        self.pages, self.status, self.asked = pages, status, []
        self.request = self

    def post(self, url, headers, data):
        page = json.loads(data)["pageNumber"]
        self.asked.append(page)
        return Answer(self.status, self.pages[page])


def page(n, total, items, pages_total, count=None):
    return {"meta": {"pageNumber": n, "pageSize": 2, "totalPages": pages_total, "totalResults": total}, "instruments": items,
            "filters": {"instrumentType": [{"value": "ETF", "count": total if count is None else count}]}}


def test_a_capture_is_refused_when_the_count_of_ig_is_not_reached(monkeypatch):
    monkeypatch.setattr(ig_catalog._cfg, "pause_seconds", 0)
    a, b, c = (item(i, f"N{i}", f"C{i}") for i in range(3))
    ctx = Ctx([page(0, 3, [a, b], 2), page(1, 3, [c], 2)])
    items, _ = ig_catalog.capture_type(ctx, "u", {}, "ETF")
    assert [i["id"] for i in items] == ["id-0", "id-1", "id-2"] and ctx.asked == [0, 1]
    with pytest.raises(RuntimeError, match="refused"):  # the second page repeats an instrument: 2 distinct of 3
        ig_catalog.capture_type(Ctx([page(0, 3, [a, b], 2), page(1, 3, [b], 2)]), "u", {}, "ETF")
    with pytest.raises(RuntimeError, match="filter counts"):
        ig_catalog.capture_type(Ctx([page(0, 3, [a, b], 1, count=5)]), "u", {}, "ETF")
    with pytest.raises(RuntimeError, match="answered 500"):  # no retry: the first failure stops the capture
        ctx500 = Ctx([None], status=500)
        ig_catalog.capture_type(ctx500, "u", {}, "ETF")
    assert ctx500.asked == [0]


def test_a_stock_without_a_description_is_not_in_ig_and_does_not_break_the_marking(tmp_path):
    conn = db.connect(tmp_path / "t.db")
    ig_catalog.store(conn, "STOCK", [item(1, "NVIDIA Corp", "NVDA")], "2026-11-25T10:00:00+00:00", 200)
    df = pd.DataFrame([tv("NVDA", "NVIDIA Corporation"), tv("NVDA", None)])  # a description missing from a capture is NaN
    assert list(ig_catalog.mark(conn, df)["in_ig"]) == [True, False]


def test_keep_what_ig_offers_plus_the_isins_held_one_row_per_isin(tmp_path):
    conn = db.connect(tmp_path / "t.db")
    ig_catalog.store(conn, "ETF", [item(1, "Vanguard FTSE All-World High Dividend Yield UCITS ETF USD", "VHYL"), item(2, "Amundi Prime All Country World UCITS ETF", "WEBN")],
                     "2026-11-27T10:00:00+00:00", 200)
    conn.execute("INSERT INTO instrument (instrument_id, name, ticker_code, isin) VALUES ('i1', 'Alphabet Inc', 'GOOGL', 'US02079K1079')")
    conn.commit()
    row = lambda ticker, name, desc, isin, primary: {"ticker": ticker, "name": name, "description": desc, "isin": isin, "is_primary": primary}  # noqa: E731
    df = pd.DataFrame([row("EURONEXT:VHYL", "VHYL", "Vanguard FTSE All-World High Dividend Yield UCITS ETF USD", "IE00B8GKDB10", False),
                       row("LSE:VHYL", "VHYL", "Vanguard FTSE All-World High Dividend Yield UCITS ETF USD", "IE00B8GKDB10", False),  # same ISIN: one row
                       row("XETR:WEBN", "WEBN", "Amundi Prime All Country World UCITS ETF Accum- USD", "IE0003XJA0J9", False),
                       row("XETR:WEBQ", "WEBQ", "Amundi Prime All Country World UCITS ETF Accum- USD", "IE0003XJA0J9", True),  # primary, but not IG's code: the code of IG wins
                       row("XETR:ZZZ", "ZZZ", "Not at IG", "IE0000000001", True),  # not in the catalogue, not held: dropped
                       row("NASDAQ:GOOG", "GOOG", "Alphabet Inc.", "US02079K1079", False)])  # a held ISIN under a code IG does not show: kept
    kept = ig_catalog.keep(conn, df, "ETF")
    assert sorted(kept["ticker"]) == ["EURONEXT:VHYL", "NASDAQ:GOOG", "XETR:WEBN"]
