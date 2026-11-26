import hashlib
import json
from pathlib import Path

import pytest

from investment_buddy import captures

FIXTURES = Path(__file__).parent / "fixtures"
ACCOUNT = "/eu-investments-api-gateway/accounts/ACC"
ASSETS_PATH = f"{ACCOUNT}/assets"
HISTORY_PATH = f"{ACCOUNT}/value/history"
ORDERS_PATH = f"{ACCOUNT}/orders/history"


TRANSACTIONS_PATH = f"{ACCOUNT}/transactions"
TRANSACTIONS_URL = "https://api.ig.com" + TRANSACTIONS_PATH + "?startDate=2025-08-01T00:00:00.000Z&endDate=2026-11-24T23:59:59.999Z"


def write_capture(day_dir: Path, name: str, body: bytes, path: str, at: str, url: str = "") -> None:
    """Store a capture and index it; `at` is the time of day, e.g. '10:00:01.5'."""
    (day_dir / name).write_bytes(body)
    entry = {"file": name, "captured_at_utc": f"2026-01-01T{at}+00:00", "host": "api.ig.com", "path": path, "url": url,
             "status": 200, "sha256": hashlib.sha256(body).hexdigest(), "redacted": False}
    with (day_dir / "index.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry) + "\n")


@pytest.fixture
def snapshots_dir(tmp_path, monkeypatch):
    """A captures folder holding the anonymized fixtures: the 2 positions pages, the value history requested
    half a second after page 0 (as the platform does), then the details of one instrument."""
    base = tmp_path / "snapshots"
    day = base / "2026-01-01"
    day.mkdir(parents=True)
    monkeypatch.setattr(captures, "SNAPSHOTS_DIR", base)
    write_capture(day, "p0.json", (FIXTURES / "assets_page_0.json").read_bytes(), ASSETS_PATH, "10:00:01")
    write_capture(day, "h.json", (FIXTURES / "value_history.json").read_bytes(), HISTORY_PATH, "10:00:01.5")
    write_capture(day, "p1.json", (FIXTURES / "assets_page_1.json").read_bytes(), ASSETS_PATH, "10:00:03")
    details = (FIXTURES / "instrument_details.json").read_bytes()
    write_capture(day, "d.json", details, "/eu-investments-api-gateway/instruments/X/details", "10:00:04")
    write_capture(day, "t.json", (FIXTURES / "transactions.json").read_bytes(), TRANSACTIONS_PATH, "10:00:05", TRANSACTIONS_URL)
    write_capture(day, "o.json", (FIXTURES / "orders_page_0.json").read_bytes(), ORDERS_PATH, "10:00:06")
    return base


def drop_capture(base: Path, name: str) -> None:
    """Remove a capture from the index, as if it had never happened."""
    index = base / "2026-01-01" / "index.jsonl"
    lines = [line for line in index.read_text("utf-8").splitlines() if f'"{name}"' not in line]
    index.write_text("\n".join(lines) + "\n", encoding="utf-8")


@pytest.fixture(autouse=True)
def fixed_sizing_rules(monkeypatch):
    """The tests state the rules of the sizing they rely on: the owner may tune config.yaml without breaking them."""
    from decimal import Decimal

    from investment_buddy import config
    sizing = config.get().research.sizing
    for name, value in {"max_stock_weight_pct": Decimal(10), "top_stock_weight_pct": Decimal(12), "max_sector_weight_pct": Decimal(25), "min_order_eur": Decimal(10)}.items():
        monkeypatch.setattr(sizing, name, value)
    monkeypatch.setattr(sizing, "target_weight_pct", {"low": Decimal(2), "medium": Decimal("3.5"), "high": Decimal(5)})
