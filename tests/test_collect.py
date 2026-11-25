import re
from decimal import Decimal

import pytest
from pydantic import ValidationError

from investment_buddy import config
from investment_buddy.collect import outcome


def _run(**over):
    t = {"login_required": False, "login_failed": False, "session_dropped": False, "error": None, "assets_pages": {0, 1}, "orders_pages": {0}, "orders_total_pages": 1,
         "orders_total": 1, "orders_known": set(), "orders_seen": {"a"}, "total_pages": 2, "history_seen": True, "full_history_seen": True, "ledger_seen": True, "instrument_ids": {},
         "details": set(),
         "watch_failed": 0, "watch_error": None, "instruments_failed": 0, "benchmark_failed": 0, "benchmark_missing": [], "benchmark_problems": [], "snapshots_new": 1, "ledger_new": 0, "problems": []}
    return outcome({**t, **over})


def test_run_outcomes():
    assert _run()[0] == "success"
    assert _run(login_required=True)[0] == "login_required"
    assert _run(login_failed=True)[0] == "login_failed"
    assert _run(assets_pages={0})[0] == "error"  # page 1 never arrived: no complete portfolio
    assert _run(snapshots_new=0)[0] == "error"  # captured but the parser stored nothing
    assert _run(ledger_seen=False)[0] == "partial" and _run(instruments_failed=2)[0] == "partial" and _run(benchmark_failed=1)[0] == "partial" and _run(watch_failed=1)[0] == "partial"
    kind, message = _run(full_history_seen=False)
    assert kind == "partial" and "MAXIMUM" in message
    assert "element intercepts" in _run(full_history_seen=False, range_error="TimeoutError: element intercepts pointer events")[1]
    kind, message = _run(orders_pages={0, 1}, orders_total_pages=3, orders_total=60)
    assert kind == "partial" and "2 of 3 pages" in message
    # first page fully stored already: nothing else to load, the run is complete without the other pages
    assert _run(orders_pages={0}, orders_total_pages=3, orders_total=45, orders_known={*"abcdefghijklmnopqrstuvwxyz"} | set(map(str, range(19))), orders_seen={"a"})[0] == "success"
    # stored orders do not cover what IG lists (an earlier run stopped early): keep scrolling, flag it if it stops
    assert _run(orders_pages={0}, orders_total_pages=3, orders_total=45, orders_known={"a", "b"}, orders_seen={"a"})[0] == "partial"
    kind, message = _run(ledger_seen=False, session_dropped=True)
    assert kind == "partial" and "ended the session" in message


def test_the_committed_config_is_valid():
    cfg = config.load()
    assert cfg.ig.pages.instrument.format(instrument_id="X").endswith("/X")
    assert re.match(cfg.ig.endpoints.assets, "/eu-investments-api-gateway/accounts/ACC/assets")
    assert not re.match(cfg.ig.endpoints.assets, "/eu-investments-api-gateway/accounts/ACC/assets/some-id")
    assert cfg.path("database").name == "investment.db" and cfg.parsing.value_tolerance == Decimal("0.001")


def test_a_broken_config_stops_at_startup(tmp_path):
    text = config.CONFIG_PATH.read_text(encoding="utf-8")
    bad = tmp_path / "config.yaml"
    for broken in (text.replace("^/eu-investments-api-gateway/accounts/[^/]+/assets$", "([unclosed"),  # invalid regex
                   text.replace("currency: EUR", "")):  # missing value
        bad.write_text(broken, encoding="utf-8")
        with pytest.raises(ValidationError):
            config.load(bad)


def test_env_file_parsing(tmp_path):
    env = tmp_path / ".env"
    env.write_text('# comment\nIG_EMAIL=me@example.com\nIG_PASSWORD="p#ss=w0rd"\n\nEMPTY=\n', encoding="utf-8")
    values = config.load_env(env)
    assert values["IG_EMAIL"] == "me@example.com" and values["IG_PASSWORD"] == "p#ss=w0rd" and values["EMPTY"] == ""
    assert config.load_env(tmp_path / "missing.env") == {}


def test_scheduled_run_retries_only_what_is_configured(monkeypatch):
    from investment_buddy import schedule

    def attempts_for(outcomes):
        calls = iter(outcomes)
        monkeypatch.setattr(schedule, "_attempt", lambda log: next(calls))
        monkeypatch.setattr(schedule, "_stamp", lambda outcome, attempts: seen.update(outcome=outcome, attempts=attempts))
        monkeypatch.setattr(schedule.time, "sleep", lambda s: None)
        monkeypatch.setattr(schedule, "SYNC_LOG_FILE", schedule.Path(__import__("os").devnull))
        schedule.run()
        return seen["attempts"], seen["outcome"]

    seen = {}
    monkeypatch.setattr(schedule._S, "retries", 2)  # the test does not depend on the owner's config values
    monkeypatch.setattr(schedule._S, "retry_outcomes", ["error"])
    assert attempts_for(["error", "error", "success"]) == (3, "success")
    assert attempts_for(["error"] * 5) == (3, "error")  # 2 retries at most, then the alert stays
    assert attempts_for(["login_failed"]) == (1, "login_failed")  # a rejected login is not retried by default
