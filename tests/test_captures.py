from datetime import datetime, timedelta, timezone

from investment_buddy.captures import capture_filename, is_auth_url, redact_url, structure


def test_auth_urls_and_sensitive_params_are_redacted():
    assert is_auth_url("https://x.example/api/v1/login")
    assert not is_auth_url("https://x.example/api/v1/positions")
    out = redact_url("https://x.example/p?period=1M&access_token=abc#frag")
    assert "abc" not in out and "period=1M" in out and "frag" not in out


def test_filenames_sort_chronologically():
    tz = timezone(timedelta(hours=1))
    t1 = datetime(2026, 11, 23, 9, 5, 1, 120000, tzinfo=tz)
    t2 = t1 + timedelta(hours=1)
    a = capture_filename(t1, 2, "h.example:443", "/a/b")
    b = capture_filename(t2, 1, "h.example:443", "/a/b")
    assert a < b and ":" not in a


def test_structure_has_no_values():
    out = structure({"qty": 7.2879123, "items": [{"a": 1}, {"b": "secret"}]})
    assert "secret" not in str(out) and "7.28" not in str(out)
    assert out["items"][1] == {"a": "int", "b": "str"}
