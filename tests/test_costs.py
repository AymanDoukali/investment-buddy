from decimal import Decimal as D

from investment_buddy import costs


def _order(oid, at, cash, size, direction="BUY", instrument="A"):
    return {"order_id": oid, "created_at_utc": at, "cash_amount": cash, "size": size, "direction": direction,
            "instrument_id": instrument, "instrument_name": instrument}


def test_orders_are_paired_with_their_ledger_entry_and_the_total_tax_is_exact():
    orders = [_order("o1", "2026-03-03T10:00:00+00:00", "10.00", "1", instrument="A"),
              _order("o2", "2026-03-03T10:00:01+00:00", "10.00", "1", instrument="B"),  # same amount, no tax on this one
              _order("o3", "2026-03-03T11:00:00+00:00", "12.00", "0.5", "SELL")]
    ledger = [{"reference_id": "l1", "booking_at_utc": "2026-03-03T10:00:03+00:00", "amount": "-10.04"},
              {"reference_id": "l2", "booking_at_utc": "2026-03-03T10:00:04+00:00", "amount": "-10.00"},
              {"reference_id": "l3", "booking_at_utc": "2026-03-03T11:00:02+00:00", "amount": "12.00"},
              {"reference_id": "far", "booking_at_utc": "2026-06-01T00:00:00+00:00", "amount": "-10.04"}]  # too late to be theirs
    paired = costs.pair_orders(orders, ledger)
    assert {k: v["reference_id"] for k, v in paired.items()}["o3"] == "l3"
    assert sorted(v["reference_id"] for v in paired.values()) == ["l1", "l2", "l3"]
    # two identical-looking orders: which one carries the 0.04 is a guess, the total never is
    assert sum(abs(D(paired[o["order_id"]]["amount"])) - D(o["cash_amount"]) for o in orders if o["direction"] == "BUY") == D("0.04")


def test_average_cost_includes_the_tax_and_a_sale_keeps_the_average():
    orders = [_order("b1", "t1", "10.00", "1"), _order("b2", "t2", "12.00", "1"),
              _order("s1", "t3", "9.00", "0.5", "SELL"), _order("b3", "t4", "6.00", "0.5")]
    fees = {"b1": {"paid": D("10.04"), "at": "2026-01-01T00:00:01+00:00"}, "b2": {"paid": D("12.00"), "at": "2026-01-01T00:00:02+00:00"},
            "s1": {"paid": D("9.00"), "at": "2026-01-01T00:00:03+00:00"}, "b3": {"paid": D("6.00"), "at": "2026-01-01T00:00:04+00:00"}}
    events = costs._replay(orders, fees, warnings := [])["A"]
    assert [(e["qty"], e["avg"]) for e in events] == [(D(1), D("10.04")), (D(2), D("11.02")), (D("1.5"), D("11.02")), (D(2), D("11.265"))]
    assert not warnings
