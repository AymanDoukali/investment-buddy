from decimal import Decimal

from test_research import AT, _capture

from investment_buddy import db, sizing

ISIN = {"AAA": "US0000000001", "BBB": "US0000000002", "CCC": "US0000000003", "DDD": "US0000000004"}  # AAA, BBB, CCC: Tech; DDD: Health (test_research._capture)


def _account(tmp_path, held: dict[str, str], total="10000"):
    """A database with the four stocks of test_research and an account of `total` euros holding {symbol: value}."""
    conn = db.connect(tmp_path / "t.db")
    _capture(conn, ig=False)
    sid = conn.execute("INSERT INTO snapshot (captured_at_utc, currency, positions_value, total_pnl_amount, total_pnl_ratio, position_count, source_digest, "
                       "sources, total_value) VALUES (?, 'EUR', ?, '0', '0', ?, 'd', '[]', ?)",
                       (AT, str(sum(Decimal(v) for v in held.values())), len(held), total)).lastrowid
    for i, (symbol, value) in enumerate(held.items()):
        conn.execute("INSERT INTO instrument VALUES (?, ?, ?, ?, 'SHARES', NULL)", (f"i{i}", symbol, symbol, ISIN[symbol]))
        conn.execute("INSERT INTO position VALUES (?, ?, '1', '1', '1', '1', ?, '0', '0', ?)", (sid, f"i{i}", value, AT))
    conn.commit()
    return conn


def test_a_buy_aims_at_the_target_weight_and_is_limited_by_the_cash_the_caps_and_the_minimum(tmp_path):
    conn = _account(tmp_path, {"BBB": "2200"})  # 22 % of the account in Tech, 7,800 euros of cash
    buy = sizing.suggest(conn, ISIN["DDD"], "Health", "BUY", "high")  # a new stock, high conviction: BBB (22 %) already holds the place above 10 %, so 10 % of 10,000
    assert (buy["kind"], buy["amount"], buy["note"], buy["weight_after"]) == ("buy", Decimal(1000), "to reach the target weight", 10.0)
    assert sizing.suggest(conn, ISIN["DDD"], "Health", "BUY", "medium")["amount"] == Decimal(350)  # 3.5 %
    tech = sizing.suggest(conn, ISIN["CCC"], "Tech", "BUY", "high")  # the sector has 22 %: room for 3 % only (cap 25 %)
    assert tech["amount"] == Decimal(300) and tech["note"] == "capped by the maximum weight of the sector" and tech["sector_weight"] == 22.0
    low_cash = _account(tmp_path / "cash", {"DDD": "9700"})  # 300 euros of cash
    cash = sizing.suggest(low_cash, ISIN["CCC"], "Tech", "BUY", "high")
    assert cash["amount"] == Decimal(300) and cash["note"] == "capped by the available cash"
    tiny = _account(tmp_path / "tiny", {"DDD": "9995"})  # 5 euros of cash: under the minimum order of 10
    small = sizing.suggest(tiny, ISIN["CCC"], "Tech", "BUY", "high")
    assert small["kind"] == "none" and small["note"] == "below the minimum order"


def test_a_cap_already_exceeded_stops_new_buying_and_sells_nothing(tmp_path):
    conn = _account(tmp_path, {"BBB": "2700"})  # Tech is at 27 %, above the cap of 25 %
    blocked = sizing.suggest(conn, ISIN["CCC"], "Tech", "BUY", "high")
    assert blocked["kind"] == "none" and blocked["note"] == "the maximum weight of the sector is reached" and blocked["sector_weight"] == 27.0
    assert sizing.suggest(conn, ISIN["BBB"], "Tech", "HOLD", "high")["kind"] == "none"  # and the stock above the cap is not sold for it
    assert sizing.suggest(conn, ISIN["DDD"], "Health", "BUY", "high")["kind"] == "buy"  # another sector is open
    at_target = sizing.suggest(_account(tmp_path / "t", {"DDD": "1200"}), ISIN["DDD"], "Health", "ADD", "high")  # already 12 %
    assert at_target["kind"] == "none" and at_target["note"] == "already at or above the target weight"


def test_a_high_conviction_aims_at_the_cap_of_the_stock_and_only_one_stock_may_pass_10_percent(tmp_path):
    conn = _account(tmp_path, {"DDD": "1100"})  # DDD is the one stock above 10 %: it may go up to 12 %, no further
    add = sizing.suggest(conn, ISIN["DDD"], "Health", "ADD", "high")
    assert (add["amount"], add["weight_after"]) == (Decimal(100), 12.0)
    assert sizing.suggest(conn, ISIN["DDD"], "Health", "ADD", "medium")["note"] == "already at or above the target weight"  # a medium one stays at 3.5 %
    other = sizing.suggest(conn, ISIN["CCC"], "Tech", "BUY", "high")  # another stock may not follow: 10 % at most
    assert (other["amount"], other["weight_after"]) == (Decimal(1000), 10.0)
    free = _account(tmp_path / "free", {"DDD": "500"})  # nobody above 10 %: a new stock may take the top place
    assert sizing.suggest(free, ISIN["CCC"], "Tech", "BUY", "high")["amount"] == Decimal(1200)


def test_trim_sells_down_to_the_target_and_exit_sells_everything(tmp_path):
    conn = _account(tmp_path, {"AAA": "500", "DDD": "100"})
    trim = sizing.suggest(conn, ISIN["AAA"], "Tech", "TRIM", "medium")  # 5 % held, 3.5 % target: sell 150
    assert (trim["kind"], trim["amount"], trim["weight_after"]) == ("sell", Decimal(150), 3.5)
    assert sizing.suggest(conn, ISIN["DDD"], "Health", "TRIM", "medium")["note"] == "already at or below the target weight"  # 1 % held
    out = sizing.suggest(conn, ISIN["AAA"], "Tech", "EXIT", "low")
    assert (out["kind"], out["amount"], out["weight_after"]) == ("sell", Decimal("500.00"), 0.0)
    assert sizing.suggest(conn, ISIN["CCC"], "Tech", "EXIT", "low")["note"] == "no position to sell"
    assert sizing.suggest(conn, ISIN["AAA"], "Tech", "WATCH", "high")["note"] == "no order for this action"


def test_amounts_are_whole_euros_rounded_down_and_an_account_without_snapshot_gets_no_order(tmp_path):
    conn = _account(tmp_path, {"DDD": "100"}, total="3395.16")
    assert sizing.suggest(conn, ISIN["CCC"], "Tech", "BUY", "medium")["amount"] == Decimal(118)  # 3.5 % of 3,395.16 = 118.8
    empty = db.connect(tmp_path / "empty.db")
    assert sizing.suggest(empty, ISIN["CCC"], "Tech", "BUY", "high")["note"] == "no snapshot of the account yet"


def test_the_surer_the_model_is_of_a_sale_the_lower_the_weight_it_aims_at(tmp_path):
    conn = _account(tmp_path, {"AAA": "1000"})  # 10 % of the account
    assert sizing.suggest(conn, ISIN["AAA"], "Tech", "TRIM", "high")["amount"] == Decimal(800)  # down to 2 %
    assert sizing.suggest(conn, ISIN["AAA"], "Tech", "TRIM", "low")["amount"] == Decimal(500)  # down to 5 %: the model is not sure of the sale
    assert sizing.suggest(conn, ISIN["AAA"], "Tech", "ADD", "low")["kind"] == "none"  # BUY and ADD read the table the other way round: 2 % aimed, 10 % held
