from datetime import datetime, timezone

import pandas as pd
import pytest

from investment_buddy import config, db, screening

NOW = datetime(2026, 11, 25, tzinfo=timezone.utc)


def stock(ticker, quality=1.0, **over):
    """A healthy stock; `quality` scales the metrics that are ranked (higher = better), `over` replaces any field."""
    row = {"ticker": ticker, "name": ticker, "sector": "Tech", "country": "United States", "industry": "x", "isin": "US0", "exchange": "NYSE", "close": 10,
           "market_cap_basic": 5e9, "earnings_release_date": NOW.timestamp() - 30 * 86400,
           "gross_profit_ttm": 40 * quality, "total_assets_fq": 100, "net_income_ttm": 10, "cash_f_operating_activities_ttm": 10 + quality,
           "operating_margin_ttm": 10 * quality, "free_cash_flow_margin_ttm": 5, "return_on_invested_capital_fq": 10 * quality,
           "altman_z_score_ttm": 5, "piotroski_f_score_ttm": 7 * quality, "debt_to_equity_fq": 1 / quality,
           "gross_profit_yoy_growth_ttm": 10 * quality, "total_revenue_yoy_growth_ttm": 10 * quality, "total_revenue_cagr_5y": 10 * quality,
           "enterprise_value_to_ebit_ttm": 15 * quality, "total_assets_yoy_growth_fq": 5}
    return {**row, **over}


def profile(**valuation):
    p = screening.default_profile()
    return p.model_copy(update={"min_peer_group": 1, "valuation": p.valuation.model_copy(update={"enabled": False, **valuation})})


def test_ranking_and_every_rejection_has_its_reason():
    df = pd.DataFrame([
        stock("BEST", 2.0), stock("OK", 1.0, total_assets_yoy_growth_fq=50),
        stock("LOSS", operating_margin_ttm=-3), stock("NOROIC", return_on_invested_capital_fq=None),
        stock("STALE", earnings_release_date=NOW.timestamp() - 200 * 86400), stock("TINY", market_cap_basic=1e8),
        stock("BANK", sector="Finance"), stock("PENNY", exchange="OTC"),
    ])
    r = screening.evaluate(df, profile(), NOW).set_index("ticker")
    assert list(r.index[:2]) == ["BEST", "OK"] and r.loc["BEST", "score"] > r.loc["OK", "score"]
    assert r.loc["OK", "flags"].startswith("assets grew fast")
    assert "operating_margin_ttm not > 0" in r.loc["LOSS", "reasons"]
    assert "missing return_on_invested_capital_fq" in r.loc["NOROIC", "reasons"]  # missing is a stated reason, not a pass
    assert "results too old (200 days)" in r.loc["STALE", "reasons"]
    assert "market cap below the minimum" in r.loc["TINY", "reasons"]
    assert "sector excluded" in r.loc["BANK", "reasons"] and "exchange excluded" in r.loc["PENNY", "reasons"]
    assert (r.loc[["LOSS", "NOROIC", "STALE", "TINY", "BANK", "PENNY"], "status"] == "rejected").all()


def test_valuation_cap_rejects_the_most_expensive_of_the_sector():
    df = pd.DataFrame([stock("CHEAP", enterprise_value_to_ebit_ttm=10), stock("DEAR", enterprise_value_to_ebit_ttm=30)])
    r = screening.evaluate(df, profile(enabled=True), NOW).set_index("ticker")
    assert r.loc["CHEAP", "status"] == "ranked" and "valuation above the sector cap" in r.loc["DEAR", "reasons"]


def test_form_round_trip_and_saved_profiles(tmp_path):
    base = screening.default_profile()
    form = {"market_cap_min": "2e9", "max_fundamentals_age_days": "90", "min_peer_group": "10", "valuation_percentile": "70",
            "valuation_on": "on", "excluded_sectors": "Finance, Utilities", "excluded_exchanges": "",
            "countries": "France", "region": "North America", "peer_scope": "sector"}
    form |= {f"gate_{i}_value": str(g.value) for i, g in enumerate(base.gates)} | {f"gate_{i}_on": "on" for i in range(len(base.gates))}
    form |= {f"gate_{i}_missing": g.on_missing for i, g in enumerate(base.gates)}
    form |= {f"flag_{i}_value": str(f.value) for i, f in enumerate(base.flags)}
    for name, c in base.components.items():
        form[f"weight_{name}"] = "2" if name == "growth" else "1"
        for j, m in enumerate(c.metrics):
            form[f"metric_{name}_{j}_dir"] = "high" if m.higher_is_better else "low"
            form[f"metric_{name}_{j}_on"] = "on"
    edited = screening.profile_from_form(base, form)
    assert edited.excluded_sectors == ["Finance", "Utilities"] and edited.excluded_exchanges == []
    assert edited.countries == ["France", "United States", "Canada"] and edited.peer_scope == "sector"  # a region adds its countries to the typed ones
    assert edited.market_cap_min == 2e9 and edited.valuation.max_percentile == 0.7 and edited.components["growth"].weight == 2
    conn = db.connect(tmp_path / "t.db")
    screening.save_profile(conn, "strict", edited)
    screening.save_profile(conn, "strict", base)  # same name again: the latest version is the active one
    assert screening.list_profiles(conn) == ["default", "value", "momentum", "all-three", "strict"]
    assert screening.load_profile(conn, "strict") == base and screening.load_profile(conn, "value").components.keys() >= {"valuation"}
    for reserved in ("default", "value", "Momentum"):
        with pytest.raises(ValueError):
            screening.save_profile(conn, reserved, base)
    conn.close()


def test_default_profile_in_config_is_valid():
    assert config.load().screening.profile.market_cap_min == 1e9


def test_value_and_momentum_presets_rank_on_yields_and_on_a_year_without_the_last_month():
    cheap = stock("CHEAP", price_earnings_ttm=8, enterprise_value_to_ebit_ttm=6, price_free_cash_flow_ttm=7, dividends_yield_current=3, buyback_yield=2,
                  piotroski_f_score_ttm=8)
    dear = stock("DEAR", price_earnings_ttm=40, enterprise_value_to_ebit_ttm=30, price_free_cash_flow_ttm=50, dividends_yield_current=None, buyback_yield=0,
                 piotroski_f_score_ttm=8)
    loss = stock("LOSS", price_earnings_ttm=-20, enterprise_value_to_ebit_ttm=-9, price_free_cash_flow_ttm=-30, dividends_yield_current=None,
                 buyback_yield=0, piotroski_f_score_ttm=8)  # a negative multiple must rank last, not first
    value = config.Profile.model_validate({**screening.presets()["value"].model_dump(), "min_peer_group": 1})
    r = screening.evaluate(pd.DataFrame([dear, loss, cheap]), value, NOW).set_index("ticker")
    assert list(r.sort_values("score", ascending=False).index) == ["CHEAP", "DEAR", "LOSS"] and r.loc["CHEAP", "status"] == "ranked"

    def mover(t, year, month, close, high, **o):  # no results date at all: a profile on prices only does not need it
        return stock(t, **{"Perf.Y": year, "Perf.1M": month, "Perf.6M": year / 2, "close": close, "price_52_week_high": high,
                           "earnings_release_date": None, **o})
    momentum = config.Profile.model_validate({**screening.presets()["momentum"].model_dump(), "min_peer_group": 1})
    m = screening.evaluate(pd.DataFrame([
        mover("RUNNER", 60, 2, 99, 100), mover("FADED", 60, -30, 60, 100),  # same year, but one fell 30 % last month and sits far below its high
        mover("LAGGARD", -20, -1, 70, 100)]), momentum, NOW).set_index("ticker")
    assert list(m.sort_values("score", ascending=False).index) == ["RUNNER", "FADED", "LAGGARD"]  # the proximity to the high separates the first two
    assert (m["status"] == "ranked").all()
    assert abs(screening_momentum(60, 2) - ((1.6 / 1.02) - 1) * 100) < 1e-9


def screening_momentum(year, month):
    d = pd.DataFrame([{"Perf.Y": year, "Perf.1M": month}])
    for c in ("gross_profit_ttm", "total_assets_fq", "net_income_ttm", "cash_f_operating_activities_ttm", "price_earnings_ttm",
              "enterprise_value_to_ebit_ttm", "price_free_cash_flow_ttm", "dividends_yield_current", "buyback_yield", "close", "price_52_week_high"):
        d[c] = 1.0
    screening._derived(d)
    return d.loc[0, "momentum_12_1"]


def test_countries_filter_and_percentiles_inside_the_sector_of_the_same_country():
    jp = [stock(f"JP{i}", 1 + i / 10, country="Japan") for i in range(3)]
    us = [stock(f"US{i}", 1 + i / 10) for i in range(3)]
    world = pd.DataFrame(jp + us)
    base = profile()
    only_japan = base.model_copy(update={"countries": ["Japan"]})
    r = screening.evaluate(world, only_japan, NOW).set_index("ticker")
    assert (r.loc[[f"JP{i}" for i in range(3)], "status"] == "ranked").all() and "country not included" in r.loc["US0", "reasons"]
    # same sector, two countries: ranked together the best of each country share the top, ranked by country each country has its own 0..1 scale
    everywhere = base.model_copy(update={"countries": [], "peer_scope": "sector", "min_peer_group": 3})
    together = screening.evaluate(world, everywhere, NOW).set_index("ticker")
    apart = screening.evaluate(world, everywhere.model_copy(update={"peer_scope": "sector_country"}), NOW).set_index("ticker")
    assert together.loc["JP2", "score"] < 1.0 and apart.loc["JP2", "score"] == apart.loc["US2", "score"]  # best of its country, whichever the country


def test_the_capture_asks_the_global_address_for_the_whole_world():
    from investment_buddy import screener
    from tradingview_screener import Column
    q = screener._query(["name"], 10, Column("name").isin(["AAA"]))
    assert q.url.endswith("/global/scan") and q.query["markets"] == []
    assert not any(f["left"] == "is_primary" for f in q.query["filter"])  # the library's default filter on primary listings is gone


def test_the_rest_of_the_capture_is_kept_for_the_columns_panel():
    from investment_buddy.web import table_columns
    df = pd.DataFrame([stock("A", RSI=55.0, description="A Inc", type="stock"), stock("B", description=None)])
    r = screening.evaluate(df, profile(), NOW).set_index("ticker")
    assert r.loc["A", "RSI"] == 55.0 and "country" in r and "description" not in r and "type" not in r
    assert r.loc["A", "company"] == "A Inc" and r.loc["B", "company"] == "B"  # the company name, else the ticker code
    keys = [c["key"] for c in table_columns.stock_columns(screening.default_profile().valuation.field, ["growth"])]
    assert len(keys) == len(set(keys)) and keys.count(screening.default_profile().valuation.field) == 1  # the valuation of the profile appears once
