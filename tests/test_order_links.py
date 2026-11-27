from datetime import date
from decimal import Decimal

import pytest
from test_portfolio_review import HELD, _give, _obj, _review
from test_sizing import ISIN, _account

from investment_buddy import config, order_links, research_answer


@pytest.fixture(autouse=True)
def _cutoff(monkeypatch):
    monkeypatch.setattr(config.get().order_links, "legacy_before", date(2026, 11, 10))


def _order(conn, order_id, at, side, amount, instrument_id="i0"):
    conn.execute("INSERT INTO executed_order VALUES (?, ?, ?, 'Name', ?, 'MARKET', '1', ?, NULL, 'f', 's')", (order_id, at, instrument_id, side, amount))
    conn.commit()  # as the import does: a refused link rolls back its own transaction only


def _follow(conn, decision_id, symbol, amount, at="2026-11-12T08:00:00+00:00", kind="buy"):
    with conn:
        e = order_links.open_execution(conn, "answer", decision_id, ISIN[symbol], symbol, {"kind": kind, "amount": Decimal(amount)})
        conn.execute("UPDATE execution SET opened_at_utc = ? WHERE execution_id = ?", (at, e))
    return e


def test_python_proposes_the_orders_of_the_same_instrument_and_side_placed_after_the_decision(tmp_path):
    conn = _account(tmp_path, {"AAA": "500", "BBB": "100"})  # instruments i0 (AAA) and i1 (BBB)
    e = _follow(conn, 1, "AAA", "1200")
    _order(conn, "early", "2026-11-11T09:00:00Z", "BUY", "300")  # before the decision
    _order(conn, "a1", "2026-11-12T09:00:00Z", "BUY", "400")
    _order(conn, "sell", "2026-11-13T09:00:00Z", "SELL", "100")  # the other side
    _order(conn, "b1", "2026-11-13T10:00:00Z", "BUY", "50", "i1")  # another instrument
    _order(conn, "old", "2026-11-01T09:00:00Z", "BUY", "999")  # before the cut-off: history
    out = order_links.proposals(conn)
    rows = {r["order_id"]: r for r in out["rows"]}
    assert out["legacy"] == 1 and set(rows) == {"early", "a1", "sell", "b1"}
    assert rows["a1"]["proposed"] == e and rows["early"]["proposed"] is None and rows["sell"]["proposed"] is None
    assert [o["match"] for o in rows["b1"]["options"]] == [False] and rows["b1"]["proposed"] is None  # offered, never proposed


def test_a_decision_is_carried_out_in_several_orders_and_an_order_may_be_split_or_belong_to_none(tmp_path):
    conn = _account(tmp_path, {"AAA": "500"})
    e1, e2 = _follow(conn, 1, "AAA", "1000"), _follow(conn, 2, "AAA", "500", at="2026-11-12T09:00:00+00:00")
    _order(conn, "a1", "2026-11-13T09:00:00Z", "BUY", "400")
    _order(conn, "a2", "2026-11-14T09:00:00Z", "BUY", "300")
    _order(conn, "a3", "2026-11-15T09:00:00Z", "BUY", "100")
    rows = {r["order_id"]: r for r in order_links.proposals(conn)["rows"]}
    assert rows["a1"]["proposed"] == e2  # the most recent decision of the instrument
    order_links.confirm_form(conn, {"confirm": ["a1", "a2", "a3"], "to_a1": [str(e1)], f"part_a2_{e1}": ["200"], f"part_a2_{e2}": ["99,50"], "to_a3": ["none"]})
    p1, p2 = order_links.progress(conn, "answer", 1), order_links.progress(conn, "answer", 2)
    assert (p1["executed"], p1["left"], len(p1["orders"])) == (Decimal(600), Decimal(400), 2)  # a1 whole, and 200 of a2
    assert (p2["executed"], p2["left"]) == (Decimal("99.50"), Decimal("400.50")) and not p1["over"]  # the other 99.50 of a2
    left = order_links.proposals(conn)["rows"]
    assert [(r["order_id"], r["remaining"]) for r in left] == [("a2", Decimal("0.50"))]  # a3 went to no decision: it no longer asks anything


def test_a_link_that_does_not_fit_is_refused_whole_and_a_closed_decision_takes_no_more_orders(tmp_path):
    conn = _account(tmp_path, {"AAA": "500"})
    e = _follow(conn, 1, "AAA", "1000")
    _order(conn, "a1", "2026-11-13T09:00:00Z", "BUY", "400")
    _order(conn, "a2", "2026-11-14T09:00:00Z", "BUY", "100")
    with pytest.raises(ValueError):  # a2 is fine but a1 asks for more than it holds: nothing is written
        order_links.confirm_form(conn, {"confirm": ["a2", "a1"], f"part_a1_{e}": ["401"]})
    with pytest.raises(ValueError):
        order_links.confirm_form(conn, {"confirm": ["a1"], f"part_a1_{e}": ["abc"]})
    assert conn.execute("SELECT COUNT(*) FROM order_link").fetchone()[0] == 0
    order_links.confirm_form(conn, {"confirm": ["a1"], "to_a1": [str(e)]})
    order_links.close(conn, e, "complete", "enough")
    assert order_links.progress(conn, "answer", 1)["closed"]["reason"] == "complete"
    assert order_links.proposals(conn)["rows"][0]["options"] == []  # a2 is no longer offered the closed decision
    with pytest.raises(ValueError):
        order_links.link(conn, "a2", {e: Decimal(100)})
    order_links.unlink(conn, conn.execute("SELECT link_id FROM order_link").fetchone()[0])
    assert order_links.progress(conn, "answer", 1)["executed"] == 0


def test_an_execution_above_the_suggested_amount_or_followed_too_long_is_flagged(tmp_path):
    conn = _account(tmp_path, {"AAA": "500"})
    _follow(conn, 1, "AAA", "100", at="2026-09-01T08:00:00+00:00")
    _order(conn, "a1", "2026-11-13T09:00:00Z", "BUY", "106")
    order_links.confirm_form(conn, {"confirm": ["a1"], "to_a1": ["1"]})
    p = order_links.progress(conn, "answer", 1)
    assert p["over"] and p["stale"] and p["left"] == 0  # 106 against 100 (tolerance 5 %), open for months


def test_done_on_a_priority_of_a_review_follows_the_order_python_suggested(tmp_path, monkeypatch):
    conn, pack = _review(tmp_path, monkeypatch)
    a = _give(conn, pack, _obj(pack, {ISIN["AAA"]: ("TRIM", "medium")}, [(ISIN["AAA"], "TRIM")]), "Claude")
    research_answer.record_decision(conn, a["answer_id"], "not_done", "", ISIN["AAA"])
    research_answer.record_decision(conn, a["answer_id"], "done", "", ISIN["AAA"])
    assert conn.execute("SELECT COUNT(*) FROM execution").fetchone()[0] == 1  # only a "Done" follows an order
    ex = research_answer.view(conn, pack["pack_id"])["answers"][0]["decisions"][0]["execution"]
    assert (ex["side"], ex["suggested"], ex["executed"]) == ("SELL", Decimal(HELD["AAA"]) - Decimal(350), 0)  # 30 % held, aims at 3.5 %
    research_answer.delete_answer(conn, a["answer_id"])
    assert conn.execute("SELECT COUNT(*) FROM execution").fetchone()[0] == 0
