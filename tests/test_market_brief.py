import json
import re
from datetime import datetime, timedelta, timezone

import pytest
from test_portfolio_review import HELD
from test_research import _fields, _reply
from test_sizing import ISIN, _account

from investment_buddy import briefing, config, db, market_brief, research, research_answer, research_models

TODAY = datetime.now(timezone.utc).date()


def _pack(tmp_path, window="daily"):
    conn = _account(tmp_path, HELD)  # AAA 30 %, BBB 4 %, DDD 1 % of 10,000 euros
    pack = market_brief.build_brief_pack(conn, window)
    research.store(conn, pack)
    return conn, pack


def _obj(pack, events=None, calendar=None, one_line="x", **extra):
    o = json.loads(re.search(r"```json\n(.*?)\n```", pack["prompt"], re.S).group(1))
    o["result"] = {"events": events if events is not None else [], "calendar": calendar or [], "one_line": one_line}
    o.update(extra)
    return o


def _event(*refs, day=None, src=("s1",), direction="down"):
    return {"date": (day or TODAY).isoformat(), "kind": "central_bank", "title": "Rates", "why": "x", "src": list(src),
            "affected": [{"ref": r, "direction": direction, "size": "medium", "channel": "x"} for r in refs]}


def _give(conn, pack, obj, model="Claude"):
    return research_answer.store_answer(conn, pack["pack_id"], _reply(obj), model)


def _one(conn, pack, obj, model="Claude"):
    answer_id = _give(conn, pack, obj, model)
    return next(a for a in _answers(conn, pack) if a["answer_id"] == answer_id)


def _answers(conn, pack):
    return research_answer.view(conn, pack["pack_id"])["answers"]


def test_the_pack_lists_the_lines_the_weights_and_the_window_and_the_example_follows_the_contract(tmp_path):
    conn, pack = _pack(tmp_path)
    assert research.pack_refs(pack["text"], "Lines") == [ISIN["AAA"], ISIN["BBB"], ISIN["DDD"]]  # the heaviest first
    assert "daily briefing" in pack["text"] and "Results already known" not in pack["text"] and "leave it empty" in pack["prompt"]
    assert market_brief.build_brief_pack(conn, "daily")["pack_id"] == pack["pack_id"]
    weekly = market_brief.build_brief_pack(conn, "weekly")
    assert weekly["pack_id"] != pack["pack_id"] and "Results already known" in weekly["text"] and "next 30 days" in weekly["text"]
    answer = research_models.MarketBriefAnswer.model_validate(json.loads(re.search(r"```json\n(.*?)\n```", pack["prompt"], re.S).group(1)))
    assert answer.pack_id == pack["pack_id"]
    contract = pack["prompt"].split("# Output contract")[1].split("# Example")[0]
    assert not [n for n in _fields(research_models.MarketBriefAnswer) if not re.search(rf"\b{n}:", contract)]
    with pytest.raises(ValueError):
        market_brief.build_brief_pack(conn, "monthly")
    with pytest.raises(ValueError):
        market_brief.build_brief_pack(db.connect(tmp_path / "empty.db"), "daily")


def test_an_answer_may_name_only_the_lines_of_the_pack_and_what_is_only_odd_is_flagged(tmp_path):
    conn, pack = _pack(tmp_path)
    assert not _one(conn, pack, _obj(pack, [_event("US0000009999")]))["valid"]  # a ref that is not a line of the pack
    cited = _obj(pack, [_event(ISIN["AAA"], src=("s7",))])
    assert not _one(conn, pack, cited)["valid"]  # a source that is not listed
    odd = _obj(pack, [_event(ISIN["AAA"], src=()), _event(ISIN["BBB"], day=TODAY - timedelta(days=30))] + [_event(ISIN["DDD"])] * 4,
               [{"date": TODAY.isoformat(), "kind": "inflation", "region": None, "what": "x", "ref": None, "src": []}])
    a = _one(conn, pack, odd)
    assert a["valid"] and len(a["warnings"]) == 4  # no source, outside the window, six events instead of five, a calendar in a daily one
    with pytest.raises(ValueError):
        research_answer.record_decision(conn, a["answer_id"], "done", "")


def test_the_card_shows_what_share_of_the_account_an_event_touches_and_the_net_direction(tmp_path):
    conn, pack = _pack(tmp_path)
    _give(conn, pack, _obj(pack, [_event(ISIN["AAA"], ISIN["BBB"]), _event(ISIN["DDD"], ISIN["AAA"], direction="up")]))
    c = _answers(conn, pack)[0]["card"]
    first, second = c["events"]
    assert (first["touched"], first["net"]) == (34.0, -34.0) and [x["name"] for x in first["affected"]] == ["AAA", "BBB"]
    assert (second["touched"], second["net"]) == (31.0, 31.0) and c["window"] == "daily" and not c["flags"]


def test_a_weekly_briefing_shows_the_known_results_and_the_first_valid_answer_is_the_one_listed(tmp_path):
    conn, pack = _pack(tmp_path, "weekly")
    _give(conn, pack, _obj(pack, [], one_line="quiet"))
    _give(conn, pack, _obj(pack, [_event(ISIN["AAA"])]), "GPT")
    _give(conn, pack, _obj(pack, [_event(ISIN["AAA"])]), "Gemini")
    rows = market_brief.listing(conn)
    assert [(r["window"], r["answers"], r["valid"], r["one_line"], r["events"]) for r in rows] == [("weekly", 3, 3, "quiet", 0)]
    view = research_answer.view(conn, pack["pack_id"])
    assert view["kind"] == "market_brief" and view["consensus"] is None  # three valid answers, no joint opinion
    assert view["answers"][0]["card"]["window"] == "weekly"


def test_the_portfolio_briefing_shows_the_latest_daily_one_and_reminds_when_a_new_one_is_due(tmp_path):
    conn, pack = _pack(tmp_path)
    w = briefing.today(conn)["world"]
    assert w["daily"] is None and w["daily_due"] and w["weekly_due"] and w["weekly_age"] is None
    _give(conn, pack, _obj(pack, [_event(ISIN["AAA"])]))
    w = briefing.today(conn)["world"]
    assert w["daily"]["age_days"] == 0 and not w["daily_due"] and [e["title"] for e in w["daily"]["events"]] == ["Rates"]
    old = config.get().research.market_brief.window_days["daily"]
    assert briefing.today(conn, TODAY + timedelta(days=old))["world"]["daily_due"]
