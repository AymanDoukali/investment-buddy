import json
from pathlib import Path

from investment_buddy import benchmark, db

SAMPLE = Path(__file__).parent / "fixtures" / "benchmark_frames_sample.jsonl"  # real frames of the chart (VWCE), a few days only


def _lines():
    return [json.loads(raw) for raw in SAMPLE.read_text(encoding="utf-8").splitlines()]


def test_daily_bars_are_read_from_the_real_frames_and_rounded_to_the_price_step():
    parsed = benchmark.parse_frames(_lines())
    assert parsed["symbol"] == "TRADEGATE:VWCE" and parsed["decimals"] == 3 and not parsed["problems"]
    assert len(parsed["bars"]) == 15
    # float32 noise (e.g. 68.059998) never reaches the database
    assert benchmark._price(68.059998, 3) == "68.060"


def test_only_daily_series_are_accepted():
    day = 24 * 3600
    assert benchmark._is_daily([0, day, 2 * day, 5 * day, 6 * day])  # a weekend is a longer gap
    assert not benchmark._is_daily([0, 900, 1800, 2700])  # 15 minutes
    assert not benchmark._is_daily([0, 7 * day, 14 * day, 21 * day])  # weekly


def test_import_stores_closed_days_once(tmp_path, monkeypatch):
    frames = tmp_path / "frames"
    frames.mkdir()
    lines = _lines()
    for line in lines:
        line["at_utc"] = "2026-06-30T10:00:00+00:00"  # captured after the sample's days: all of them are closed
    (frames / "run.jsonl").write_text("".join(json.dumps(x) + "\n" for x in lines), encoding="utf-8")
    monkeypatch.setattr(benchmark, "FRAMES_DIR", frames)
    conn = db.connect(tmp_path / "t.db")
    assert benchmark.import_frames(conn)["bars_new"] == 15
    assert benchmark.import_frames(conn) == {"fetches_new": 0, "bars_new": 0, "problems": []}  # same file: nothing again
    assert conn.execute("SELECT COUNT(*) FROM benchmark_bar").fetchone()[0] == 15
