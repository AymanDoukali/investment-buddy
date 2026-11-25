"""Price figures computed by us from IG's daily bars (CLAUDE.md: technical indicators are coded by hand, never TA-Lib).

The bars are what IG's chart shows for the instrument the owner would buy (a euro quote on a German venue). Nothing is
interpolated or extrapolated: a figure the history does not reach back far enough for is None, a reference bar too far from
its date (a thin venue) gives no change rather than a wrong one. Floats: these figures are shown and judged, never booked."""

import math
from bisect import bisect_right
from datetime import date, timedelta
from statistics import mean, stdev

from investment_buddy import config


def names() -> list[str]:
    """The fields of the price table, in order (they are also the fields a trigger of the LLM may use)."""
    c = config.get().research.indicators
    return ["close", "change_1d", *(f"change_{k}" for k in c.changes_days), "change_ytd", "high_52w", "low_52w",
            *(f"sma{n}" for n in c.sma), f"rsi{c.rsi_period}", f"volatility_{c.volatility_days}d"]


def _rsi(closes: list[float], n: int) -> float | None:
    """Wilder's RSI over the whole history given (the first average is a plain mean of the first n changes)."""
    if len(closes) <= n:
        return None
    d = [b - a for a, b in zip(closes, closes[1:])]
    gain, loss = mean(max(x, 0) for x in d[:n]), mean(max(-x, 0) for x in d[:n])
    for x in d[n:]:
        gain, loss = (gain * (n - 1) + max(x, 0)) / n, (loss * (n - 1) + max(-x, 0)) / n
    if gain == loss == 0:
        return 50.0
    return 100.0 if loss == 0 else 100 - 100 / (1 + gain / loss)


def figures(bars: list[dict]) -> dict:
    """bars: [{"day": date, "high": float, "low": float, "close": float}] oldest first -> {name: value or None} for names()."""
    c = config.get().research.indicators
    out = dict.fromkeys(names())
    if not bars:
        return out
    days, closes = [b["day"] for b in bars], [b["close"] for b in bars]
    last_day, last = days[-1], closes[-1]
    out["close"] = last
    if len(closes) > 1 and closes[-2] > 0:
        out["change_1d"] = (last / closes[-2] - 1) * 100

    def before(target: date) -> float | None:
        """The close of the last bar on or before a date, if that bar is close enough to it."""
        i = bisect_right(days, target) - 1
        return closes[i] if i >= 0 and (target - days[i]).days <= c.ref_tolerance_days else None

    for key, n in c.changes_days.items():
        ref = before(last_day - timedelta(days=n))
        out[f"change_{key}"] = None if not ref else (last / ref - 1) * 100
    ref = before(date(last_day.year, 1, 1) - timedelta(days=1))
    out["change_ytd"] = None if not ref else (last / ref - 1) * 100
    start = last_day - timedelta(days=c.year_days)
    if days[0] <= start + timedelta(days=c.year_slack_days):
        window = [b for b in bars if b["day"] > start]
        out["high_52w"], out["low_52w"] = max(b["high"] for b in window), min(b["low"] for b in window)
    for n in c.sma:
        out[f"sma{n}"] = mean(closes[-n:]) if len(closes) >= n else None
    out[f"rsi{c.rsi_period}"] = _rsi(closes, c.rsi_period)
    if len(closes) > c.volatility_days and min(closes[-c.volatility_days - 1:]) > 0:
        tail = closes[-c.volatility_days - 1:]
        returns = [math.log(b / a) for a, b in zip(tail, tail[1:])]
        out[f"volatility_{c.volatility_days}d"] = stdev(returns) * math.sqrt(c.trading_days_per_year) * 100
    return out
