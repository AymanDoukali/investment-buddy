from investment_buddy import config
from investment_buddy.collect import outcome


def _run(**over):
    t = {"login_required": False, "login_failed": False, "session_dropped": False, "error": None, "assets_pages": {0, 1},
         "total_pages": 2, "history_seen": True, "ledger_seen": True, "instrument_ids": {}, "details": set(),
         "instruments_failed": 0, "snapshots_new": 1, "ledger_new": 0, "problems": []}
    return outcome({**t, **over})


def test_run_outcomes():
    assert _run()[0] == "success"
    assert _run(login_required=True)[0] == "login_required"
    assert _run(login_failed=True)[0] == "login_failed"
    assert _run(assets_pages={0})[0] == "error"  # page 1 never arrived: no complete portfolio
    assert _run(snapshots_new=0)[0] == "error"  # captured but the parser stored nothing
    assert _run(ledger_seen=False)[0] == "partial" and _run(instruments_failed=2)[0] == "partial"
    kind, message = _run(ledger_seen=False, session_dropped=True)
    assert kind == "partial" and "ended the session" in message


def test_the_committed_config_is_valid():
    cfg = config.load()
    assert cfg.ig.instrument_url.format(instrument_id="X").endswith("/X")


def test_env_file_parsing(tmp_path):
    env = tmp_path / ".env"
    env.write_text('# comment\nIG_EMAIL=me@example.com\nIG_PASSWORD="p#ss=w0rd"\n\nEMPTY=\n', encoding="utf-8")
    values = config.load_env(env)
    assert values["IG_EMAIL"] == "me@example.com" and values["IG_PASSWORD"] == "p#ss=w0rd" and values["EMPTY"] == ""
    assert config.load_env(tmp_path / "missing.env") == {}
