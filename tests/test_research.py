import json
import re
import typing
from datetime import date, datetime, timedelta, timezone

import pandas as pd
import pytest
from pydantic import BaseModel, ValidationError
from test_screening import stock

from investment_buddy import collect, config, db, ig_catalog, indicators, research, research_answer, research_models, screener, watchlist

AT = "2026-11-25T10:00:00+00:00"
ISIN = "US0000000001"


def _ig(conn, isin=ISIN, days=300, last=50.0, end=date(2026, 11, 24), instrument_id="ig-aaa"):
    """The stock found on IG, with `days` daily bars rising to `last` (a close of 60 % of it at the start)."""
    watchlist.add(conn, isin, "NASDAQ:AAA", "Alpha", "manual")
    watchlist.record_search(conn, isin, "found", {"id": instrument_id, "name": "Alpha", "type": "SHARES", "chart_symbol": "TRADEGATE:AAA"})
    fetch = conn.execute("INSERT INTO price_fetch (instrument_id, symbol, captured_at_utc, bar_count, first_bar_date, last_bar_date, source_file, source_sha256) "
                         "VALUES (?, 'TRADEGATE:AAA', ?, ?, ?, ?, 'f', 'h')", (instrument_id, AT, days, (end - timedelta(days=days - 1)).isoformat(), end.isoformat())).lastrowid
    for i in range(days):
        c = last * (0.6 + 0.4 * i / (days - 1))
        conn.execute("INSERT INTO price_bar VALUES (?, ?, ?, ?, ?, ?, '0', ?)", (instrument_id, (end - timedelta(days=days - 1 - i)).isoformat(),
                                                                                f"{c:.2f}", f"{c * 1.01:.2f}", f"{c * 0.99:.2f}", f"{c:.2f}", fetch))
    conn.commit()


def _capture(conn, quality=2.0, ig=True):
    rows = [{**stock("NASDAQ:AAA", quality, close=50, market_cap_basic=5e9), "name": "AAA", "description": "Alpha Inc.", "currency": "USD", "isin": ISIN},
            {**stock("NASDAQ:BBB", market_cap_basic=6e9), "name": "BBB", "isin": "US0000000002"}, {**stock("NYSE:CCC", market_cap_basic=9e10), "name": "CCC", "isin": "US0000000003"},
            {**stock("NYSE:DDD", sector="Health"), "name": "DDD", "isin": "US0000000004"}]  # `name` is the symbol, as TradingView gives it
    screener.store(conn, pd.DataFrame(rows), {}, AT)
    if ig:
        _ig(conn)


def _hold(conn):
    conn.execute("INSERT INTO instrument VALUES ('i1', 'Alpha', 'AAA', ?, 'SHARES', NULL)", (ISIN,))
    sid = conn.execute("INSERT INTO snapshot (captured_at_utc, currency, positions_value, total_pnl_amount, total_pnl_ratio, position_count, "
                       "source_digest, sources, total_value) VALUES (?, 'EUR', '9000', '0', '0', 1, 'd', '[]', '10000')", (AT,)).lastrowid
    conn.execute("INSERT INTO position VALUES (?, 'i1', '2.5', '200', '151', '377.5', '500', '122.5', '0.32', ?)", (sid, AT))
    conn.commit()


def test_the_pack_holds_the_capture_the_peers_and_the_position_and_its_id_is_stable(tmp_path):
    conn = db.connect(tmp_path / "t.db")
    _capture(conn)
    _hold(conn)
    pack = research.build_pack(conn, "NASDAQ:AAA")
    assert pack["held"] and "| close | 50.00 |" in pack["text"] and "- price: close 50.00 EUR on 2026-11-24 (IG, TRADEGATE:AAA)" in pack["text"]
    assert research.pack_price(pack["text"]) == (50.0, "EUR", "2026-11-24")
    assert "high_52w" in pack["missing"] and "change_6m" not in pack["missing"]  # 300 days of history: no 52-week figure, and it says so
    assert "No screen was applied" in pack["text"] and "screen rank" not in pack["text"]  # a profile is optional
    position = pack["text"].split("## Position")[1].split("## Benchmark")[0]
    assert "weight 5.0 %" in position and "151" not in position  # the cost basis stays out of the judgment
    peers = pack["text"].split("## Peers")[1].split("## Position")[0]
    assert peers.index("NASDAQ:BBB") < peers.index("NYSE:CCC") and "NYSE:DDD" not in peers  # same sector and country, closest size first
    assert research.build_pack(conn, isin=ISIN)["pack_id"] == pack["pack_id"]  # the same data has the same id, by ticker or by ISIN
    assert research.store(conn, pack) and not research.store(conn, pack)  # insert-only
    assert research.build_pack(conn, "aaa")["pack_id"] == pack["pack_id"]  # the bare symbol is enough
    screened = research.build_pack(conn, "aaa", profile="default")
    assert "Profile: default" in screened["text"] and "screen rank" in screened["text"] and screened["pack_id"] != pack["pack_id"]
    with pytest.raises(ValueError):
        research.build_pack(conn, "NYSE:NOPE")


def _types(annotation):
    yield annotation
    for arg in typing.get_args(annotation):
        yield from _types(arg)


def _fields(model) -> set[str]:
    names = set()
    for name, f in model.model_fields.items():
        names.add(name)
        for t in _types(f.annotation):
            if isinstance(t, type) and issubclass(t, BaseModel):
                names |= _fields(t)
    return names


def test_the_example_of_the_prompt_follows_the_contract_and_the_contract_names_every_field(tmp_path):
    conn = db.connect(tmp_path / "t.db")
    _capture(conn)
    pack = research.build_pack(conn, "NASDAQ:AAA")
    example = re.search(r"```json\n(.*?)\n```", pack["prompt"], re.S).group(1)
    answer = research_models.DeepDiveAnswer.model_validate_json(example)
    assert answer.pack_id == pack["pack_id"] and answer.result.forecast.horizon_months == config.get().research.horizon_months
    contract = pack["prompt"].split("# Output contract")[1].split("# Example")[0]
    assert not [n for n in _fields(research_models.DeepDiveAnswer) if not re.search(rf"\b{n}:", contract)]
    bad = json.loads(example)
    bad["result"]["forecast"]["scenarios"][0]["p"] = 0.5  # the probabilities now add up to 1.25
    with pytest.raises(ValidationError):
        research_models.DeepDiveAnswer.model_validate(bad)
    bad = json.loads(example)
    bad["result"]["decision"]["action"] = "AVOID"  # a price to buy at makes no sense for AVOID
    with pytest.raises(ValidationError):
        research_models.DeepDiveAnswer.model_validate(bad)


def test_migrations_from_13_add_the_research_tables(tmp_path):
    conn = db.connect(tmp_path / "t.db")
    conn.execute("DROP TABLE research_pack")
    conn.execute("PRAGMA user_version = 13")
    conn.close()
    conn = db.connect(tmp_path / "t.db")
    assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION and conn.execute("SELECT COUNT(*) FROM research_pack").fetchone()[0] == 0



def _stored(tmp_path, quality=0.5, profile=None):
    conn = db.connect(tmp_path / "t.db")
    _capture(conn, quality)  # the cheapest of its peers: the screen keeps it
    pack = research.build_pack(conn, "NASDAQ:AAA", profile=profile)
    research.store(conn, pack)
    return conn, pack, json.loads(re.search(r"```json\n(.*?)\n```", pack["prompt"], re.S).group(1))


def _reply(obj, before="Let me think first.\n"):
    return f"{before}```json\n{json.dumps(obj)}\n```\nHope this helps."


def _answer(conn, pack, obj, text=None):
    answer_id = research_answer.store_answer(conn, pack["pack_id"], text or _reply(obj), "Test model")
    return next(a for a in research_answer.view(conn, pack["pack_id"])["answers"] if a["answer_id"] == answer_id)


def test_a_reply_is_read_from_its_last_json_block_and_repaired_where_it_can_be(tmp_path):
    conn, pack, obj = _stored(tmp_path)
    obj["result"]["evidence"][0]["src"] = []  # a fact nobody sourced
    obj["result"]["decision"]["kill_criteria"][1] = {"field": "mystery_ratio", "op": ">", "value": 3, "why": "x"}  # not a field of the pack
    noise = _reply({"not": "the answer"}, "An earlier block:\n") + "\n"
    a = _answer(conn, pack, obj, noise + _reply(obj))
    assert a["valid"] and len(a["warnings"]) == 2
    assert a["card"]["evidence"][0]["kind"] == "hypothesis"  # a fact without a source is not a fact
    assert a["card"]["kill"][1]["manual"].startswith("mystery_ratio > 3") and a["card"]["kill"][1]["met"] is None


def test_a_wrong_reply_is_kept_with_its_problems_and_a_repair_prompt(tmp_path):
    conn, pack, obj = _stored(tmp_path)
    assert not _answer(conn, pack, obj, "no json here")["valid"]
    assert not _answer(conn, pack, obj, '```json\n{"a": \n```')["valid"]
    bad = json.loads(json.dumps(obj))
    bad["pack_id"] = "0" * 16
    bad["result"]["forecast"]["scenarios"][2]["price"] = 5000  # 100 times the close: another currency or a typo
    bad["result"]["evidence"][1]["src"] = ["s9"]
    a = _answer(conn, pack, bad)
    assert not a["valid"] and len(a["errors"]) == 3 and a["repair"].count("\n- ") == 3
    assert "pack_id" in a["errors"][0] and "s9" in a["errors"][1] and "out of range" in a["errors"][2]
    assert conn.execute("SELECT COUNT(*) FROM research_response").fetchone()[0] == 3  # nothing is lost, valid or not
    with pytest.raises(ValueError):
        research_answer.record_decision(conn, a["answer_id"], "done", "")  # a decision answers a valid answer only


def test_the_card_uses_pythons_figures_and_the_guardrails_lower_a_buy(tmp_path):
    conn, pack, obj = _stored(tmp_path)
    r = obj["result"]
    r["decision"].update(action="BUY", max_buy_price=60.0, conviction="high")
    r["decision"]["kill_criteria"][0] = {"field": "close", "op": "<", "value": 60, "why": "x"}
    r["forecast"].update(p_beat_benchmark=0.7)
    for s, price in zip(r["forecast"]["scenarios"], (40, 55, 70)):
        s["price"] = price
    c = _answer(conn, pack, obj)["card"]
    assert c["expected_price"] == pytest.approx(55) and c["expected_return"] == pytest.approx(10) and c["reward_risk"] == pytest.approx(2)
    assert c["python_action"] == "BUY" and not c["reasons"]  # nothing stops it
    assert any("kill criterion" in f for f in c["flags"])  # the close of 50 is already below 60
    r["decision"]["max_buy_price"] = 45.0
    r["forecast"].update(p_beat_benchmark=0.4)
    for s, price in zip(r["forecast"]["scenarios"], (30, 40, 60)):
        s["price"] = price  # expected 42.5 against a close of 50
    c = _answer(conn, pack, obj)["card"]
    assert c["action"] == "BUY" and c["python_action"] == "WATCH" and len(c["reasons"]) == 3
    r["decision"]["action"] = "WATCH"
    assert _answer(conn, pack, obj)["card"]["python_action"] == "WATCH"  # only BUY and ADD are lowered


def test_the_owner_answers_with_a_journal_that_keeps_every_reply(tmp_path):
    conn, pack, obj = _stored(tmp_path)
    a = _answer(conn, pack, obj)
    research_answer.record_decision(conn, a["answer_id"], "not_done", "too expensive today")
    research_answer.record_decision(conn, a["answer_id"], "done", "")
    with pytest.raises(ValueError):
        research_answer.record_decision(conn, a["answer_id"], "maybe", "")
    shown = research_answer.view(conn, pack["pack_id"])["answers"][0]["decisions"]
    assert [d["choice"] for d in shown] == ["done", "not_done"]  # newest first, none erased
    assert research_answer.packs(conn)[0]["answers"] == 1


def test_every_limit_the_validator_enforces_is_written_in_the_prompt(tmp_path):
    """A limit the model cannot see refuses a good answer for nothing (found_value was cut at 60 characters, the prompt said nothing)."""
    conn = db.connect(tmp_path / "t.db")
    _capture(conn)
    contract = research.build_pack(conn, "NASDAQ:AAA")["prompt"].split("# Output contract")[1].split("# Example")[0]
    limits = set()

    def walk(node, name=""):
        if isinstance(node, dict):
            for key in ("maxLength", "maxItems"):
                if key in node and name:
                    limits.add((name, node[key]))
            for key, child in node.get("properties", {}).items():
                walk(child, key)
            if "items" in node:
                walk(node["items"], name)  # a list of texts: the limit of its items belongs to the list's name
            for sub in node.get("anyOf", []) + node.get("allOf", []):
                walk(sub, name)
            for sub in node.get("$defs", {}).values():
                walk(sub)

    walk(research_models.DeepDiveAnswer.model_json_schema())
    exempt = ("contract", "pack_id", "currency", "scenarios")  # values the prompt gives exactly, and a fixed triple
    missing = sorted((n, v) for n, v in limits if n not in exempt and not re.search(rf"\b{n}\??: [^\n]*?(<=|\.\.){v}\b", contract))
    assert not missing, missing


def test_a_stock_without_ig_prices_has_no_pack_and_says_why(tmp_path):
    conn = db.connect(tmp_path / "t.db")
    _capture(conn, ig=False)
    with pytest.raises(research.NoIgPrices, match="not in the watchlist") as e:
        research.build_pack(conn, "NASDAQ:AAA")
    assert e.value.addable and e.value.isin == ISIN and e.value.ticker == "NASDAQ:AAA"
    watchlist.add(conn, ISIN, "NASDAQ:AAA", "Alpha", "research")
    with pytest.raises(research.NoIgPrices, match="no Sync has searched") as e:
        research.build_pack(conn, "NASDAQ:AAA")
    assert not e.value.addable
    watchlist.record_search(conn, ISIN, "not_found")
    with pytest.raises(research.NoIgPrices, match="does not offer"):
        research.build_pack(conn, "NASDAQ:AAA")
    watchlist.record_search(conn, ISIN, "found", {"id": "ig-aaa", "name": "Alpha", "type": "SHARES", "chart_symbol": "TRADEGATE:AAA"})
    with pytest.raises(research.NoIgPrices, match="prices were not fetched"):
        research.build_pack(conn, "NASDAQ:AAA")


def test_the_price_figures_come_from_the_bars_and_are_missing_where_the_history_is_too_short():
    bars = [{"day": date(2026, 1, 1) + timedelta(days=i), "high": 10.0 + i + 1, "low": 10.0 + i - 1, "close": 10.0 + i} for i in range(100)]
    f = indicators.figures(bars)
    assert f["close"] == 109.0 and f["change_1d"] == pytest.approx((109 / 108 - 1) * 100) and f["change_1m"] == pytest.approx((109 / 79 - 1) * 100)
    assert f["sma50"] == pytest.approx(sum(10.0 + i for i in range(50, 100)) / 50)
    assert f["sma200"] is None and f["high_52w"] is None and f["change_1y"] is None and f["change_6m"] is None  # nothing is extrapolated
    assert f["change_ytd"] is None  # no bar before 1 January
    assert f["rsi14"] == 100.0 and f["volatility_21d"] > 0  # only rises: no loss at all
    assert indicators.figures([])["close"] is None
    thin = bars[:20] + bars[90:]  # a venue that did not trade for 70 days: the closest bar before the one-month date is 50 days away
    assert indicators.figures(thin)["change_1m"] is None and indicators.figures(thin)["change_1w"] is not None


def test_the_guardrail_of_the_screen_applies_only_when_a_screen_was_chosen(tmp_path):
    conn, pack, obj = _stored(tmp_path, quality=2.0, profile="default")  # the dearest of its peers: the default screen rejects it
    obj["result"]["decision"].update(action="BUY", max_buy_price=60.0)
    for s, price in zip(obj["result"]["forecast"]["scenarios"], (40, 55, 70)):
        s["price"] = price
    obj["result"]["forecast"].update(p_beat_benchmark=0.7)
    assert _answer(conn, pack, obj)["card"]["reasons"] == ["the stock no longer passes the screen"]
    conn2, pack2, obj2 = _stored(tmp_path / "other", quality=2.0)  # same stock, chosen without a screen
    obj2["result"]["decision"].update(action="BUY", max_buy_price=60.0)
    for s, price in zip(obj2["result"]["forecast"]["scenarios"], (40, 55, 70)):
        s["price"] = price
    obj2["result"]["forecast"].update(p_beat_benchmark=0.7)
    assert _answer(conn2, pack2, obj2)["card"]["reasons"] == []


def test_the_prices_of_an_answer_must_be_in_euros(tmp_path):
    conn, pack, obj = _stored(tmp_path)
    obj["result"]["forecast"]["currency"] = "USD"
    a = _answer(conn, pack, obj)
    assert not a["valid"] and "forecast.currency is USD" in a["errors"][0]


def test_a_pack_of_the_first_prompt_versions_is_still_judged_against_its_own_close(tmp_path):
    conn, pack, obj = _stored(tmp_path)
    old = research.pack_price(pack["text"])
    legacy = pack["text"].replace(f"- price: close {old[0]:.2f} EUR on {old[2]} (IG, TRADEGATE:AAA)" + chr(10), "")  # no price line: the text of a version 1 or 2 pack
    conn.execute("UPDATE research_pack SET pack_text = ?, contract = 'deep_dive/2' WHERE pack_id = ?", (legacy, pack["pack_id"]))
    obj["contract"] = "deep_dive/2"
    obj["result"]["forecast"]["currency"] = "USD"  # the listing currency, as the old prompt asked
    a = _answer(conn, pack, obj)
    assert a["valid"] and a["card"]["close"] == 50  # the close of the capture the pack was built from


def test_the_owner_can_delete_an_answer_or_a_whole_pack_and_nothing_else_goes(tmp_path):
    conn, pack, obj = _stored(tmp_path)
    keep = _answer(conn, pack, obj)["answer_id"]
    drop = _answer(conn, pack, obj)["answer_id"]
    research_answer.record_decision(conn, drop, "done", "x")
    research_answer.record_decision(conn, keep, "not_done", "y")
    assert research_answer.delete_answer(conn, drop) == pack["pack_id"] and research_answer.delete_answer(conn, drop) is None
    assert [a["answer_id"] for a in research_answer.view(conn, pack["pack_id"])["answers"]] == [keep]
    assert conn.execute("SELECT COUNT(*) FROM decision").fetchone()[0] == 1  # only the decision on the deleted answer went with it
    assert research_answer.delete_pack(conn, pack["pack_id"]) and not research_answer.delete_pack(conn, pack["pack_id"])
    assert [conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("research_pack", "research_response", "decision")] == [0, 0, 0]
    assert conn.execute("SELECT COUNT(*) FROM price_bar").fetchone()[0] > 0 and watchlist.isins(conn)  # IG's prices and the watchlist are untouched


def test_a_text_or_a_list_over_its_limit_is_flagged_and_the_answer_is_kept_whole(tmp_path):
    conn, pack, obj = _stored(tmp_path)
    r = obj["result"]
    r["pre_mortem"] = "p" * 400  # the limit is 300
    r["risks"] = [{"text": "r" * 250, "p": "low", "impact": "low", "src": []}] * 6  # 6 risks of 250 characters: 5 and 200 allowed
    r["decision"]["why"] = "w" * 500
    a = _answer(conn, pack, obj)
    assert a["valid"] and not a["errors"]
    assert len(a["card"]["pre_mortem"]) == 400 and len(a["card"]["risks"]) == 6 and len(a["card"]["why"]) == 500  # nothing is cut
    flags = chr(10).join(a["warnings"])
    for expected in ("result.pre_mortem: 400 characters, 300 allowed", "result.risks: 6 items, 5 allowed", "result.risks.5.text: 250 characters, 200 allowed",
                     "result.decision.why: 500 characters, 400 allowed"):
        assert expected in flags
    r["decision"]["kill_criteria"] = []  # a structural defect is still refused
    assert not _answer(conn, pack, obj)["valid"]


def test_the_models_already_used_are_offered_most_recent_first(tmp_path):
    conn, pack, obj = _stored(tmp_path)
    for label in ("Claude Opus", "ChatGPT", "Claude Opus", ""):
        research_answer.store_answer(conn, pack["pack_id"], _reply(obj), label)
    assert research_answer.models(conn) == ["Claude Opus", "ChatGPT"]  # an empty name is stored as n/a and not offered
    assert research_answer.view(conn, pack["pack_id"])["models"] == ["Claude Opus", "ChatGPT"]


def _cat(i, name, code):
    return {"id": f"id-{i}", "name": name, "tickerCode": code, "sectors": [], "countries": [], "dividendTreatment": None, "logoURL": None}


UUID = "5a9fc525-c671-4029-af7f-4e814e0c7c43"


def test_presence_in_the_ig_catalogue_is_yes_no_or_unknown(tmp_path):
    conn = db.connect(tmp_path / "t.db")
    assert ig_catalog.presence(conn, "AAA", "Alpha Inc.") == {"status": "unknown", "at": None}  # no catalogue yet: unknown is not "not at IG"
    ig_catalog.store(conn, "STOCK", [_cat(1, "Alpha Inc", "AAA"), _cat(2, "Other Corp", "ZZZ")], AT, 200)
    yes = ig_catalog.presence(conn, "aaa", "Alpha Incorporated")
    assert yes["status"] == "yes" and yes["ig_id"] == "id-1" and yes["type"] == "STOCK"
    assert ig_catalog.presence(conn, "AAA", "Beta Holdings")["status"] == "no"  # same code, another company
    assert ig_catalog.presence(conn, "AAA", None)["status"] == "no"
    assert ig_catalog.presence(conn, "AAA", "Alpha Inc", ("ETF",))["status"] == "unknown"  # no ETF catalogue captured


def test_the_watchlist_refuses_what_ig_does_not_list_and_shows_the_catalogue_on_read(tmp_path):
    conn = db.connect(tmp_path / "t.db")
    rows = [{**stock("NASDAQ:AAA"), "name": "AAA", "description": "Alpha Inc.", "isin": ISIN}]
    screener.store(conn, pd.DataFrame(rows), {}, AT)
    assert watchlist.add_checked(conn, ISIN, "NASDAQ:AAA", "Alpha", "manual")  # no catalogue captured: it cannot be checked, so it is not refused
    watchlist.remove(conn, ISIN)
    ig_catalog.store(conn, "STOCK", [_cat(9, "Zeta Corp", "ZZZ")], AT, 200)
    with pytest.raises(watchlist.NotAtIg, match="IG does not offer it"):
        watchlist.add_checked(conn, ISIN, "NASDAQ:AAA", "Alpha", "manual")
    assert not watchlist.isins(conn)
    assert watchlist.add_checked(conn, "US0000000099", None, "Unknown to every capture", "manual")  # in no TradingView capture: not checkable, not refused
    ig_catalog.store(conn, "STOCK", [_cat(1, "Alpha Inc", "AAA")], "2026-11-26T10:00:00+00:00", 200)  # a newer catalogue lists it
    assert watchlist.add_checked(conn, ISIN, "NASDAQ:AAA", "Alpha", "manual")
    by_isin = {i["isin"]: i["catalogue"]["status"] for i in watchlist.view(conn)["items"]}
    assert by_isin == {ISIN: "yes", "US0000000099": "unknown"}


def test_the_plan_of_a_pack_checks_the_captures_before_any_run_on_ig(tmp_path):
    conn = db.connect(tmp_path / "t.db")
    rows = [{**stock("NASDAQ:AAA"), "name": "AAA", "description": "Alpha Inc.", "isin": ISIN}]
    screener.store(conn, pd.DataFrame(rows), {}, AT)
    with pytest.raises(ValueError, match="never captured"):  # nothing tells IG's id of the stock
        research.plan(conn, "AAA", None)
    ig_catalog.store(conn, "STOCK", [_cat(9, "Zeta Corp", "ZZZ")], AT, 200)
    with pytest.raises(research.NotAtIg, match="IG does not offer it"):  # no run on IG for a stock IG does not list
        research.plan(conn, "AAA", None)
    with pytest.raises(ValueError, match="not in the latest stock capture"):
        research.plan(conn, "NOPE", None)
    ig_catalog.store(conn, "STOCK", [{**_cat(1, "Alpha Inc", "AAA"), "id": UUID}], "2026-11-26T10:00:00+00:00", 200)
    plan = research.plan(conn, "AAA", None)
    assert plan["instrument_id"] == UUID and not plan["fresh"] and plan["last"] is None  # IG's id comes from the catalogue: no search is needed
    argv = research.capture_argv(plan)
    assert argv[:4] == ["-m", "investment_buddy.collect", "--instrument", UUID] and ISIN in argv
    with pytest.raises(ValueError):
        research.capture_argv({**plan, "instrument_id": "x; rm -rf"})  # what reaches a command line is checked
    _ig(conn, ISIN, instrument_id=UUID)  # found, with bars of an old fetch
    assert not research.plan(conn, "AAA", None)["fresh"] and research.plan(conn, "AAA", None)["last"] == "2026-11-25"
    conn.execute("UPDATE price_fetch SET captured_at_utc = ?", (datetime.now(timezone.utc).isoformat(),))
    assert research.plan(conn, "AAA", None)["fresh"]  # today's prices are stored: the pack is built without contacting IG


def test_the_outcome_of_the_short_run_says_what_went_wrong():
    t = {"login_failed": False, "login_required": False, "error": None, "isin_mismatch": None, "session_dropped": False, "range_error": None,
         "benchmark_bars_new": 3}
    assert collect.instrument_outcome(t, True, "US1") == ("ok", "3 new daily bar(s) stored.")
    assert collect.instrument_outcome({**t, "isin_mismatch": "US2"}, False, "US1")[0] == "isin_mismatch"  # the catalogue match was wrong: nothing is recorded
    assert collect.instrument_outcome(t, False, "US1")[0] == "no_bars"
    assert collect.instrument_outcome({**t, "login_required": True}, False, "US1")[0] == "login_required"
    assert collect.instrument_outcome({**t, "error": "boom"}, True, "US1") == ("error", "boom")


def test_the_page_reads_the_status_of_its_own_run_and_not_an_older_one(tmp_path, monkeypatch):
    from investment_buddy.web import app as web
    status, log = tmp_path / "s.json", tmp_path / "s.log"
    monkeypatch.setattr(web.captures, "INSTRUMENT_STATUS_FILE", status)
    monkeypatch.setattr(web.captures, "INSTRUMENT_LOG_FILE", log)
    monkeypatch.setattr(web, "instrument_proc", None)
    monkeypatch.setattr(web, "instrument_job", {"id": "i1", "ticker": "X:A", "profile": "", "started": "2026-11-26T10:00:00+00:00"})
    status.write_text(json.dumps({"instrument_id": "i1", "started_at_utc": "2026-11-26T09:00:00+00:00", "state": "finished", "outcome": "ok", "message": "old"}))
    log.write_text("Traceback: the process died before it wrote a status")
    state = web.instrument_state()
    assert state["state"] == "done" and not state["ok"] and "died" in state["message"]  # the status of an earlier run is not this run's
    status.write_text(json.dumps({"instrument_id": "i1", "started_at_utc": "2026-11-26T10:00:05+00:00", "state": "finished", "outcome": "ok", "message": "3 new"}))
    assert web.instrument_state() == {"state": "done", "step": "done", "ok": True, "message": "3 new"}


def test_the_company_name_is_read_from_the_pack_text():
    from investment_buddy import research_answer
    assert research_answer.pack_name("Pack (x)\n- instrument: Fair Isaac Corporation (NYSE:FICO, US3032501047)\n- held: no") == "Fair Isaac Corporation"
    assert research_answer.pack_name("- instrument: Foo (Bar) Inc (NYSE:FOO, no ISIN)") == "Foo (Bar) Inc"
    assert research_answer.pack_name("a portfolio review pack") is None
