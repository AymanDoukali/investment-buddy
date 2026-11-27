from investment_buddy import progress

ORDER = [("portfolio", "Portfolio"), ("transactions", "Transactions"), ("instrument", "Instruments"), ("IG search", "Search"), ("importing", "Saving")]


def states(step):
    return [(s["state"], s["detail"]) for s in progress.steps(ORDER, step)]


def test_the_steps_before_the_current_one_are_done_and_a_counter_belongs_to_the_current_one():
    assert states("transactions") == [("done", None), ("current", None), ("todo", None), ("todo", None), ("todo", None)]
    assert states("instrument 3/12") == [("done", None), ("done", None), ("current", "3/12"), ("todo", None), ("todo", None)]
    assert states("IG search 2")[3] == ("current", "2")


def test_a_step_that_is_not_listed_marks_nothing():
    assert {s for s, _ in states("starting")} == {"todo"} and {s for s, _ in states("logging in")} == {"todo"}
