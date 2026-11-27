from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest

from investment_buddy import config, db, order_links, performance, weekly

FIRST = date(2026, 11, 1)
LAST = date(2026, 11, 27)  # the account has a value for this day, the ETFs for the day before


def _etf(conn, instrument_id, symbol, daily):
    fetch = conn.execute("INSERT INTO price_fetch (instrument_id, symbol, captured_at_utc, bar_count, first_bar_date, last_bar_date, source_file, source_sha256) "
                         "VALUES (?, ?, '2026-11-27T08:00:00+00:00', 26, '2026-11-01', '2026-11-26', ?, 'h')", (instrument_id, symbol, symbol)).lastrowid
    price = Decimal(100)
    for k in range(26):
        d = (FIRST + timedelta(days=k)).isoformat()
        conn.execute("INSERT INTO price_bar VALUES (?, ?, ?, ?, ?, ?, '0', ?)", (instrument_id, d, str(price), str(price), str(price), str(price), fetch))
        price *= 1 + Decimal(daily)


@pytest.fixture
def account(tmp_path, monkeypatch):
    monkeypatch.setattr(config.get().benchmark, "instrument_ids", ["e1", "e2"])
    monkeypatch.setattr(config.get().order_links, "legacy_before", date(2026, 11, 10))
    conn = db.connect(tmp_path / "t.db")
    value = Decimal(1000)  # +1 % a day, and 100 euros deposited on the 10th (which is in that day's value)
    for k in range(27):
        d = FIRST + timedelta(days=k)
        value = value * Decimal("1.01") + (100 if d == date(2026, 11, 10) else 0) if k else value
        conn.execute("INSERT INTO value_history_point VALUES (?, ?, '2026-11-27T08:00:00+00:00', 'f', 's')", (d.isoformat(), str(value)))
    _etf(conn, "e1", "TRADEGATE:WORLD", "0.005")
    _etf(conn, "e2", "TRADEGATE:SP500", "0.012")
    conn.commit()
    credits = [{"reference_id": "c0", "booking_at_utc": "2026-11-01T00:30:00+00:00", "amount": "1000", "role": "deposit"},
               {"reference_id": "c1", "booking_at_utc": "2026-11-10T12:00:00+00:00", "amount": "100", "role": "deposit"}]
    monkeypatch.setattr(db, "credits", lambda c: credits)
    return conn


def test_the_return_of_the_account_is_set_against_each_etf_over_the_same_days_and_matches_the_performance_page(account):
    w = weekly.review(account, LAST)["windows"]
    assert [x["days"] for x in w] == [7, 25]  # the 30-day window is cut by the first point of the history: it is the whole history, shown once
    week = w[0]
    assert (week["from"], week["to"]) == (date(2026, 11, 19), date(2026, 11, 26)) and week["short"]  # up to the last day the ETFs have a price
    assert week["mine"] == pytest.approx(1.01 ** 7 - 1)
    world, sp = week["etfs"]
    assert world["ret"] == pytest.approx(1.005 ** 7 - 1) and world["diff"] == pytest.approx((1.01 ** 7 - 1.005 ** 7) * 100)
    assert sp["diff"] < 0  # the S&P 500 did better than the account that week
    start = w[-1]
    assert start["from"] == FIRST and start["mine"] == pytest.approx(performance.performance_data(account)["ref"]["twr"])  # the same figure as the Performance page


def test_the_orders_of_the_week_say_what_became_of_each_and_the_decisions_are_counted(account):
    def order(oid, at, side, amount):
        account.execute("INSERT INTO executed_order VALUES (?, ?, 'i0', 'Alpha', ?, 'MARKET', '1', ?, NULL, 'f', 's')", (oid, at, side, amount))
    order("old", "2026-11-12T09:00:00Z", "BUY", "999")  # before the week
    order("dec", "2026-11-24T09:00:00Z", "BUY", "300")
    order("own", "2026-11-25T09:00:00Z", "SELL", "-100")
    order("todo", "2026-11-26T09:00:00Z", "BUY", "50")
    with account:
        e = order_links.open_execution(account, "answer", 1, "US1", "Alpha", {"kind": "buy", "amount": Decimal(300)})
        account.execute("UPDATE execution SET opened_at_utc = '2026-11-23T08:00:00+00:00' WHERE execution_id = ?", (e,))
    with account:
        order_links.link(account, "dec", {e: Decimal(300)})
        order_links.link(account, "own", {None: Decimal(100)})
    account.execute("PRAGMA foreign_keys = OFF")  # the decisions are counted, not followed up to their answers
    account.execute("INSERT INTO decision (answer_id, choice, note, decided_at_utc) VALUES (1, 'done', '', '2026-11-23T08:00:00+00:00')")
    account.execute("INSERT INTO decision (answer_id, choice, note, decided_at_utc) VALUES (2, 'disagree', '', '2026-11-05T08:00:00+00:00')")  # before the week
    account.commit()
    r = weekly.review(account, LAST)
    assert [(o["name"], o["side"], o["state"]) for o in r["orders"]["rows"]] == [("Alpha", "BUY", "to_link"), ("Alpha", "SELL", "own"), ("Alpha", "BUY", "decision")]
    assert (r["orders"]["bought"], r["orders"]["sold"], r["orders"]["to_link"]) == (350, 100, 1)
    assert r["decisions"] == {"counts": {"done": 1, "not_done": 0, "disagree": 0}, "open": 1}
    assert r["reminders"]["weekly_due"] and r["reminders"]["weekly_age"] is None


def test_without_a_value_history_there_is_nothing_to_show(tmp_path):
    assert weekly.review(db.connect(tmp_path / "t.db"), LAST) is None
