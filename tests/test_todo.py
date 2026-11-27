from investment_buddy import todo

BRIEF = {
    "rules": [{"name": "A", "isin": "I1", "weight": 30.0, "flags": ["too big"]}],
    "reached": [{"name": "B", "isin": "I2", "entry": ["price < 10"], "kill": []}, {"name": "C", "isin": "I3", "entry": [], "kill": ["margin < 5"]}],
    "chances": [{"name": "D", "isin": "I4"}],
    "published": [{"name": "E", "isin": "I5", "date": "2026-11-26", "held": False, "refresh": True}],
    "todo": {"orders": 2, "triage": {"capture": "2026-11-27"}, "stale": [{"name": "F", "pack_id": 7, "age_days": 40}]},
}


def test_the_most_urgent_comes_first_and_every_line_is_counted_once():
    kinds = [i["kind"] for i in todo.items(BRIEF, {"count": 3, "total": "120.00"})]
    assert kinds == ["rule", "kill", "entry", "chance", "results", "credits", "orders", "triage", "stale"]


def test_the_checklist_needs_transactions_read_and_every_deposit_classified():
    steps = {s["key"]: s for s in todo.onboarding(True, True, None, False, False)}
    assert not steps["deposits"]["done"]  # nothing read yet is not "nothing to classify"
    assert todo.onboarding(True, True, 0, False, False)[2]["done"] and not todo.onboarding(True, True, 2, False, False)[2]["done"]
    assert [s["optional"] for s in todo.onboarding(False, False, None, False, False)] == [False, False, False, True, True]


def test_nothing_to_do_is_an_empty_list_and_credits_alone_still_count():
    assert todo.items(None, None) == []
    assert [i["kind"] for i in todo.items(None, {"count": 1, "total": "5.00"})] == ["credits"]
    assert todo.items(None, {"count": 0, "total": "0"}) == []
