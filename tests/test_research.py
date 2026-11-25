import json
import re
import typing

import pandas as pd
import pytest
from pydantic import BaseModel, ValidationError
from test_screening import stock

from investment_buddy import config, db, research, research_answer, research_models, screener

AT = "2026-11-25T10:00:00+00:00"
ISIN = "US0000000001"


def _capture(conn, quality=2.0):
    rows = [{**stock("NASDAQ:AAA", quality, close=50, market_cap_basic=5e9), "description": "Alpha Inc.", "currency": "USD", "isin": ISIN},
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


def test_migrations_from_13_add_the_research_tables(tmp_path):
    conn = db.connect(tmp_path / "t.db")
    conn.execute("DROP TABLE research_pack")
    conn.execute("PRAGMA user_version = 13")
    conn.close()
    conn = db.connect(tmp_path / "t.db")
    assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION and conn.execute("SELECT COUNT(*) FROM research_pack").fetchone()[0] == 0



def _stored(tmp_path, quality=0.5):
    conn = db.connect(tmp_path / "t.db")
    _capture(conn, quality)  # the cheapest of its peers: the screen keeps it
    pack = research.build_pack(conn, "NASDAQ:AAA")
    research.store(conn, pack)
    return conn, pack, json.loads(re.search(r"```json\n(.*?)\n```", pack["prompt"], re.S).group(1))


def _reply(obj, before="Let me think first.\n"):
    return f"{before}```json\n{json.dumps(obj)}\n```\nHope this helps."


def _answer(conn, pack, obj, text=None):
    answer_id = research_answer.store_answer(conn, pack["pack_id"], text or _reply(obj), "Test model")
    return next(a for a in research_answer.view(conn, pack["pack_id"])["answers"] if a["answer_id"] == answer_id)


def test_a_reply_is_read_from_its_last_json_block_and_repaired_where_it_can_be(tmp_path):
    conn, pack, obj = _stored(tmp_path)
    obj["result"]["evidence"][0]["src"] = []  # a fact nobody sourced
    obj["result"]["decision"]["kill_criteria"][1] = {"field": "mystery_ratio", "op": ">", "value": 3, "why": "x"}  # not a field of the pack
    noise = _reply({"not": "the answer"}, "An earlier block:\n") + "\n"
    a = _answer(conn, pack, obj, noise + _reply(obj))
    assert a["valid"] and len(a["warnings"]) == 2
    assert a["card"]["evidence"][0]["kind"] == "hypothesis"  # a fact without a source is not a fact
    assert a["card"]["kill"][1]["manual"].startswith("mystery_ratio > 3") and a["card"]["kill"][1]["met"] is None


def test_a_wrong_reply_is_kept_with_its_problems_and_a_repair_prompt(tmp_path):
    conn, pack, obj = _stored(tmp_path)
    assert not _answer(conn, pack, obj, "no json here")["valid"]
    assert not _answer(conn, pack, obj, '```json\n{"a": \n```')["valid"]
    bad = json.loads(json.dumps(obj))
    bad["pack_id"] = "0" * 16
    bad["result"]["forecast"]["scenarios"][2]["price"] = 5000  # 100 times the close: another currency or a typo
    bad["result"]["evidence"][1]["src"] = ["s9"]
    a = _answer(conn, pack, bad)
    assert not a["valid"] and len(a["errors"]) == 3 and a["repair"].count("\n- ") == 3
    assert "pack_id" in a["errors"][0] and "s9" in a["errors"][1] and "out of range" in a["errors"][2]
    assert conn.execute("SELECT COUNT(*) FROM research_response").fetchone()[0] == 3  # nothing is lost, valid or not
    with pytest.raises(ValueError):
        research_answer.record_decision(conn, a["answer_id"], "done", "")  # a decision answers a valid answer only


def test_the_card_uses_pythons_figures_and_the_guardrails_lower_a_buy(tmp_path):
    conn, pack, obj = _stored(tmp_path)
    r = obj["result"]
    r["decision"].update(action="BUY", max_buy_price=60.0, conviction="high")
    r["decision"]["kill_criteria"][0] = {"field": "close", "op": "<", "value": 60, "why": "x"}
    r["forecast"].update(p_beat_benchmark=0.7)
    for s, price in zip(r["forecast"]["scenarios"], (40, 55, 70)):
        s["price"] = price
    c = _answer(conn, pack, obj)["card"]
    assert c["expected_price"] == pytest.approx(55) and c["expected_return"] == pytest.approx(10) and c["reward_risk"] == pytest.approx(2)
    assert c["python_action"] == "BUY" and not c["reasons"]  # nothing stops it
    assert any("kill criterion" in f for f in c["flags"])  # the close of 50 is already below 60
    r["decision"]["max_buy_price"] = 45.0
    r["forecast"].update(p_beat_benchmark=0.4)
    for s, price in zip(r["forecast"]["scenarios"], (30, 40, 60)):
        s["price"] = price  # expected 42.5 against a close of 50
    c = _answer(conn, pack, obj)["card"]
    assert c["action"] == "BUY" and c["python_action"] == "WATCH" and len(c["reasons"]) == 3
    r["decision"]["action"] = "WATCH"
    assert _answer(conn, pack, obj)["card"]["python_action"] == "WATCH"  # only BUY and ADD are lowered


def test_the_owner_answers_with_a_journal_that_keeps_every_reply(tmp_path):
    conn, pack, obj = _stored(tmp_path)
    a = _answer(conn, pack, obj)
    research_answer.record_decision(conn, a["answer_id"], "not_done", "too expensive today")
    research_answer.record_decision(conn, a["answer_id"], "done", "")
    with pytest.raises(ValueError):
        research_answer.record_decision(conn, a["answer_id"], "maybe", "")
    shown = research_answer.view(conn, pack["pack_id"])["answers"][0]["decisions"]
    assert [d["choice"] for d in shown] == ["done", "not_done"]  # newest first, none erased
    assert research_answer.packs(conn)[0]["answers"] == 1


def test_every_limit_the_validator_enforces_is_written_in_the_prompt(tmp_path):
    """A limit the model cannot see refuses a good answer for nothing (found_value was cut at 60 characters, the prompt said nothing)."""
    conn = db.connect(tmp_path / "t.db")
    _capture(conn)
    contract = research.build_pack(conn, "NASDAQ:AAA")["prompt"].split("# Output contract")[1].split("# Example")[0]
    limits = set()

    def walk(node, name=""):
        if isinstance(node, dict):
            for key in ("maxLength", "maxItems"):
                if key in node and name:
                    limits.add((name, node[key]))
            for key, child in node.get("properties", {}).items():
                walk(child, key)
            if "items" in node:
                walk(node["items"], name)  # a list of texts: the limit of its items belongs to the list's name
            for sub in node.get("anyOf", []) + node.get("allOf", []):
                walk(sub, name)
            for sub in node.get("$defs", {}).values():
                walk(sub)

    walk(research_models.DeepDiveAnswer.model_json_schema())
    exempt = ("contract", "pack_id", "scenarios")  # echoed values, and a fixed triple
    missing = sorted((n, v) for n, v in limits if n not in exempt and not re.search(rf"\b{n}\??: [^\n]*?(<=|\.\.){v}\b", contract))
    assert not missing, missing
