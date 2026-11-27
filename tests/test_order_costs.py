from datetime import datetime
from decimal import Decimal as D

from test_sizing import ISIN, _account

from investment_buddy import config, order_costs, performance, sizing

YEAR = datetime.now().astimezone().year


def _order(conn, oid, at, side, size, cash, instrument="i0"):
    conn.execute("INSERT INTO executed_order VALUES (?, ?, ?, 'Alpha', ?, 'MARKET', ?, ?, NULL, 'f', 's')", (oid, at, instrument, side, size, cash))
    conn.commit()


def _ledger(conn, ref, at, category, type_, amount):
    conn.execute("INSERT INTO ledger_entry VALUES (?, ?, ?, ?, ?, ?, 'EUR', NULL, 'f', 's')", (ref, at, at, category, type_, amount))
    conn.commit()


def _sale(amount):
    return {"kind": "sell", "amount": D(amount)}


def test_a_sale_shows_the_gain_it_realizes_the_tax_it_adds_and_the_cash_left(tmp_path):
    conn = _account(tmp_path, {"AAA": "1000"})  # one unit worth 1,000
    _order(conn, "b1", "2025-06-01T10:00:00+00:00", "BUY", "2", "600")  # two units at 300 each
    c = order_costs.estimate(conn, ISIN["AAA"], _sale("500"))  # half of the position: cost 150
    assert (c["gain"], c["tax"], c["net"], c["book_cost_used"]) == (D(350), D("109.9"), D("390.1"), False)
    exit_ = sizing.suggest(conn, ISIN["AAA"], "Tech", "EXIT", "high")  # the whole position: cost 300
    assert (exit_["costs"]["gain"], exit_["costs"]["tax"]) == (D(700), D("219.8")) and sizing.suggest(conn, ISIN["AAA"], "Tech", "HOLD", "high")["costs"] is None


def test_a_loss_of_the_year_lowers_the_tax_of_the_sale_and_the_dividends_of_the_year_offset_it_too(tmp_path):
    conn = _account(tmp_path, {"AAA": "1000"})
    _order(conn, "b1", "2025-06-01T10:00:00+00:00", "BUY", "2", "600")
    _order(conn, "b2", f"{YEAR}-01-05T10:00:00+00:00", "BUY", "1", "500", "i1")
    _order(conn, "s2", f"{YEAR}-01-06T10:00:00+00:00", "SELL", "1", "200", "i1")  # a loss of 300 this year
    assert order_costs.estimate(conn, ISIN["AAA"], _sale("500"))["tax"] == D("15.7")  # 31.4 % of (350 - 300)
    _ledger(conn, "d1", f"{YEAR}-02-01T10:00:00+00:00", config.get().ledger.dividend_category, "CASH_DIVIDEND", "80")
    assert order_costs.estimate(conn, ISIN["AAA"], _sale("500"))["tax"] == D("40.82")  # the 80 of dividends cut the loss to 220: 31.4 % of (350 - 220)
    assert order_costs.estimate(conn, ISIN["AAA"], {"kind": "none", "amount": None}) is None


def test_a_purchase_shows_the_transaction_tax_only_where_the_instrument_was_bought_before(tmp_path):
    conn = _account(tmp_path, {"AAA": "1000"})
    _order(conn, "b1", "2025-06-01T10:00:00+00:00", "BUY", "1", "1000")
    _ledger(conn, "l1", "2025-06-01T10:00:02+00:00", "TRANSACTION", config.get().ledger.order_execution_type, "-1004")  # 0.4 % of tax
    seen = order_costs.estimate(conn, ISIN["AAA"], {"kind": "buy", "amount": D(500)})
    assert (seen["rate"], seen["fee"], seen["orders"]) == (D("0.004"), D(2), 1)
    assert order_costs.estimate(conn, ISIN["CCC"], {"kind": "buy", "amount": D(500)})["rate"] is None  # never bought: the rate is not guessed


def test_the_dividends_of_a_year_are_added_to_its_gains_and_offset_by_its_losses():
    rows = {r["year"]: r for r in performance.tax_years({2026: D(-100), 2028: D(100)}, {2026: D(50), 2027: D(10), 2028: D(40)})}
    assert (rows[2026]["tax"], rows[2026]["taxable"], rows[2026]["loss_left"]) == (0, -50, 50)  # 50 of dividends cut the loss to 50, carried
    assert (rows[2027]["tax"], rows[2027]["loss_used"], rows[2027]["loss_left"]) == (0, 10, 40)  # 10 of dividends use some of it
    assert (rows[2028]["taxable"], rows[2028]["loss_used"], rows[2028]["tax"]) == (140, 40, D("31.4"))  # 140 taxable, 40 offset, 100 taxed
    assert [r["tax"] for r in performance.tax_years({2026: D(300)})] == [D("94.2")]  # without dividends: as before
