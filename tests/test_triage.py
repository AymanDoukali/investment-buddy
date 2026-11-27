import json
import re

import pytest
from test_research import _capture, _fields, _hold, _reply

from investment_buddy import config, db, research, research_answer, research_models, triage


def _stored(tmp_path, top_n=None, monkeypatch=None):
    conn = db.connect(tmp_path / "t.db")
    _capture(conn, quality=0.5)
    if top_n:
        monkeypatch.setattr(config.get().research.triage, "top_n", top_n)
    pack = triage.build_triage_pack(conn)
    research.store(conn, pack)
    return conn, pack


def _obj(pack, picks, dropped=None, **extra):
    """An answer to the pack: `picks` kept, every other ref of the pack dropped as weaker_than_peers (or as `dropped` says)."""
    o = json.loads(re.search(r"```json\n(.*?)\n```", pack["prompt"], re.S).group(1))
    rest = [r for r in pack["refs"] if r not in picks]
    o["result"] = {"picks": [{"ref": r, "why": "x", "src": []} for r in picks],
                   "dropped": [{"ref": r, "reason": (dropped or {}).get(r, "weaker_than_peers"), "note": "x", "src": []} for r in rest], "screen_comment": "x"}
    o.update(extra)
    return o


def _give(conn, pack, obj, model):
    answer_id = research_answer.store_answer(conn, pack["pack_id"], _reply(obj), model)
    return next(a for a in research_answer.view(conn, pack["pack_id"])["answers"] if a["answer_id"] == answer_id)


def test_the_pack_holds_the_best_ranked_stocks_without_the_ones_held_and_its_id_is_stable(tmp_path, monkeypatch):
    conn, pack = _stored(tmp_path)
    assert set(pack["refs"]) == {"NASDAQ:AAA", "NASDAQ:BBB", "NYSE:CCC", "NYSE:DDD"} and "## Stocks to sort" in pack["text"] and "## Benchmark" in pack["text"]
    assert "United States" in pack["text"]  # the country and the fields of the pack come from the capture, not from the evaluation of the screen
    assert research.pack_refs(pack["text"], "Stocks to sort") == pack["refs"] and triage.build_triage_pack(conn)["pack_id"] == pack["pack_id"]
    _hold(conn)  # the account holds AAA
    assert "NASDAQ:AAA" not in triage.build_triage_pack(conn)["refs"]
    monkeypatch.setattr(config.get().research.triage, "top_n", 2)
    assert len(triage.build_triage_pack(conn)["refs"]) == 2  # the best ranked only
    monkeypatch.setattr(config.get().research.triage, "top_n", 15)
    with pytest.raises(ValueError):
        triage.build_triage_pack(db.connect(tmp_path / "empty.db"))  # no capture


def test_the_example_of_the_triage_prompt_follows_the_contract(tmp_path):
    conn, pack = _stored(tmp_path)
    example = json.loads(re.search(r"```json\n(.*?)\n```", pack["prompt"], re.S).group(1))
    assert research_models.TriageAnswer.model_validate(example).pack_id == pack["pack_id"]
    contract = pack["prompt"].split("# Output contract")[1].split("# Example")[0]
    assert not [n for n in _fields(research_models.TriageAnswer) if not re.search(rf"\b{n}:", contract)]
    assert all(reason in contract for reason in research_models.DropReason.__args__)


def test_every_stock_is_sorted_exactly_once_and_the_number_of_picks_is_only_flagged(tmp_path):
    conn, pack = _stored(tmp_path)
    assert _give(conn, pack, _obj(pack, ["NASDAQ:BBB", "NYSE:CCC"]), "Two")["valid"]
    assert _give(conn, pack, _obj(pack, ["NASDAQ:BBB"]), "One")["valid"]
    assert any("two to four" in w for w in research_answer.view(conn, pack["pack_id"])["answers"][0]["warnings"])  # one pick: flagged, accepted
    bad = _obj(pack, ["NASDAQ:BBB"])
    bad["result"]["dropped"].pop()  # a stock is not sorted
    bad["result"]["picks"].append({"ref": "NYSE:ZZZ", "why": "x", "src": []})  # one the pack does not hold
    bad["result"]["dropped"].append({**bad["result"]["dropped"][0]})  # one sorted twice
    a = _give(conn, pack, bad, "Bad")
    assert not a["valid"] and len(a["errors"]) == 3
    ghost = _obj(pack, ["NASDAQ:BBB", "NYSE:CCC"])
    ghost["result"]["picks"][0]["src"] = ["s9"]
    assert "s9" in _give(conn, pack, ghost, "Ghost")["errors"][0]


def test_the_joint_list_keeps_every_stock_a_model_kept_the_most_kept_first_and_a_triage_has_no_decision(tmp_path):
    conn, pack = _stored(tmp_path)
    a1 = _give(conn, pack, _obj(pack, ["NASDAQ:BBB", "NYSE:CCC"]), "Claude")
    _give(conn, pack, _obj(pack, ["NYSE:DDD", "NASDAQ:BBB"], {"NASDAQ:AAA": "accounting"}), "GPT")
    _give(conn, pack, _obj(pack, ["NASDAQ:BBB", "NYSE:CCC", "NYSE:DDD"], web_search_used=False), "Gemini")  # did not search the web: not counted
    j = research_answer.view(conn, pack["pack_id"])["consensus"]
    rows = {r["ref"]: r for r in j["rows"]}
    assert j["n"] == 2 and j["kind"] == "triage"
    assert [r["ref"] for r in j["rows"]] == ["NASDAQ:BBB", "NYSE:DDD", "NYSE:CCC", "NASDAQ:AAA"]  # BBB kept twice; DDD (GPT's first) before CCC (Claude's second); AAA kept by none
    assert rows["NASDAQ:BBB"]["picked_by"] == ["Claude", "GPT"] and [rows[r]["status"] for r in ("NYSE:CCC", "NYSE:DDD")] == ["pick", "pick"]  # one model is enough to be listed
    assert rows["NASDAQ:AAA"]["status"] == "dropped" and ("GPT", "accounting") in rows["NASDAQ:AAA"]["dropped_by"] and rows["NASDAQ:AAA"]["picked_by"] == []
    with pytest.raises(ValueError):
        research_answer.record_decision(conn, a1["answer_id"], "done", "")
    with pytest.raises(ValueError):
        research_answer.record_consensus_decision(conn, pack["pack_id"], "done", "")
