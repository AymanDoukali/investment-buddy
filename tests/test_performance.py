from datetime import date
from decimal import Decimal as D

from investment_buddy import performance as p


def test_twr_ignores_the_deposit_and_xirr_matches_a_simple_case():
    pts = [(date(2026, 1, 1), D(100)), (date(2026, 1, 2), D(210)), (date(2026, 1, 3), D(231))]
    # day 2: 100 -> 210 with 100 deposited that day = +10 %; day 3: +10 %
    assert round(p.twr(pts, [(date(2026, 1, 2), D(100))]), 6) == 0.21
    # 100 in for exactly one year, 110 out: 10 % a year
    assert abs(p.xirr([(date(2025, 1, 1), D(100))], date(2026, 1, 1), D(110)) - 0.10) < 1e-6


def test_losses_offset_gains_and_carry_forward_then_expire():
    rows = p.tax_years({2026: D(-100), 2027: D(300), 2028: D(50)})
    r = p._T.rate
    assert rows[0]["tax"] == 0 and rows[0]["loss_left"] == 100 and rows[0]["credit_left"] == 100 * r
    assert rows[1]["loss_used"] == 100 and rows[1]["tax"] == 200 * r and rows[1]["loss_left"] == 0
    assert rows[2]["tax"] == 50 * r
    assert p.tax_years({2026: D(-100), 2038: D(50)})[1]["tax"] == 50 * r  # the loss is older than 10 years
