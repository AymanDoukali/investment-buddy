import pandas as pd
from test_screening import NOW, profile, stock

from investment_buddy import db, screener
from investment_buddy.paging import page_of, parse_filters, parse_sorts, sort_choice


def frame():
    return pd.DataFrame({"name": ["Beta", "alpha", "Gamma", "Delta", "Eps"], "sector": ["Tech", "Tech", None, "Energy", "Tech"],
                         "score": [0.5, None, 0.9, 0.1, 0.7], "in_ig": [True, None, False, True, False]})


def test_search_sort_and_cut_work_on_the_whole_table():
    f = frame()
    p = page_of(f, 2, sorts=[("score", False)])
    assert [r["name"] for r in p["rows"]] == ["Gamma", "Eps"] and p["pages"] == 3 and p["matched"] == 5
    assert [r["name"] for r in page_of(f, 2, sorts=[("score", False)], page=2)["rows"]] == ["alpha"]  # missing score goes last
    found = page_of(f, 10, q="TECH", search=("name", "sector"), sorts=[("name", True)])
    assert [r["name"] for r in found["rows"]] == ["alpha", "Beta", "Eps"] and found["total"] == 5  # case-insensitive, sorted without case
    assert page_of(f, 2, page=99)["page"] == 2 and page_of(f, 2, page=-4)["page"] == 0  # a page out of range is brought back
    assert page_of(f, 2, sorts=[("no such column; drop", True)])["sorts_text"] == "" and page_of(f, 2, q="zzz", search=("name",))["rows"] == []
    assert [r["name"] for r in page_of(f, 5, sorts=[("in_ig", True)])["rows"]] == ["Gamma", "Eps", "Beta", "Delta", "alpha"]  # False, True, unknown last


def test_a_run_is_read_and_evaluated_once_per_capture(tmp_path):
    conn = db.connect(tmp_path / "t.db")
    df = pd.DataFrame([stock("X:AAA")])
    screener.store(conn, df, {}, "2026-11-25T10:00:00+00:00")
    run_id = conn.execute("SELECT MAX(run_id) FROM screener_run").fetchone()[0]
    assert screener.load_run(conn, run_id)[1] is screener.load_run(conn, run_id)[1]
    assert screener.evaluated(conn, run_id, profile(), NOW) is screener.evaluated(conn, run_id, profile(), NOW)
    other = db.connect(tmp_path / "u.db")  # another database with a run of the same number must not read this one's cache
    screener.store(other, pd.DataFrame([stock("X:BBB")]), {}, "2026-11-25T10:00:00+00:00")
    assert list(screener.load_run(other, 1)[1]["ticker"]) == ["X:BBB"]


def test_a_header_clicked_again_reverses_the_sort_and_shift_adds_a_criterion():
    assert sort_choice("score", "") == [("score", True)]  # a new column starts ascending
    assert sort_choice("score", "score:asc") == [("score", False)] and sort_choice("score", "score:desc") == [("score", True)]
    assert sort_choice("", "score:desc") == [("score", False)]  # a page change or a search keeps the sort
    assert sort_choice("name", "score:desc,sector:asc") == [("name", True)]  # a plain click on another header starts over
    assert sort_choice("name", "score:desc", extend=True) == [("score", False), ("name", True)]
    assert sort_choice("score", "score:desc,name:asc", extend=True) == [("score", True), ("name", True)]  # a criterion in use reverses its own way
    assert parse_sorts("a:asc,a:desc,b:sideways,:asc,c:desc") == [("a", True), ("c", False)]


def test_several_sort_criteria_apply_in_turn_and_filters_hold_together():
    f = frame()
    assert [r["name"] for r in page_of(f, 10, sorts=[("sector", True), ("score", False)])["rows"]] == ["Delta", "Eps", "Beta", "alpha", "Gamma"]
    got = page_of(f, 10, filters=[("score", ">=", "0.5"), ("sector", "contains", "TEC")], sorts=[("name", True)])
    assert [r["name"] for r in got["rows"]] == ["Beta", "Eps"] and got["total"] == 5 and got["n_filters"] == 2  # a missing score fails ">="
    assert [r["name"] for r in page_of(f, 10, filters=[("name", "is", "delta")])["rows"]] == ["Delta"]
    assert page_of(f, 10, filters=[("score", "=", "0.9")])["matched"] == 1
    assert page_of(f, 10, filters=[("nope", ">=", "1"), ("score", ">=", "abc"), ("score", "~", "1")])["matched"] == 5  # unusable filters are ignored
    made = page_of(f, 10, filters=[("rank", "<=", "1")], prepare=lambda d: d.assign(rank=d["score"].rank(ascending=False)))  # a column that prepare makes
    assert [r["name"] for r in made["rows"]] == ["Gamma"]
    assert parse_filters('[["score", ">=", 1]]') == [("score", ">=", "1")] and parse_filters("not json") == [] and parse_filters("") == []
