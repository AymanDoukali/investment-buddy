import copy
import json
import re

import pytest
from pydantic import ValidationError
from test_research import _fields, _reply
from test_sizing import ISIN, _account

from investment_buddy import config, consensus, db, portfolio, research, research_answer, research_models

HELD = {"AAA": "3000", "BBB": "400", "DDD": "100"}  # of 10,000 euros: AAA is 30 % and Tech (AAA and BBB) 34 %, over the caps of 10 % and 25 %


def _review(tmp_path, monkeypatch, reviewed=2):
    conn = _account(tmp_path, HELD)
    monkeypatch.setattr(config.get().research.portfolio_review, "max_reviewed", reviewed)  # two positions to judge, the third gets a glance
    pack = portfolio.build_review_pack(conn)
    research.store(conn, pack)
    return conn, pack


def _example(pack):
    return json.loads(re.search(r"```json\n(.*?)\n```", pack["prompt"], re.S).group(1))


def _spec(t):
    return (*t, *("HOLD", "medium", 8.0, 0.6)[len(t):])  # action, conviction, expected return %, probability of beating the benchmark


def _obj(pack, actions=None, priorities=(), cash=None, **extra):
    """An answer to the pack: every position HOLD (medium) unless `actions` says {isin: (action, conviction, expected return %, p_beat)}."""
    o = _example(pack)
    refs, others = research.pack_refs(pack["text"], "Positions to judge"), research.pack_refs(pack["text"], "Other positions")
    rows = []
    for r in refs:
        action, conviction, ret, p = _spec((actions or {}).get(r, ()))
        rows.append({"ref": r, "action": action, "conviction": conviction, "thesis_status": "intact", "expected_return_pct": ret, "p_beat_benchmark": p,
                     "needs_deep_dive": False, "why": "x"})
    o["result"] = {"reviewed": rows, "others": [{"ref": r, "status": "ok", "note": "x"} for r in others],
                   "priorities": [{"ref": r, "action": a, "why": "x"} for r, a in priorities], "cash_use": cash or {"action": "keep", "why": "x", "candidates": []},
                   "portfolio_risks": [], "macro_sensitivity": []}
    o.update(extra)
    return o


def _give(conn, pack, obj, model):
    answer_id = research_answer.store_answer(conn, pack["pack_id"], _reply(obj), model)
    return next(a for a in research_answer.view(conn, pack["pack_id"])["answers"] if a["answer_id"] == answer_id)


def test_the_pack_flags_what_deserves_a_look_and_leaves_the_gains_out(tmp_path, monkeypatch):
    conn, pack = _review(tmp_path, monkeypatch)
    judged, others = research.pack_refs(pack["text"], "Positions to judge"), research.pack_refs(pack["text"], "Other positions")
    assert judged == [ISIN["AAA"], ISIN["BBB"]] and others == [ISIN["DDD"]]  # the most flagged, then the heaviest
    aaa = pack["rows"][0]
    assert {"over_stock_cap", "over_sector_cap", "never_analysed"} <= set(aaa["flags"]) and aaa["reviewed"]
    assert "over the cap of 25 %" in pack["text"] and "left out on purpose" in pack["text"] and "## Candidates for the cash" in pack["text"]
    assert "pnl" not in pack["text"].lower() and portfolio.build_review_pack(conn)["pack_id"] == pack["pack_id"]  # nothing of the gains, and a stable id
    with pytest.raises(ValueError):
        portfolio.build_review_pack(db.connect(tmp_path / "empty.db"))


def test_the_example_of_the_review_prompt_follows_the_contract(tmp_path, monkeypatch):
    conn, pack = _review(tmp_path, monkeypatch)
    answer = research_models.PortfolioReviewAnswer.model_validate(_example(pack))
    assert answer.pack_id == pack["pack_id"]
    contract = pack["prompt"].split("# Output contract")[1].split("# Example")[0]
    assert not [n for n in _fields(research_models.PortfolioReviewAnswer) if not re.search(rf"\b{n}:", contract)]
    bad = _example(pack)
    bad["result"]["reviewed"][0]["action"] = "BUY"  # a position is held: HOLD, ADD, TRIM or EXIT
    with pytest.raises(ValidationError):
        research_models.PortfolioReviewAnswer.model_validate(bad)


def test_an_answer_must_judge_exactly_the_positions_of_the_pack(tmp_path, monkeypatch):
    conn, pack = _review(tmp_path, monkeypatch)
    assert _give(conn, pack, _obj(pack), "A")["valid"]
    short = _obj(pack)
    short["result"]["reviewed"].pop()
    short["result"]["others"].append({"ref": "ZZ0000000000", "status": "ok", "note": "x"})
    errors = _give(conn, pack, short, "B")["errors"]
    assert any("reviewed: missing" in e for e in errors) and any("others: not a row" in e for e in errors)
    wrong = _obj(pack, priorities=[(ISIN["AAA"], "TRIM")])  # a priority must repeat the action given to the position (HOLD here)
    assert any("priorities" in e for e in _give(conn, pack, wrong, "C")["errors"])
    stray = _obj(pack, cash={"action": "deploy", "why": "x", "candidates": ["US9999999999"]})
    assert any("candidates" in e for e in _give(conn, pack, stray, "D")["errors"])


def test_the_card_lowers_a_weak_add_gives_orders_to_priorities_only_and_shows_the_gain_of_a_sale(tmp_path, monkeypatch):
    conn, pack = _review(tmp_path, monkeypatch)
    a = _give(conn, pack, _obj(pack, {ISIN["AAA"]: ("TRIM", "high"), ISIN["BBB"]: ("ADD", "medium", 5.0, 0.4)}, priorities=[(ISIN["AAA"], "TRIM")]), "Claude")
    rows = {r["ref"]: r for r in a["card"]["reviewed"]}
    sale = rows[ISIN["AAA"]]["order"]
    assert (sale["kind"], sale["amount"], sale["pnl_amount"]) == ("sell", 2800, "0")  # 3,000 euros held, a sure sale aims at 2 % of the account
    assert rows[ISIN["BBB"]]["python_action"] == "HOLD" and "the probability of beating the benchmark is below the minimum" in rows[ISIN["BBB"]]["reasons"]
    assert rows[ISIN["BBB"]]["order"] is None and a["card"]["priorities"][0]["order"]["amount"] == 2800  # BBB is no priority: no order
    assert rows[ISIN["AAA"]]["needs_deep_dive"] and rows[ISIN["BBB"]]["needs_deep_dive"]  # TRIM, and an ADD that Python lowered: a deep dive is proposed all the same
    assert not _give(conn, pack, _obj(pack), "GPT")["card"]["reviewed"][0]["needs_deep_dive"]  # every position HOLD: nothing is proposed
    assert [o["ref"] for o in a["card"]["others"]] == [ISIN["DDD"]]


def test_the_owner_decides_on_one_priority_at_a_time(tmp_path, monkeypatch):
    conn, pack = _review(tmp_path, monkeypatch)
    a = _give(conn, pack, _obj(pack, {ISIN["AAA"]: ("TRIM", "high")}, priorities=[(ISIN["AAA"], "TRIM")]), "Claude")
    research_answer.record_decision(conn, a["answer_id"], "done", "sold", ISIN["AAA"])
    with pytest.raises(ValueError):
        research_answer.record_decision(conn, a["answer_id"], "done", "")  # a review is answered priority by priority
    with pytest.raises(ValueError):
        research_answer.record_decision(conn, a["answer_id"], "done", "", ISIN["BBB"])  # and BBB is no priority
    shown = research_answer.view(conn, pack["pack_id"])["answers"][0]["decisions"]
    assert [(d["subject"], d["choice"]) for d in shown] == [(ISIN["AAA"], "done")]


def test_the_models_are_joined_position_by_position_and_a_contradiction_gives_the_status_quo(tmp_path, monkeypatch):
    conn, pack = _review(tmp_path, monkeypatch)
    sell = {ISIN["AAA"]: ("TRIM", "high")}
    _give(conn, pack, _obj(pack, sell, priorities=[(ISIN["AAA"], "TRIM")]), "Claude")
    _give(conn, pack, _obj(pack, {ISIN["AAA"]: ("TRIM", "low"), ISIN["BBB"]: ("HOLD", "medium", -5.0)}, priorities=[(ISIN["AAA"], "TRIM")]), "GPT")
    j = research_answer.view(conn, pack["pack_id"])["consensus"]
    top = j["priorities"][0]
    assert (top["ref"], top["action"], top["models"]) == (ISIN["AAA"], "TRIM", ["Claude", "GPT"]) and j["disagreement"] == [ISIN["BBB"]]  # they differ on the sign of BBB's return
    assert top["order"]["amount"] == 2500  # the lowest conviction (low) wins, and a TRIM of low conviction aims at 5 %: 3,000 down to 500
    research_answer.record_consensus_decision(conn, pack["pack_id"], "done", "ok", ISIN["AAA"])
    row = conn.execute("SELECT subject, snapshot_json FROM consensus_decision").fetchone()
    assert row["subject"] == ISIN["AAA"] and json.loads(row["snapshot_json"])["order"]["amount"] == "2500"  # Decimals are kept as text
    with pytest.raises(ValueError):
        research_answer.record_consensus_decision(conn, pack["pack_id"], "done", "", ISIN["BBB"])


def test_the_vote_of_a_review_keeps_the_most_pessimistic_thesis_and_any_look():
    def card(action, thesis, look):
        return {"reviewed": [{"ref": "X", "name": "X", "weight": 5.0, "sector": None, "isin": "X", "action": action, "python_action": action, "conviction": "medium", "thesis_status": thesis,
                              "expected_return": 5.0, "p_beat": 0.6, "needs_deep_dive": look}],
                "others": [{"ref": "Y", "name": "Y", "weight": 1.0, "status": "look" if look else "ok", "note": "n"}], "priorities": [], "risks": [],
                "cash": {"action": "deploy" if look else "keep", "candidates": ["C"] if look else []}}
    out = consensus.aggregate_review([{"answer_id": 1, "model": "a", "card": card("HOLD", "intact", False)}, {"answer_id": 2, "model": "b", "card": card("HOLD", "weakened", True)}])
    assert out["rows"][0]["thesis_status"] == "weakened" and out["rows"][0]["needs_deep_dive"] and out["others"][0]["status"] == "look"
    assert not out["deploy"] and out["named"] == {"C": 1}  # one of two is not a majority
    split = consensus.aggregate_review([{"answer_id": 1, "model": "a", "card": card("ADD", "intact", False)}, {"answer_id": 2, "model": "b", "card": card("TRIM", "intact", False)}])
    assert split["rows"][0]["action"] == "HOLD" and split["disagreement"] == ["X"]  # both sides of the status quo: nothing to do


def test_migration_from_16_adds_the_subject_of_a_decision(tmp_path):
    conn = db.connect(tmp_path / "t.db")
    for table in ("decision", "consensus_decision"):
        conn.execute(f"ALTER TABLE {table} DROP COLUMN subject")
    conn.execute("PRAGMA user_version = 16")
    conn.close()
    conn = db.connect(tmp_path / "t.db")
    assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
    assert all("subject" in {r[1] for r in conn.execute(f"PRAGMA table_info({t})")} for t in ("decision", "consensus_decision"))


def test_one_stock_at_a_time_may_go_above_the_usual_cap_and_an_etf_has_none():
    def rows(*spec):
        return [{"kind": k, "weight": w} for k, w in spec]
    alone = rows(("stock", 11.5), ("stock", 9.0), ("ETF", 40.0))
    assert [portfolio.stock_cap(alone, r) for r in alone] == [12.0, 10.0, None]  # the stock above 10 % is alone: it may reach 12 %, the others keep 10 %
    two = rows(("stock", 11.5), ("stock", 10.5), ("stock", 3.0))
    assert [portfolio.stock_cap(two, r) for r in two] == [10.0, 10.0, 10.0]  # two above 10 %: both are over their cap and nobody else may follow
    over = rows(("stock", 12.5), ("n/a", 2.0))
    assert portfolio.stock_cap(over, over[0]) == 12.0 and portfolio.stock_cap(over, over[1]) == 10.0  # an unknown kind is capped like a stock (and the big one is over 12 %)


def test_the_attention_list_flags_a_stock_only_above_its_own_cap(tmp_path):
    from datetime import date
    conn = _account(tmp_path, {"AAA": "1150", "BBB": "400"})  # AAA 11.5 %: alone above 10 %, within its 12 %
    h = portfolio.holdings(conn)
    flags = {r["name"]: r["flags"] for r in portfolio.attention(h, {}, date(2026, 11, 26))}
    assert "over_stock_cap" not in flags["AAA"] and "over_stock_cap" not in flags["BBB"]
    conn = _account(tmp_path / "two", {"AAA": "1150", "BBB": "1050"})  # two stocks above 10 %: both are flagged
    h = portfolio.holdings(conn)
    assert all("over_stock_cap" in r["flags"] for r in portfolio.attention(h, {}, date(2026, 11, 26)))
    h["rows"][0]["kind"] = "ETF"  # an ETF has no cap, and the other stock is then alone above 10 %
    assert not any("over_stock_cap" in r["flags"] for r in portfolio.attention(h, {}, date(2026, 11, 26)))


def test_a_sector_over_its_cap_is_flagged_on_its_heaviest_positions_only(tmp_path, monkeypatch):
    from datetime import date
    h = portfolio.holdings(_account(tmp_path, HELD))  # Tech (AAA 30 %, BBB 4 %) is at 34 %, over the cap of 25 %
    flags = lambda: {r["name"]: "over_sector_cap" in r["flags"] for r in portfolio.attention(h, {}, date(2026, 11, 26))}  # noqa: E731
    assert flags() == {"AAA": True, "BBB": True, "DDD": False}
    monkeypatch.setattr(config.get().research.portfolio_review, "sector_flag_positions", 1)
    assert flags() == {"AAA": True, "BBB": False, "DDD": False}


def test_the_breakdown_gives_a_bar_per_sector_with_the_etfs_the_unknown_and_the_cash_apart(tmp_path):
    h = portfolio.holdings(_account(tmp_path, HELD))  # AAA 30 % and BBB 4 % in Tech (34 %, over the cap of 25 %), DDD 1 %, the rest is cash
    b = portfolio.breakdown(h)
    bars = {x["label"]: x for x in b["bars"]}
    assert bars["Tech"]["over"] and bars["Tech"]["kind"] == "sector" and round(bars["Tech"]["weight"]) == 34 and b["cap"] == 25.0
    assert sum(x["weight"] for x in b["bars"]) == pytest.approx(100, abs=0.5) if bars.get("Cash") else True
    assert [x["weight"] for x in b["bars"]] == sorted((x["weight"] for x in b["bars"]), reverse=True)
    assert all(not x["over"] for x in b["bars"] if x["kind"] != "sector")
