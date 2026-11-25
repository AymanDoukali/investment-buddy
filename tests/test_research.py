import json
import re
import typing

import pandas as pd
import pytest
from pydantic import BaseModel, ValidationError
from test_screening import stock

from investment_buddy import config, db, research, research_models, screener

AT = "2026-11-25T10:00:00+00:00"
ISIN = "US0000000001"


def _capture(conn):
    rows = [{**stock("NASDAQ:AAA", 2.0, close=50, market_cap_basic=5e9), "description": "Alpha Inc.", "currency": "USD", "isin": ISIN},
            {**stock("NASDAQ:BBB", market_cap_basic=6e9), "isin": "US0000000002"}, {**stock("NYSE:CCC", market_cap_basic=9e10), "isin": "US0000000003"},
            {**stock("NYSE:DDD", sector="Health"), "isin": "US0000000004"}]
    screener.store(conn, pd.DataFrame(rows), {}, AT)


def _hold(conn):
    conn.execute("INSERT INTO instrument VALUES ('i1', 'Alpha', 'AAA', ?, 'SHARES', NULL)", (ISIN,))
    sid = conn.execute("INSERT INTO snapshot (captured_at_utc, currency, positions_value, total_pnl_amount, total_pnl_ratio, position_count, "
                       "source_digest, sources, total_value) VALUES (?, 'EUR', '9000', '0', '0', 1, 'd', '[]', '10000')", (AT,)).lastrowid
    conn.execute("INSERT INTO position VALUES (?, 'i1', '2.5', '200', '151', '377.5', '500', '122.5', '0.32', ?)", (sid, AT))
    conn.commit()


def test_the_pack_holds_the_capture_the_peers_and_the_position_and_its_id_is_stable(tmp_path):
    conn = db.connect(tmp_path / "t.db")
    _capture(conn)
    _hold(conn)
    pack = research.build_pack(conn, "NASDAQ:AAA")
    assert pack["held"] and "| close | 50 |" in pack["text"] and "price_52_week_high" in pack["missing"]  # a missing value is listed
    position = pack["text"].split("## Position")[1].split("## Benchmark")[0]
    assert "weight 5.0 %" in position and "151" not in position  # the cost basis stays out of the judgment
    peers = pack["text"].split("## Peers")[1].split("## Position")[0]
    assert peers.index("NASDAQ:BBB") < peers.index("NYSE:CCC") and "NYSE:DDD" not in peers  # same sector and country, closest size first
    assert research.build_pack(conn, isin=ISIN)["pack_id"] == pack["pack_id"]  # the same data has the same id, by ticker or by ISIN
    assert research.store(conn, pack) and not research.store(conn, pack)  # insert-only
    assert research.build_pack(conn, "aaa")["pack_id"] == pack["pack_id"]  # the bare symbol is enough
    with pytest.raises(ValueError):
        research.build_pack(conn, "NYSE:NOPE")


def _types(annotation):
    yield annotation
    for arg in typing.get_args(annotation):
        yield from _types(arg)


def _fields(model) -> set[str]:
    names = set()
    for name, f in model.model_fields.items():
        names.add(name)
        for t in _types(f.annotation):
            if isinstance(t, type) and issubclass(t, BaseModel):
                names |= _fields(t)
    return names


def test_the_example_of_the_prompt_follows_the_contract_and_the_contract_names_every_field(tmp_path):
    conn = db.connect(tmp_path / "t.db")
    _capture(conn)
    pack = research.build_pack(conn, "NASDAQ:AAA")
    example = re.search(r"```json\n(.*?)\n```", pack["prompt"], re.S).group(1)
    answer = research_models.DeepDiveAnswer.model_validate_json(example)
    assert answer.pack_id == pack["pack_id"] and answer.result.forecast.horizon_months == config.get().research.horizon_months
    contract = pack["prompt"].split("# Output contract")[1].split("# Example")[0]
    assert not [n for n in _fields(research_models.DeepDiveAnswer) if not re.search(rf"\b{n}:", contract)]
    bad = json.loads(example)
    bad["result"]["forecast"]["scenarios"][0]["p"] = 0.5  # the probabilities now add up to 1.25
    with pytest.raises(ValidationError):
        research_models.DeepDiveAnswer.model_validate(bad)
    bad = json.loads(example)
    bad["result"]["decision"]["action"] = "AVOID"  # a price to buy at makes no sense for AVOID
    with pytest.raises(ValidationError):
        research_models.DeepDiveAnswer.model_validate(bad)


def test_migration_13_to_14_adds_the_research_packs(tmp_path):
    conn = db.connect(tmp_path / "t.db")
    conn.execute("DROP TABLE research_pack")
    conn.execute("PRAGMA user_version = 13")
    conn.close()
    conn = db.connect(tmp_path / "t.db")
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 14 and conn.execute("SELECT COUNT(*) FROM research_pack").fetchone()[0] == 0
