from test_after_earnings import _advice, _example
from test_research import ISIN, _answer

from investment_buddy import after_earnings, research, results


def _update(conn, **changes):
    pack = after_earnings.build_pack(conn, ISIN)
    research.store(conn, pack)
    reply = _example(pack)
    reply["result"].update(changes)
    return pack, _answer(conn, pack, reply)


def test_the_page_lists_the_latest_update_of_each_stock_with_the_ones_it_replaced(tmp_path):
    conn = _advice(tmp_path)
    assert results.listing(conn) == {"due": [], "rows": [], "counts": {"intact": 0, "weakened": 0, "broken": 0}}  # no update yet, and no account to look at
    first, a = _update(conn)
    assert a["valid"]
    r = results.listing(conn)["rows"]
    assert [(x["ticker"], x["before"], x["said"], x["thesis"], x["guidance"], x["earlier"]) for x in r] == [("NASDAQ:AAA", "WATCH", "WATCH", "intact", "kept", [])]
    second, b = _update(conn, thesis_status="weakened")  # the first update is now the advice that is updated
    assert b["valid"] and second["pack_id"] != first["pack_id"]
    out = results.listing(conn)
    assert [(x["pack_id"], x["thesis"], [e["pack_id"] for e in x["earlier"]]) for x in out["rows"]] == [(second["pack_id"], "weakened", [first["pack_id"]])]
    assert out["counts"] == {"intact": 0, "weakened": 1, "broken": 0}
