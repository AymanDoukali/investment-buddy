import json
import re
import sqlite3
from decimal import Decimal

import pytest
from pydantic import ValidationError

from conftest import ASSETS_PATH, FIXTURES, HISTORY_PATH, TRANSACTIONS_PATH, TRANSACTIONS_URL, drop_capture, write_capture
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


def _replace_pages(base, page0, page1):
    """Replace both positions pages by modified ones, keeping capture order (page 0 before page 1)."""
    drop_capture(base, "p0.json")
    drop_capture(base, "p1.json")
    day = base / "2026-01-01"
    write_capture(day, "p0x.json", json.dumps(page0, default=str).encode(), ASSETS_PATH, "10:00:01")
    write_capture(day, "p1x.json", json.dumps(page1, default=str).encode(), ASSETS_PATH, "10:00:03")


@pytest.mark.parametrize("factor, snapshots", [("1.0001", 1), ("1.01", 0)])
def test_live_price_drift_is_tolerated_up_to_a_limit(snapshots_dir, factor, snapshots):
    page = lambda n: json.loads((FIXTURES / f"assets_page_{n}.json").read_text("utf-8"), parse_float=Decimal)  # noqa: E731
    page0 = page(0)
    page0["summary"]["currentValue"]["amount"] *= Decimal(factor)  # prices moved between the two requests
    _replace_pages(snapshots_dir, page0, page(1))
    parsed = parse_captures()
    assert len(parsed.snapshots) == snapshots
    assert snapshots == 1 or any("differs from the summary" in p for p in parsed.problems)


def test_a_position_listed_on_two_pages_is_rejected(snapshots_dir):
    page = lambda n: json.loads((FIXTURES / f"assets_page_{n}.json").read_text("utf-8"), parse_float=Decimal)  # noqa: E731
    page0, page1 = page(0), page(1)
    page1["assets"] = [page0["assets"][0]]  # the list shifted between the two requests: same count, one position twice
    _replace_pages(snapshots_dir, page0, page1)
    parsed = parse_captures()
    assert parsed.snapshots == [] and any("two pages" in p for p in parsed.problems)


def test_a_run_is_not_blamed_for_older_problems(snapshots_dir, tmp_path):
    drop_capture(snapshots_dir, "p1.json")  # an old failed capture: page 0 alone
    conn = db.connect(tmp_path / "t.db")
    result = db.import_captures(conn, since="2026-01-01T10:00:02+00:00")  # the run started after that capture
    assert result["problems"] and result["new_problems"] == []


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
    assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
    conn.execute("SELECT COUNT(*) FROM ledger_role")  # every migration step ran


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


def _fixture_ledger():
    return json.loads((FIXTURES / "transactions.json").read_text("utf-8"), parse_float=Decimal)


def test_ledger_totals_are_exact_and_the_import_is_idempotent(snapshots_dir, tmp_path):
    conn = db.connect(tmp_path / "t.db")
    assert db.import_captures(conn)["ledger_new"] == 9
    assert db.import_captures(conn)["ledger_new"] == 0
    tx = _fixture_ledger()["transactions"]
    s = db.ledger_summary(conn)
    assert s["credits"]["total"] == sum(t["delta"]["amount"] for t in tx if t["type"] == "VIRTUAL_CASH_INCREASE")
    assert s["dividends"]["total"] == sum(t["delta"]["amount"] for t in tx if t["category"] == "DIVIDEND")
    assert (s["credits"]["count"], s["dividends"]["count"]) == (3, 4)
    assert set(s["dividends"]["by_type"]) == {"CASH_DIVIDEND", "DIVIDEND_OPTION", "CAPITAL_DISTRIBUTION"}
    assert (s["window_start"], s["window_end"]) == ("2025-08-01", "2026-11-24")


def test_credit_roles_drive_the_deposit_total(snapshots_dir, tmp_path):
    conn = db.connect(tmp_path / "t.db")
    db.import_captures(conn)
    rows = db.credits(conn)
    assert len(rows) == 3 and all(r["role"] is None for r in rows)
    assert db.ledger_summary(conn)["credits"]["by_role"]["unclassified"]["count"] == 3  # flagged until the owner decides
    db.set_role(conn, rows[0]["reference_id"], "deposit")
    db.set_role(conn, rows[1]["reference_id"], "deposit")
    db.set_role(conn, rows[1]["reference_id"], "other")  # a decision can be changed
    by_role = db.ledger_summary(conn)["credits"]["by_role"]
    assert by_role["deposit"]["total"] == Decimal(rows[0]["amount"]) and by_role["deposit"]["count"] == 1
    assert by_role["other"]["count"] == 1 and by_role["unclassified"]["count"] == 1 and "bonus" not in by_role
    dividend = conn.execute("SELECT reference_id FROM ledger_entry WHERE category = 'DIVIDEND'").fetchone()[0]
    for ref, role in ((dividend, "deposit"), (rows[2]["reference_id"], "bonus")):
        with pytest.raises(ValueError):
            db.set_role(conn, ref, role)


def test_classifying_all_the_unclassified_keeps_a_role_already_chosen(snapshots_dir, tmp_path):
    conn = db.connect(tmp_path / "t.db")
    db.import_captures(conn)
    rows = db.credits(conn)
    db.set_role(conn, rows[0]["reference_id"], "other")
    assert db.set_roles_unclassified(conn) == 2
    assert [r["role"] for r in db.credits(conn)] == ["other", "deposit", "deposit"]
    assert db.set_roles_unclassified(conn) == 0  # nothing left: a second click changes nothing


def test_a_changed_ledger_entry_is_reported_and_the_stored_one_kept(snapshots_dir, tmp_path):
    conn = db.connect(tmp_path / "t.db")
    db.import_captures(conn)
    changed = _fixture_ledger()
    changed["transactions"][0]["delta"]["amount"] += 1
    body = json.dumps(changed, default=str).encode()  # Decimal -> string is fine for the parser
    write_capture(snapshots_dir / "2026-01-01", "t2.json", body, TRANSACTIONS_PATH, "10:30:00", TRANSACTIONS_URL)
    result = db.import_captures(conn)
    assert any("differs" in p for p in result["problems"])
    kept = conn.execute("SELECT amount FROM ledger_entry WHERE reference_id = ?", (changed["transactions"][0]["referenceId"],)).fetchone()[0]
    assert Decimal(kept) == _fixture_ledger()["transactions"][0]["delta"]["amount"]


def test_a_truncated_ledger_capture_is_refused(snapshots_dir, tmp_path):
    drop_capture(snapshots_dir, "t.json")
    truncated = _fixture_ledger()
    truncated["meta"]["resultsIncomplete"] = True
    write_capture(snapshots_dir / "2026-01-01", "t3.json", json.dumps(truncated, default=str).encode(), TRANSACTIONS_PATH, "10:00:05",
                  TRANSACTIONS_URL)
    conn = db.connect(tmp_path / "t.db")
    result = db.import_captures(conn)
    assert any("incomplete" in p for p in result["problems"]) and db.ledger_summary(conn) is None


def test_foreign_currency_is_refused():
    page = json.loads((FIXTURES / "assets_page_0.json").read_text("utf-8"), parse_float=Decimal)
    page["assets"][0]["bookCost"]["currencyIsoCode"] = "USD"
    with pytest.raises(ValidationError):
        AssetsPage.model_validate(page)


def test_orders_keep_their_exact_size_and_the_import_is_idempotent(snapshots_dir, tmp_path):
    conn = db.connect(tmp_path / "t.db")
    assert db.import_captures(conn)["orders_new"] == 5
    assert db.import_captures(conn)["orders_new"] == 0
    view = db.orders_view(conn)
    sizes = {r["size"] for r in view["rows"]}
    assert "0.8324084349" in sizes and "3" in sizes  # ten decimals and an integer, as IG sends them
    limit = next(r for r in view["rows"] if r["order_type"] == "LIMIT")
    assert limit["limit_price"] == "17" and limit["unit_price"] == Decimal(17)  # derived: cash / size
    check = view["check"]
    assert check["stored"] == 5 and check["net_invested"] == check["buys"] - check["sells"]
    assert check["ledger"] == 2 and "ledger_net_invested" not in check  # counts differ: no total comparison
    assert len(db.orders_view(conn, "instrument c")["rows"]) == 1
