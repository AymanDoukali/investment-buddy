import json
from datetime import date, timezone
from decimal import Decimal

from conftest import FIXTURES, HISTORY_PATH, write_capture
from investment_buddy import db, history


def test_deposits_make_a_cumulative_step_of_the_classified_credits_only(snapshots_dir, tmp_path):
    conn = db.connect(tmp_path / "t.db")
    db.import_captures(conn)
    credits = db.credits(conn)  # 3 credits in the fixture, oldest first
    db.set_role(conn, credits[0]["reference_id"], "deposit")
    db.set_role(conn, credits[1]["reference_id"], "other")  # not a deposit: must not be counted
    db.set_role(conn, credits[2]["reference_id"], "deposit")
    deposits = history.total_value_series(conn)["deposits"]
    first, third = Decimal(credits[0]["amount"]), Decimal(credits[2]["amount"])
    assert [p["y"] for p in deposits[:2]] == [float(first), float(first + third)]
    assert history.total_value_series(conn)["unclassified_credits"] == 0


def test_missing_days_are_listed_and_the_line_breaks_there():
    stamps = ["2026-01-01T10:00:00+00:00", "2026-01-02T09:00:00+00:00", "2026-01-05T10:00:00+00:00"]
    assert history.missing_days(stamps, tz=timezone.utc) == ["2026-01-03", "2026-01-04"]
    points = [{"t": "2026-01-02 09:00:00", "y": 1.0}, {"t": "2026-01-05 10:00:00", "y": 2.0}]
    broken = history.with_gaps(points, {date(2026, 1, 2), date(2026, 1, 5)})
    assert [p["y"] for p in broken] == [1.0, None, 2.0]  # nothing is interpolated across the missing days
    consecutive = [{"t": "2026-01-02", "y": 1.0}, {"t": "2026-01-03", "y": 2.0}]
    assert history.with_gaps(consecutive, {date(2026, 1, 2), date(2026, 1, 3)}) == consecutive


def test_intraday_ranges_are_ignored_without_a_problem(snapshots_dir, tmp_path):
    hourly = {"currency": "EUR", "totalValueSnapshots": [  # ONE_DAY / ONE_WEEK: pointInTime is an epoch in seconds
        {"pointInTime": 1795431600, "value": 1000.5, "changeAmount": 0, "changeRatio": 0.0}]}
    write_capture(snapshots_dir / "2026-01-01", "h_day.json", json.dumps(hourly).encode(), HISTORY_PATH, "10:20:00",
                  "https://api.ig.com/x/value/history?timeRange=ONE_DAY")
    write_capture(snapshots_dir / "2026-01-01", "h_month.json", json.dumps(hourly).encode(), HISTORY_PATH, "10:20:30",
                  "https://api.ig.com/x/value/history?timeRange=ONE_MONTH")  # observed 2026-11-25: hourly points under a daily range name
    daily = json.loads((FIXTURES / "value_history.json").read_text("utf-8"), parse_float=Decimal)
    write_capture(snapshots_dir / "2026-01-01", "h_max.json", json.dumps(daily, default=str).encode(), HISTORY_PATH, "10:21:00",
                  "https://api.ig.com/x/value/history?timeRange=MAXIMUM")
    conn = db.connect(tmp_path / "t.db")
    result = db.import_captures(conn)
    assert result["problems"] == []  # the hourly capture is not an error
    assert result["history_new"] == 62  # the 31 days of the default capture + the 31 days of the MAXIMUM capture, nothing hourly


def test_one_price_per_snapshot_and_the_latest_history_capture_wins(snapshots_dir, tmp_path):
    day = snapshots_dir / "2026-01-01"
    later = json.loads((FIXTURES / "value_history.json").read_text("utf-8"), parse_float=Decimal)
    later["totalValueSnapshots"][-1]["value"] += 1  # IG revised the last day between two captures
    write_capture(day, "h_later.json", json.dumps(later, default=str).encode(), HISTORY_PATH, "11:00:00")
    conn = db.connect(tmp_path / "t.db")
    assert db.import_captures(conn)["history_new"] == 62  # 31 points in each of the 2 captures
    assert db.import_captures(conn)["history_new"] == 0  # replaying adds nothing
    series = history.price_series(conn)
    priced = [i for i in series["instruments"] if i["points"]]  # the fixture orders add instruments without any snapshot
    assert len(priced) == 3 and all(len(i["points"]) == 1 for i in priced) and len(series["instruments"]) == 8
    assert all(i["steps"] and i["orders"] for i in series["instruments"] if not i["points"])  # still charted: cost and quantity
    ig = history.total_value_series(conn)["ig_daily"]
    assert len(ig) == 31 and ig[-1]["y"] == float(later["totalValueSnapshots"][-1]["value"])
