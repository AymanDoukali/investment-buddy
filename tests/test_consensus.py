import copy
import json
import re

import pytest
from test_research import _capture, _hold, _reply, _stored

from investment_buddy import consensus, db, research, research_answer


def _card(action, conviction="medium", ret=10.0, fair=(45, 65), max_price=60.0, web=True):
    """What consensus reads of a card of research_answer.card."""
    return {"action": action, "python_action": action, "conviction": conviction, "expected_return": ret, "p_beat": 0.7, "fair_value": {"low": fair[0], "high": fair[1]},
            "max_buy_price": max_price, "close": 50.0, "currency": "EUR", "kill": [], "entry": [], "web_search_used": web}


def _vote(*actions, held=True, **kw):
    return consensus.aggregate([{"answer_id": i, "model": f"m{i}", "card": _card(a, **kw)} for i, a in enumerate(actions)], held)


def test_the_action_is_the_median_against_the_status_quo_and_a_contradiction_gives_the_status_quo():
    assert _vote("ADD", "HOLD")["action"] == "HOLD" and _vote("TRIM", "EXIT")["action"] == "TRIM"  # of two middle values, the one closest to the status quo
    assert _vote("ADD", "ADD", "HOLD")["action"] == "ADD" and _vote("EXIT", "EXIT", "HOLD")["action"] == "EXIT"
    split = _vote("ADD", "TRIM", "ADD")  # a sale costs the flat tax: two against one does not sell, nor buy
    assert split["action"] == "HOLD" and split["undecided"] and "the models stand on both sides of the status quo" in split["disagreement"]
    assert _vote("BUY", "AVOID", held=False)["action"] == "WATCH" and _vote("BUY", "BUY", "WATCH", held=False)["action"] == "BUY"
    assert _vote("BUY", held=False)["action"] == "BUY" and not _vote("HOLD", "HOLD")["undecided"]


def test_conviction_and_maximum_price_are_the_lowest_of_all_the_voters_and_the_ranges_are_shown():
    cards = [_card("BUY", "high", 20.0, (45, 65), 60.0), _card("BUY", "low", 5.0, (60, 80), None), _card("BUY", "medium", -3.0, (50, 70), 55.0)]
    out = consensus.aggregate([{"answer_id": i, "model": f"m{i}", "card": c} for i, c in enumerate(cards)], False)
    assert (out["conviction"], out["max_buy_price"]) == ("low", 55.0)
    assert out["expected_return"] == {"median": 5.0, "low": -3.0, "high": 20.0}
    assert out["disagreement"] == ["the models disagree on the sign of the expected return"]  # fair values 45-65, 60-80, 50-70 all overlap
    apart = _vote("BUY", "BUY", held=False, fair=(45, 65))
    assert not apart["disagreement"]
    far = consensus.aggregate([{"answer_id": 1, "model": "a", "card": _card("BUY", fair=(40, 50))}, {"answer_id": 2, "model": "b", "card": _card("BUY", fair=(60, 70))}], False)
    assert far["disagreement"] == ["the fair value ranges of two models do not overlap"]


def test_only_the_first_answer_of_a_named_model_that_searched_the_web_counts():
    answers = [{"answer_id": 1, "model_label": "Claude", "card": _card("BUY")}, {"answer_id": 2, "model_label": " claude ", "card": _card("WATCH")},
               {"answer_id": 3, "model_label": "GPT", "card": _card("BUY", web=False)}, {"answer_id": 4, "model_label": "GPT", "card": _card("BUY")},
               {"answer_id": 5, "model_label": "n/a", "card": _card("BUY")}, {"answer_id": 6, "model_label": "Gemini", "card": _card("WATCH")}]
    assert consensus.votes(answers) == {1: "counted", 2: consensus.NOT_COUNTED["repeat"], 3: consensus.NOT_COUNTED["no_web"],
                                        4: consensus.NOT_COUNTED["repeat"], 5: consensus.NOT_COUNTED["unnamed"], 6: "counted"}  # asking GPT again does not replace its first answer


def _example(pack):
    return json.loads(re.search(r"```json\n(.*?)\n```", pack["prompt"], re.S).group(1))


def _opinion(conn, pack, obj, model, action, conviction="medium", max_price=60.0, web=True, prices=(40, 55, 70)):
    o = copy.deepcopy(obj)
    o["web_search_used"] = web
    o["result"]["decision"].update(action=action, conviction=conviction, max_buy_price=max_price)
    o["result"]["forecast"].update(p_beat_benchmark=0.7)
    for s, price in zip(o["result"]["forecast"]["scenarios"], prices):
        s["price"] = price
    return research_answer.store_answer(conn, pack["pack_id"], _reply(o), model)


def test_the_page_joins_the_answers_applies_the_lowest_maximum_price_and_keeps_the_owners_reply_as_it_was(tmp_path):
    conn, pack, obj = _stored(tmp_path)  # a close of 50, the stock is not held
    pid = pack["pack_id"]
    _opinion(conn, pack, obj, "Claude", "BUY", "high", 60.0)
    assert research_answer.view(conn, pid)["consensus"] is None  # one answer is shown as it is
    _opinion(conn, pack, obj, "GPT", "BUY", "medium", 45.0)  # its own guardrail lowers it: the close is above its maximum
    _opinion(conn, pack, obj, "GPT", "BUY", "high", 80.0)  # a second answer of the same model does not count
    data = research_answer.view(conn, pid)
    j = data["consensus"]
    assert [a["vote"] for a in data["answers"]] == [consensus.NOT_COUNTED["repeat"], "counted", "counted"]  # newest first
    assert (j["n"], j["action"], j["conviction"], j["max_buy_price"]) == (2, "WATCH", "medium", 45.0)  # BUY and WATCH vote: the status quo
    assert j["undecided"] and j["unused"] == []
    conn2 = db.connect(tmp_path / "other.db")
    with pytest.raises(ValueError):
        research_answer.record_consensus_decision(conn2, pid, "done", "")  # no such pack: nothing to answer
    research_answer.record_consensus_decision(conn, pid, "not_done", "wait for a lower price")
    snapshot = json.loads(conn.execute("SELECT snapshot_json FROM consensus_decision").fetchone()[0])
    assert snapshot["action"] == "WATCH" and snapshot["models"] == ["Claude", "GPT"] and len(snapshot["answers"]) == 2
    _opinion(conn, pack, obj, "Gemini", "BUY", "high", 60.0)  # a later answer changes the page, not what the owner saw
    assert research_answer.view(conn, pid)["consensus"]["action"] == "BUY"
    assert json.loads(conn.execute("SELECT snapshot_json FROM consensus_decision").fetchone()[0]) == snapshot
    with pytest.raises(ValueError):
        research_answer.record_consensus_decision(conn, pid, "maybe", "")
    research_answer.delete_pack(conn, pid)
    assert conn.execute("SELECT COUNT(*) FROM consensus_decision").fetchone()[0] == 0


def test_a_tie_names_the_models_used_on_other_packs_and_a_held_stock_can_be_held(tmp_path):
    conn = db.connect(tmp_path / "t.db")
    _capture(conn, 0.5)
    _hold(conn)
    pack = research.build_pack(conn, "NASDAQ:AAA")
    research.store(conn, pack)
    obj = _example(pack)
    other = research.build_pack(conn, "NASDAQ:AAA", profile="default")  # another pack of the same stock
    research.store(conn, other)
    _opinion(conn, other, _example(other), "Mistral", "ADD", "low", 60.0)
    _opinion(conn, pack, obj, "Claude", "ADD", "high", 60.0)
    _opinion(conn, pack, obj, "GPT", "HOLD", "medium", None)
    j = research_answer.view(conn, pack["pack_id"])["consensus"]
    assert j["action"] == "HOLD" and j["undecided"] and j["unused"] == ["Mistral"]


def test_migration_from_15_adds_the_table_of_the_joint_decisions(tmp_path):
    conn = db.connect(tmp_path / "t.db")
    conn.execute("DROP TABLE consensus_decision")
    conn.execute("PRAGMA user_version = 15")
    conn.close()
    conn = db.connect(tmp_path / "t.db")
    assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
    assert conn.execute("SELECT COUNT(*) FROM consensus_decision").fetchone()[0] == 0


def test_without_a_counted_answer_each_answer_keeps_its_decision_buttons_and_the_pack_goes_from_waiting_to_done(tmp_path):
    conn, pack, obj = _stored(tmp_path)
    pid = pack["pack_id"]
    assert research_answer.packs(conn)[0]["status"] == "waiting"
    first = _opinion(conn, pack, obj, "Claude", "BUY", web=False)
    _opinion(conn, pack, obj, "GPT", "BUY", web=False)  # two valid answers, neither searched the web: none counts
    data = research_answer.view(conn, pid)
    assert data["consensus"]["n"] == 0 and not data["joint_decides"]
    assert research_answer.packs(conn)[0]["status"] == "to_decide"
    research_answer.record_decision(conn, first, "done", "")
    assert research_answer.packs(conn)[0]["status"] == "done"
    _opinion(conn, pack, obj, "Gemini", "BUY")  # one answer counts: the joint opinion decides from now on
    assert research_answer.view(conn, pid)["joint_decides"]
