from datetime import date, datetime, timezone

import pandas as pd
from test_order_links import _follow, _order
from test_portfolio_review import HELD
from test_research import AT, _answer, _stored
from test_screening import stock
from test_sizing import ISIN, _account

from investment_buddy import briefing, db, screener, watchlist

DAY = date(2026, 11, 26)


def _ts(d):
    return datetime(d.year, d.month, d.day, tzinfo=timezone.utc).timestamp()


def test_the_briefing_lists_the_broken_rules_the_moves_and_the_results_of_the_week_and_nothing_else(tmp_path):
    conn = _account(tmp_path, HELD)  # AAA 30 % of the account, Tech (AAA and BBB) 34 %: over the caps; DDD 1 %
    sid = conn.execute("INSERT INTO snapshot (captured_at_utc, currency, positions_value, total_pnl_amount, total_pnl_ratio, position_count, source_digest, sources, "
                       "total_value) VALUES ('2026-11-24T10:00:00+00:00', 'EUR', '3500', '0', '0', 3, 'd0', '[]', '10000')").lastrowid
    for i, last in enumerate(("0.8", "1", "1")):  # the day before: AAA was 20 % lower (+25 % since), the others did not move
        conn.execute("INSERT INTO position VALUES (?, ?, '1', ?, '1', '1', '1', '0', '0', ?)", (sid, f"i{i}", last, AT))
    rows = [{**stock(f"NASDAQ:{s}"), "name": s, "isin": ISIN[s], "sector": "Health" if s == "DDD" else "Tech"} for s in ISIN]
    rows[0]["earnings_release_next_date"] = _ts(date(2026, 11, 29))  # AAA, held: in the week
    rows[1]["earnings_release_next_date"] = _ts(date(2026, 12, 20))  # BBB, held: later
    rows[2]["earnings_release_next_date"] = _ts(date(2026, 11, 28))  # CCC, followed: in the week
    screener.store(conn, pd.DataFrame(rows), {}, "2026-11-25T12:00:00+00:00")
    watchlist.add(conn, ISIN["CCC"], "NASDAQ:CCC", "CCC", "manual")
    conn.commit()
    b = briefing.today(conn, DAY)
    assert [r["name"] for r in b["rules"]] == ["AAA", "BBB"] and "over the cap of a stock" in b["rules"][0]["flags"] and "sector over its cap" in b["rules"][1]["flags"]
    assert [(m["name"], round(m["change"])) for m in b["moves"]["rows"]] == [("AAA", 25)] and b["moves"]["since"] == "2026-11-24 10:00"
    assert [(i["name"], i["held"]) for i in b["week"]["rows"]] == [("CCC", False), ("AAA", True)]  # by date; BBB is too far
    assert not b["data"] and not b["calm"] and not b["chances"]
    assert briefing.today(conn, date(2026, 12, 1))["data"] == [{"days": 6}]  # the snapshot of 11-25 is old by then


def test_a_quiet_account_is_calm_and_the_orders_and_decisions_waiting_for_the_owner_are_listed(tmp_path):
    conn = _account(tmp_path, {"DDD": "100"}, total="10000")  # 1 %: no cap broken; one snapshot: nothing to compare with
    b = briefing.today(conn, date(2026, 11, 25))
    assert b["calm"] and b["moves"]["rows"] == [] and b["week"]["rows"] == []
    _follow(conn, 1, "DDD", "1000", at="2026-10-01T08:00:00+00:00")  # followed for more than 30 days, from no stored pack
    _order(conn, "o1", "2026-11-27T09:00:00Z", "BUY", "100")  # after the cut-off day, not linked
    b = briefing.today(conn, date(2026, 11, 25))
    assert b["todo"]["orders"] == 1 and [s["name"] for s in b["todo"]["stale"]] == ["DDD"] and not b["calm"]
    assert briefing.today(db.connect(tmp_path / "empty.db")) is None


def test_a_followed_stock_is_a_chance_when_it_is_back_under_the_price_its_analysis_would_pay(tmp_path):
    conn, pack, obj = _stored(tmp_path)  # AAA is followed (found on IG, closes at 50) and not held
    conn.execute("INSERT INTO instrument VALUES ('i9', 'BBB', 'BBB', ?, 'SHARES', NULL)", (ISIN["BBB"],))
    sid = conn.execute("INSERT INTO snapshot (captured_at_utc, currency, positions_value, total_pnl_amount, total_pnl_ratio, position_count, source_digest, sources, "
                       "total_value) VALUES (?, 'EUR', '500', '0', '0', 1, 'd', '[]', '10000')", (AT,)).lastrowid
    conn.execute("INSERT INTO position VALUES (?, 'i9', '1', '1', '1', '1', '500', '0', '0', ?)", (sid, AT))
    conn.commit()
    d = obj["result"]["decision"]
    d["action"], d["conviction"], d["max_buy_price"] = "WATCH", "medium", 60
    for s, price in zip(obj["result"]["forecast"]["scenarios"], (40, 62, 80)):
        s["price"] = price
    for s, p in zip(obj["result"]["forecast"]["scenarios"], (0.25, 0.5, 0.25)):
        s["p"] = p
    assert _answer(conn, pack, obj)["valid"]
    chance = briefing.today(conn)["chances"]
    assert [(c["name"], c["close"], c["max"]) for c in chance] == [("Alpha", 50.0, 60.0)]
    d["max_buy_price"] = 45  # a later answer wants less than the close: no chance
    assert _answer(conn, pack, obj)["valid"] and briefing.today(conn)["chances"] == []
