import hashlib
import json
from pathlib import Path

import pytest

from investment_buddy import captures

FIXTURES = Path(__file__).parent / "fixtures"
ASSETS_PATH = "/eu-investments-api-gateway/accounts/ACC/assets"


def write_capture(day_dir: Path, name: str, body: bytes, path: str, seq: int) -> None:
    (day_dir / name).write_bytes(body)
    entry = {"file": name, "captured_at_utc": f"2026-01-01T10:00:0{seq}+00:00", "host": "api.ig.com", "path": path,
             "status": 200, "sha256": hashlib.sha256(body).hexdigest(), "redacted": False}
    with (day_dir / "index.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry) + "\n")


@pytest.fixture
def snapshots_dir(tmp_path, monkeypatch):
    """A captures folder holding the anonymized fixtures: 2 assets pages, then the details of one instrument."""
    base = tmp_path / "snapshots"
    day = base / "2026-01-01"
    day.mkdir(parents=True)
    monkeypatch.setattr(captures, "SNAPSHOTS_DIR", base)
    write_capture(day, "p0.json", (FIXTURES / "assets_page_0.json").read_bytes(), ASSETS_PATH, 1)
    write_capture(day, "p1.json", (FIXTURES / "assets_page_1.json").read_bytes(), ASSETS_PATH, 2)
    details = (FIXTURES / "instrument_details.json").read_bytes()
    write_capture(day, "d.json", details, "/eu-investments-api-gateway/instruments/X/details", 3)
    return base


def drop_page(base: Path, name: str) -> None:
    """Remove a page from the index, as if the capture had never happened."""
    index = base / "2026-01-01" / "index.jsonl"
    lines = [line for line in index.read_text("utf-8").splitlines() if f'"{name}"' not in line]
    index.write_text("\n".join(lines) + "\n", encoding="utf-8")
