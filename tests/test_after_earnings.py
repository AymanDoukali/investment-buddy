import copy
import json
import re
from datetime import date, datetime, timedelta, timezone

import pandas as pd
import pytest
from test_research import ISIN, _answer, _fields, _hold, _stored
from test_screening import stock

from investment_buddy import after_earnings, briefing, portfolio, research, research_answer, research_models, screener, track_record


def _example(pack) -> dict:
    return json.loads(re.search(r"```json\n(.*?)\n```", pack["prompt"], re.S).group(1))


def _advice(tmp_path):
    """AAA (followed, not held) with a valid deep dive."""
    conn, pack, obj = _stored(tmp_path)
    assert _answer(conn, pack, obj)["valid"]
    return conn


def test_the_update_pack_holds_the_previous_advice_and_leaves_out_the_screen_and_the_peers(tmp_path):
    conn, pack, obj = _stored(tmp_path)
    with pytest.raises(ValueError, match="no analysis"):
        after_earnings.build_pack(conn, ISIN)  # nothing to update yet
    assert _answer(conn, pack, obj)["valid"]
    p = after_earnings.build_pack(conn, ISIN)
    assert p["contract"] == "after_earnings/1" and p["text"].index("## Previous advice") < p["text"].index("## Prices")
    assert "Kill criteria then" in p["text"] and "Thesis then" in p["text"] and "## Peers" not in p["text"] and "## Screen" not in p["text"] and "\nHeld: yes" not in p["text"]
    assert after_earnings.build_pack(conn, ISIN)["pack_id"] == p["pack_id"] != pack["pack_id"]
    answer = research_models.AfterEarningsAnswer.model_validate(_example(p))  # the example of the prompt is a valid answer
    assert answer.pack_id == p["pack_id"]
    contract = p["prompt"].split("# Output contract")[1].split("# Example")[0]
    assert not [n for n in _fields(research_models.AfterEarningsAnswer) if not re.search(rf"\b{n}:", contract)]
    with pytest.raises(ValueError, match="days old"):
        after_earnings.build_pack(conn, ISIN, datetime.now(timezone.utc) + timedelta(days=200))  # too old to be updated: a full deep dive


def test_an_update_goes_through_the_same_card_and_replaces_the_advice_it_updates(tmp_path):
    conn = _advice(tmp_path)
    up = after_earnings.build_pack(conn, ISIN)
    research.store(conn, up)
    reply = _example(up)
    bad = copy.deepcopy(reply)
    bad["result"]["vs_consensus"][0]["src"] = ["s9"]
    assert not _answer(conn, up, bad)["valid"]  # a source that is not listed
    reply["result"]["vs_consensus"].append({"metric": "x", "actual": "1", "consensus": "2", "src": []})
    reply["result"]["kill_criteria_hit"] = ["margin under 5 %"]
    a = _answer(conn, up, reply)
    assert a["valid"] and any("without a source" in w for w in a["warnings"])
    c = a["card"]
    assert c["earnings"]["guidance"] == "kept" and c["thesis"] is None and c["evidence"] == [] and "a kill criterion is met: review the thesis" in c["flags"]
    known = portfolio.analyses(conn, [ISIN])[ISIN]  # the update is now the advice on this stock
    assert known["said"] == c["action"] and known["thesis"] == reply["result"]["decision"]["why"]
    assert {p["pack_id"] for p in track_record.packs(conn)} == {up["pack_id"], research_answer.packs(conn)[-1]["pack_id"]}
    assert research_answer.record_decision(conn, a["answer_id"], "not_done", "") is None


def test_the_briefing_offers_an_update_when_results_came_out_since_the_advice(tmp_path):
    conn = _advice(tmp_path)
    _hold(conn)
    conn.execute("UPDATE research_response SET received_at_utc = '2026-11-01T10:00:00+00:00'")
    released = datetime(2026, 11, 24, tzinfo=timezone.utc).timestamp()
    screener.store(conn, pd.DataFrame([{**stock("NASDAQ:AAA", 0.5, close=50, earnings_release_date=released), "name": "AAA", "isin": ISIN}]), {}, "2026-11-26T10:00:00+00:00")
    conn.commit()
    day = date(2026, 11, 26)
    assert [(p["name"], p["held"], p["refresh"], p["date"]) for p in briefing.today(conn, day)["published"]] == [("Alpha", True, True, "2026-11-24")]
    assert briefing.today(conn, date(2026, 12, 5))["published"] == []  # published too long ago to be news
    conn.execute("UPDATE research_response SET received_at_utc = '2026-01-01T10:00:00+00:00'")
    assert [p["refresh"] for p in briefing.today(conn, day)["published"]] == [False]  # an advice that old needs a full deep dive
    conn.execute("UPDATE research_response SET received_at_utc = '2026-11-25T10:00:00+00:00'")
    assert briefing.today(conn, day)["published"] == []  # an advice given since the results already holds them
