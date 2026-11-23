import json
import re
from decimal import Decimal

import pytest
from pydantic import ValidationError

from conftest import FIXTURES, drop_page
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
    drop_page(snapshots_dir, "p1.json")
    parsed = parse_captures()
    assert parsed.snapshots == [] and any("incomplete" in p for p in parsed.problems)


def test_importing_twice_creates_one_snapshot(snapshots_dir, tmp_path):
    conn = db.connect(tmp_path / "t.db")
    db.import_captures(conn)
    again = db.import_captures(conn)
    assert again["imported"] == 0 and again["already_present"] == 1
    assert conn.execute("SELECT COUNT(*) FROM snapshot").fetchone()[0] == 1


def test_foreign_currency_is_refused():
    page = json.loads((FIXTURES / "assets_page_0.json").read_text("utf-8"), parse_float=Decimal)
    page["assets"][0]["bookCost"]["currencyIsoCode"] = "USD"
    with pytest.raises(ValidationError):
        AssetsPage.model_validate(page)
