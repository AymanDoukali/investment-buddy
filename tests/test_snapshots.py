import json
import re
import sqlite3
from decimal import Decimal

import pytest
from pydantic import ValidationError

from conftest import ASSETS_PATH, FIXTURES, HISTORY_PATH, drop_capture, write_capture
from investment_buddy import db
from investment_buddy.models import AssetsPage
from investment_buddy.parsing import parse_captures


def test_full_precision_survives_to_the_database(snapshots_dir, tmp_path):
    conn = db.connect(tmp_path / "t.db")
    assert db.import_captures(conn)["imported"] == 1
    stored = {p["quantity"] for p in db.latest_snapshot(conn)["positions"]}
    raw = {t for name in ("assets_page_0.json", "assets_page_1.json")
           for t in re.findall(r'"size": ([0-9.]+)', (FIXTURES / name).read_text("utf-8"))}
    assert stored == raw  # same text, nothing rounded
    assert any(len(q.split(".")[-1]) == 10 for q in stored)  # the 10-decimal case is really covered
    assert conn.execute("SELECT isin FROM instrument WHERE isin IS NOT NULL").fetchone()[0].startswith("ZZ")


def test_incomplete_page_set_is_rejected_and_reported(snapshots_dir):
    drop_capture(snapshots_dir, "p1.json")
    parsed = parse_captures()
    assert parsed.snapshots == [] and any("incomplete" in p for p in parsed.problems)


def test_cash_is_the_paired_history_value_minus_the_positions(snapshots_dir, tmp_path):
    conn = db.connect(tmp_path / "t.db")
    db.import_captures(conn)
    snap = db.latest_snapshot(conn)["snapshot"]
    assert db.cash(snap) == Decimal("100.00")  # the fixture history is built for exactly this
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", snap["total_value_date"])


def test_history_outside_the_pairing_window_gives_no_cash(snapshots_dir, tmp_path):
    drop_capture(snapshots_dir, "h.json")
    write_capture(snapshots_dir / "2026-01-01", "h_late.json", (FIXTURES / "value_history.json").read_bytes(),
                  HISTORY_PATH, "10:05:00")  # 5 minutes after page 0
    conn = db.connect(tmp_path / "t.db")
    db.import_captures(conn)
    assert db.cash(db.latest_snapshot(conn)["snapshot"]) is None


def test_a_v1_database_is_migrated_and_its_missing_total_is_filled(snapshots_dir, tmp_path):
    path = tmp_path / "old.db"
    old = sqlite3.connect(path)  # build a v1 database: the v2 schema without the two new columns
    old.executescript(db.SCHEMA.replace(",\n  total_value TEXT,\n  total_value_date TEXT", ""))
    old.execute("PRAGMA user_version = 1")
    old.close()
    drop_capture(snapshots_dir, "h.json")
    conn = db.connect(path)  # migrates to v2
    db.import_captures(conn)  # snapshot stored without any total
    assert db.cash(db.latest_snapshot(conn)["snapshot"]) is None
    write_capture(snapshots_dir / "2026-01-01", "h2.json", (FIXTURES / "value_history.json").read_bytes(), HISTORY_PATH, "10:00:01.8")
    db.import_captures(conn)  # same snapshot, history now available: the unknown total is filled
    assert db.cash(db.latest_snapshot(conn)["snapshot"]) == Decimal("100.00")
    assert conn.execute("SELECT COUNT(*) FROM snapshot").fetchone()[0] == 1


def test_importing_twice_creates_one_snapshot(snapshots_dir, tmp_path):
    conn = db.connect(tmp_path / "t.db")
    db.import_captures(conn)
    again = db.import_captures(conn)
    assert again["imported"] == 0 and again["already_present"] == 1
    assert conn.execute("SELECT COUNT(*) FROM snapshot").fetchone()[0] == 1


def test_same_payload_captured_at_another_time_is_another_snapshot(snapshots_dir, tmp_path):
    day = snapshots_dir / "2026-01-01"
    write_capture(day, "p0_later.json", (FIXTURES / "assets_page_0.json").read_bytes(), ASSETS_PATH, "10:10:00")
    write_capture(day, "p1_later.json", (FIXTURES / "assets_page_1.json").read_bytes(), ASSETS_PATH, "10:10:02")
    conn = db.connect(tmp_path / "t.db")
    assert db.import_captures(conn)["imported"] == 2  # identical bytes, two capture instants
    assert db.import_captures(conn)["imported"] == 0  # replaying the same captures adds nothing


def test_foreign_currency_is_refused():
    page = json.loads((FIXTURES / "assets_page_0.json").read_text("utf-8"), parse_float=Decimal)
    page["assets"][0]["bookCost"]["currencyIsoCode"] = "USD"
    with pytest.raises(ValidationError):
        AssetsPage.model_validate(page)
