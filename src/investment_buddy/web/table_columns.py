"""The columns of the Screening ranking and of the ETF table: what each one shows, its group in the "Columns" panel and whether it is shown at first.

Display only: every key is a column of the frame the table already holds (screening.evaluate, etf.evaluate). A column the owner
turns on or off is remembered by the browser (ui.js); `on` is what a new browser starts with."""

from investment_buddy.web.explain import explain

# (key, English label, group, format, shown at first). Formats: text, score (0-1 as a percentage), bn (billions), date (epoch seconds), ig (tag), flags, or a % format of a number.
_STOCK = [
    ("in_ig", "IG", "Identity", "ig", True), ("sector", "Sector", "Identity", "text", False), ("industry", "Industry", "Identity", "text", False),
    ("country", "Country", "Identity", "text", False), ("exchange", "Exchange", "Identity", "text", False),
    ("currency", "Currency", "Identity", "text", False), ("isin", "ISIN", "Identity", "text", False),
    ("rank", "Rank", "Ranking", "%.0f", True), ("score", "Score", "Ranking", "score", True),
    # the score themes and the valuation of the profile are inserted here
    ("price_earnings_ttm", "P/E", "Valuation", "%.1f", False), ("price_earnings_growth_ttm", "PEG", "Valuation", "%.2f", False),
    ("enterprise_value_to_ebit_ttm", "EV / EBIT", "Valuation", "%.1f", False), ("price_free_cash_flow_ttm", "Price / free cash flow", "Valuation", "%.1f", False),
    ("earnings_yield", "Earnings yield %", "Valuation", "%.1f", False), ("ebit_yield", "EBIT yield %", "Valuation", "%.1f", False),
    ("fcf_yield", "Free cash flow yield %", "Valuation", "%.1f", False), ("dividends_yield_current", "Dividend yield %", "Valuation", "%.1f", False),
    ("buyback_yield", "Buyback yield %", "Valuation", "%.1f", False), ("shareholder_yield", "Shareholder yield %", "Valuation", "%.1f", False),
    ("return_on_invested_capital_fq", "ROIC %", "Quality", "%.1f", False), ("operating_margin_ttm", "Op. margin %", "Quality", "%.1f", False),
    ("gross_margin_ttm", "Gross margin %", "Quality", "%.1f", False), ("net_margin_ttm", "Net margin %", "Quality", "%.1f", False),
    ("free_cash_flow_margin_ttm", "Free cash flow margin %", "Quality", "%.1f", False), ("return_on_assets_fq", "Return on assets %", "Quality", "%.1f", False),
    ("return_on_equity_fq", "Return on equity %", "Quality", "%.1f", False), ("gross_profit_to_assets", "Gross profit / assets", "Quality", "%.2f", False),
    ("total_revenue_yoy_growth_ttm", "Sales growth %", "Growth", "%+.1f", False), ("gross_profit_yoy_growth_ttm", "Gross profit growth %", "Growth", "%+.1f", False),
    ("earnings_per_share_diluted_yoy_growth_ttm", "EPS growth %", "Growth", "%+.1f", False), ("total_revenue_cagr_5y", "Sales growth, 5 years %", "Growth", "%+.1f", False),
    ("total_assets_yoy_growth_fq", "Asset growth %", "Growth", "%+.1f", False),
    ("debt_to_equity_fq", "Debt / equity", "Safety", "%.2f", False), ("current_ratio_fq", "Current ratio", "Safety", "%.2f", False),
    ("altman_z_score_ttm", "Altman Z score", "Safety", "%.1f", False), ("piotroski_f_score_ttm", "Piotroski score", "Safety", "%.0f", False),
    ("accruals", "Accruals", "Safety", "%.2f", False), ("beta_1_year", "Beta (1 year)", "Safety", "%.2f", False), ("Volatility.M", "Volatility (1 month) %", "Safety", "%.1f", False),
    ("close", "Price", "Size and price", "%.2f", False), ("market_cap_basic", "Market cap (B)", "Size and price", "bn", False),
    ("volume", "Volume", "Size and price", "%.0f", False), ("average_volume_30d_calc", "Average volume (30 days)", "Size and price", "%.0f", False),
    ("total_revenue_ttm", "Sales (B)", "Amounts", "bn", False), ("gross_profit_ttm", "Gross profit (B)", "Amounts", "bn", False),
    ("net_income_ttm", "Net income (B)", "Amounts", "bn", False), ("free_cash_flow_ttm", "Free cash flow (B)", "Amounts", "bn", False),
    ("cash_f_operating_activities_ttm", "Operating cash flow (B)", "Amounts", "bn", False), ("total_assets_fq", "Total assets (B)", "Amounts", "bn", False),
    ("RSI", "RSI", "Technical", "%.0f", False), ("SMA50", "50-day average", "Technical", "%.2f", False), ("SMA200", "200-day average", "Technical", "%.2f", False),
    ("price_52_week_high", "52-week high", "Technical", "%.2f", False), ("price_52_week_low", "52-week low", "Technical", "%.2f", False),
    ("high_proximity", "Price / 52-week high", "Technical", "%.2f", False), ("momentum_12_1", "12-1 momentum %", "Technical", "%+.1f", False),
    ("change", "Day %", "Performance", "%+.1f", True), ("Perf.W", "Week %", "Performance", "%+.1f", False), ("Perf.1M", "1M %", "Performance", "%+.1f", False),
    ("Perf.3M", "3M %", "Performance", "%+.1f", False), ("Perf.6M", "6M %", "Performance", "%+.1f", False), ("Perf.YTD", "YTD %", "Performance", "%+.1f", False),
    ("Perf.Y", "1Y %", "Performance", "%+.1f", True), ("Perf.5Y", "5Y %", "Performance", "%+.1f", False),
    ("age_days", "Results age (days)", "Results", "%.0f", False), ("earnings_release_date", "Last results", "Results", "date", False),
    ("earnings_release_next_date", "Next results", "Results", "date", False), ("flags", "Warnings", "Warnings", "text", False),
]

_ETF = [
    ("score", "Score", "Ranking", "etf_score", True), ("code", "Code", "Identity", "text", False), ("name", "Name", "Identity", "name", True),
    ("isin", "ISIN", "Identity", "text", False), ("exchange", "Exchange", "Identity", "text", False), ("currency", "Currency", "Identity", "text", False),
    ("first_country", "First country (IG)", "Identity", "text", False), ("countries", "Countries (IG)", "Identity", "text", False),
    ("dividend", "Dividends", "Identity", "dividend", False),
    ("aum", "AUM (M$)", "Size and cost", "m", True), ("expense_ratio", "Fees %", "Size and cost", "%.2f", True),
    ("close", "Price", "Size and cost", "%.2f", False), ("average_volume_30d_calc", "Average volume (30 days)", "Size and cost", "%.0f", False),
    ("nav_discount_premium", "Discount to net asset value %", "Size and cost", "%+.2f", False),
    ("change", "Day %", "Performance", "%+.1f", True), ("Perf.W", "Week %", "Performance", "%+.1f", False), ("Perf.1M", "1M %", "Performance", "%+.1f", False),
    ("Perf.3M", "3M %", "Performance", "%+.1f", False), ("Perf.6M", "6M %", "Performance", "%+.1f", False), ("Perf.YTD", "YTD %", "Performance", "%+.1f", False),
    ("Perf.Y", "1Y %", "Performance", "%+.1f", True), ("Perf.3Y", "3Y %", "Performance", "%+.1f", False), ("Perf.5Y", "5Y %", "Performance", "%+.1f", True),
    ("Volatility.M", "Volatility %", "Risk", "%.1f", False), ("beta_1_year", "Beta (1 year)", "Risk", "%.2f", False),
]


def _col(row) -> dict:
    key, label, group, fmt, on = row
    return {"key": key, "label": label, "group": group, "fmt": fmt, "on": on}


def stock_columns(valuation_field: str, themes: list[str]) -> list[dict]:
    """The Ranking columns after Ticker and Name, in order: the score themes and the valuation of the profile come where they belong."""
    known = {r[0]: r[1] for r in _STOCK}
    title = (explain(valuation_field) or {}).get("title") or known.get(valuation_field) or valuation_field
    out = []
    for row in _STOCK:
        out.append(_col(row))
        if row[0] == "score":
            out += [_col((f"score_{n}", n.replace("_", " ").capitalize(), "Ranking", "score", False)) for n in themes]
            out.append(_col((valuation_field, title, "Valuation", "%.1f", True)))
    return [c for i, c in enumerate(out) if c["key"] not in {d["key"] for d in out[:i]}]  # the valuation field is also in the list above: the first one wins


def etf_columns() -> list[dict]:
    """The columns of the kept ETFs after Rank (which stays); `Name` is the one that keeps the link of the row."""
    return [_col(r) for r in _ETF]
