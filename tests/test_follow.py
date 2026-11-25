from datetime import datetime, timezone

import pandas as pd
from test_screening import profile, stock

from investment_buddy import db, follow, screener, screening


def capture(conn, at, rows):
    return screener.store(conn, pd.DataFrame(rows), {}, at)


def test_followed_screen_keeps_its_history_and_reports_entries_exits_and_performance(tmp_path):
    conn = db.connect(tmp_path / "t.db")
    screening.save_profile(conn, "t", profile())
    screening.set_tracking(conn, "t", True)
    r1 = capture(conn, "2026-11-25T10:00:00+00:00", [
        stock("A", 3, close=10), stock("B", 2, close=20), stock("C", 1, close=30), stock("D", 0.5, close=40)])
    r2 = capture(conn, "2026-11-26T10:00:00+00:00", [
        stock("A", 0.1, close=9), stock("B", 2, close=24), stock("C", 1, close=30), stock("D", 0.5, close=40), stock("E", 4, close=5)])
    assert r1["evaluations"] == r2["evaluations"] == 1
    assert follow.changes(conn, "t", n=2) is not None
    c = follow.changes(conn, "t", n=2)
    assert [r["ticker"] for r in c["entered_top"]] == ["E"] and [r["ticker"] for r in c["left_top"]] == ["A"]
    assert c["left_top"][0]["why"] == "still ranked, rank 5" and not c["config_changed"]
    assert [r["ticker"] for r in c["entered_set"]] == ["E"] and c["left_set"] == []
    rows = follow.follow_view(conn, n=2)["screens"][0]["rows"]
    # the top 2 of the first capture: A 10 -> 9 (-10 %), B 20 -> 24 (+20 %); the latest capture has nothing after it
    assert abs(rows[0]["mean"] - 0.05) < 1e-9 and rows[0]["priced"] == 2 and rows[1]["mean"] is None


def test_a_screen_not_followed_is_not_evaluated_and_one_capture_a_day(tmp_path):
    conn = db.connect(tmp_path / "t.db")
    assert capture(conn, "2026-11-01T10:00:00+00:00", [stock("A")])["evaluations"] == 0
    assert not screener.captured_today(conn)
    capture(conn, datetime.now(timezone.utc).isoformat(), [stock("A")])
    assert screener.captured_today(conn) and screener.daily(conn) == {"skipped": "already captured today"}
