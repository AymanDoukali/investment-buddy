from datetime import datetime, timezone

import pandas as pd
import pytest

from investment_buddy import config, db, screening

NOW = datetime(2026, 11, 25, tzinfo=timezone.utc)


def stock(ticker, quality=1.0, **over):
    """A healthy stock; `quality` scales the metrics that are ranked (higher = better), `over` replaces any field."""
    row = {"ticker": ticker, "name": ticker, "sector": "Tech", "industry": "x", "isin": "US0", "exchange": "NYSE", "close": 10,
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
            "valuation_on": "on", "excluded_sectors": "Finance, Utilities", "excluded_exchanges": ""}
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
    assert edited.market_cap_min == 2e9 and edited.valuation.max_percentile == 0.7 and edited.components["growth"].weight == 2
    conn = db.connect(tmp_path / "t.db")
    screening.save_profile(conn, "strict", edited)
    screening.save_profile(conn, "strict", base)  # same name again: the latest version is the active one
    assert screening.list_profiles(conn) == ["default", "strict"] and screening.load_profile(conn, "strict") == base
    with pytest.raises(ValueError):
        screening.save_profile(conn, "default", base)
    conn.close()


def test_default_profile_in_config_is_valid():
    assert config.load().screening.profile.market_cap_min == 1e9
