import pandas as pd
from test_screening import NOW, profile, stock

from investment_buddy import db, screener
from investment_buddy.paging import page_of, sort_choice


def frame():
    return pd.DataFrame({"name": ["Beta", "alpha", "Gamma", "Delta", "Eps"], "sector": ["Tech", "Tech", None, "Energy", "Tech"],
                         "score": [0.5, None, 0.9, 0.1, 0.7], "in_ig": [True, None, False, True, False]})


def test_search_sort_and_cut_work_on_the_whole_table():
    f = frame()
    p = page_of(f, 2, sort="score", ascending=False)
    assert [r["name"] for r in p["rows"]] == ["Gamma", "Eps"] and p["pages"] == 3 and p["matched"] == 5
    assert [r["name"] for r in page_of(f, 2, sort="score", ascending=False, page=2)["rows"]] == ["alpha"]  # missing score goes last
    found = page_of(f, 10, q="TECH", search=("name", "sector"), sort="name")
    assert [r["name"] for r in found["rows"]] == ["alpha", "Beta", "Eps"] and found["total"] == 5  # case-insensitive, sorted without case
    assert page_of(f, 2, page=99)["page"] == 2 and page_of(f, 2, page=-4)["page"] == 0  # a page out of range is brought back
    assert page_of(f, 2, sort="no such column; drop")["sort"] == "" and page_of(f, 2, q="zzz", search=("name",))["rows"] == []
    assert [r["name"] for r in page_of(f, 5, sort="in_ig")["rows"]] == ["Gamma", "Eps", "Beta", "Delta", "alpha"]  # False, True, unknown last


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


def test_a_header_clicked_again_reverses_the_sort():
    assert sort_choice("score", "", "asc") == ("score", True)  # a new column starts ascending
    assert sort_choice("score", "score", "asc") == ("score", False) and sort_choice("score", "score", "desc") == ("score", True)
    assert sort_choice("", "score", "desc") == ("score", False)  # a page change or a search keeps the sort
