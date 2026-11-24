from datetime import date
from decimal import Decimal as D

from investment_buddy.positions_pnl import same_flows_in_etf


def _bar(day, open_, close):
    return {"day": date(2026, 1, day), "open": D(open_), "close": D(close)}


def test_same_flows_in_the_etf_buy_sell_and_cost():
    bars = [_bar(1, 9, 11), _bar(2, 19, 21), _bar(3, 30, 30)]  # prices 10, 20, 30 (mean of open and close)
    # buy 100 on day 1 at 10 with 1 % cost: 9.9 units; sell 40 on day 2 at 20: 2 units; 7.9 units left at 30
    gain = same_flows_in_etf([(date(2026, 1, 1), "BUY", D(100)), (date(2026, 1, 2), "SELL", D(40))], bars, D("0.01"))
    assert gain == D("7.9") * 30 + 40 - 100
    # a flow before the first bar cannot be priced: no figure rather than a wrong one
    assert same_flows_in_etf([(date(2025, 12, 1), "BUY", D(100))], bars, D("0.01")) is None
