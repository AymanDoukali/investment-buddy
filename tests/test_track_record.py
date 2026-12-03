from datetime import datetime, timezone

import pytest
from test_research import _answer, _stored

from investment_buddy import config, research_answer, track_record


def _bars(conn, instrument_id, closes: dict[str, float]):
    fetch = conn.execute("INSERT INTO price_fetch (instrument_id, symbol, captured_at_utc, bar_count, first_bar_date, last_bar_date, source_file, source_sha256) "
                         "VALUES (?, 'X', '2026-12-31T10:00:00+00:00', 1, '2026-01-01', '2026-12-31', ?, 'h')", (instrument_id, f"f{min(closes)}")).lastrowid
    for day, c in closes.items():
        conn.execute("INSERT OR IGNORE INTO price_bar VALUES (?, ?, ?, ?, ?, ?, '0', ?)", (instrument_id, day, c, c, c, c, fetch))
    conn.commit()


def test_an_advice_is_judged_against_the_world_etf_only_with_ig_prices_and_enough_days(tmp_path):
    conn, pack, obj = _stored(tmp_path)  # IG close 50 on 2026-11-24, in euros
    obj["result"]["decision"].update(action="BUY", max_buy_price=150.0, conviction="high")
    obj["result"]["forecast"].update(p_beat_benchmark=0.7)
    for s, price in zip(obj["result"]["forecast"]["scenarios"], (45, 80, 100)):
        s["price"] = price
    _answer(conn, pack, obj)
    world = config.get().benchmark.instrument_ids[0]
    _bars(conn, world, {"2026-11-24": 100.0, "2026-12-31": 102.0})
    assert track_record.evaluate(conn, pack["pack_id"])["verdict"] == "no price"  # no IG bar after the advice: nothing newer to compare with
    _bars(conn, "ig-aaa", {"2026-12-01": 55.0})  # 7 days later
    assert track_record.evaluate(conn, pack["pack_id"])["verdict"] == "too early"
    _bars(conn, "ig-aaa", {"2026-12-31": 60.0})
    r = track_record.evaluate(conn, pack["pack_id"])
    assert (r["stock"], r["world"], r["gap"]) == pytest.approx((20.0, 2.0, 18.0)) and (r["days"], r["verdict"]) == (37, "right")
    assert track_record.summary([r]) == {"judged": 1, "right": 1, "enough": False}
    research_answer.record_decision(conn, 1, "done", "")
    assert track_record.evaluate(conn, pack["pack_id"])["done"]
    obj["result"]["decision"]["action"] = "WATCH"  # the same model asked again: the first answer stays the advice
    _answer(conn, pack, obj)
    assert track_record.evaluate(conn, pack["pack_id"])["verdict"] == "right"


def test_the_list_shows_the_latest_ig_bar_and_a_run_is_planned_only_for_a_stock_whose_prices_are_not_fresh(tmp_path):
    conn, pack, obj = _stored(tmp_path)
    _answer(conn, pack, obj)
    assert track_record.packs(conn) == [{"pack_id": pack["pack_id"], "ticker": "NASDAQ:AAA", "name": "Alpha Inc.", "date": "2026-11-25", "answers": 1, "last_bar": "2026-11-24"}]
    plan = track_record.refresh_plan(conn, pack["pack_id"])  # the bars were fetched on 2026-11-25, not today
    assert plan["instrument_id"] == "ig-aaa" and plan["row"] == {"isin": "US0000000001", "ticker": "NASDAQ:AAA"} and plan["name"] == "Alpha"
    conn.execute("UPDATE price_fetch SET captured_at_utc = ? WHERE instrument_id = 'ig-aaa'", (datetime.now(timezone.utc).isoformat(),))
    assert track_record.refresh_plan(conn, pack["pack_id"]) is None  # fetched today: nothing to run
    conn.execute("DELETE FROM watchlist_item")
    with pytest.raises(ValueError):
        track_record.refresh_plan(conn, pack["pack_id"])  # IG never priced this stock
