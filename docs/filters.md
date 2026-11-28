# Screening filters, in plain words

The Screening page reads this file: each entry below is shown next to the matching control, column or rejection reason.
The French version is `filters.fr.md`, with the same keys. Format of an entry: a `###` heading with the key in backticks and a
title, a short explanation, then an `Example:` line. Edit a text here and reload the page: no code change.

How a stock goes through the screening: the first steps (1 to 6) remove stocks, the next ones rank those that remain, the last
one only adds warnings. Every rejection is listed, with its reason, at the bottom of the Screening page.

## 1. Filters, in the order they are applied

### `countries` — Countries
Keeps only the companies based in these countries (where the company is based, not the stock exchange where it trades). Empty means the whole world.
Example: `United States, Canada` keeps North American companies. Stellantis trades in Milan but is based in the Netherlands, so it counts as Dutch.

### `region` — Region shortcut
Adds the countries of a region to the list, so you do not have to type them. The regions are defined in config.yaml.
Example: choosing `Europe` adds the European countries.

### `excluded_sectors` — Sectors left out
Removes whole sectors whose accounts cannot be compared with the others. Banks and insurers, for instance, have debts and margins that mean something different from an industrial company.
Example: `Finance` removes banks, insurers and brokers.

### `excluded_exchanges` — Exchanges left out
Removes the stocks traded on these exchanges. Over-the-counter (OTC) markets have little trading and light reporting.
Example: `OTC` removes stocks that only trade over the counter.

### `only_in_ig` — Only stocks that IG offers
Keeps only the stocks that are in IG's own list (the catalogue captured from the Sync page). Without a catalogue the box does nothing: every stock stays and the column "IG" shows "?". The match uses the stock's code and its name, so a company that IG writes very differently can be missed.
Example: Sanofi (code SAN) is in IG's list, so it stays; a stock IG does not sell is rejected as "not on IG".

### `market_cap_min` — Minimum market cap
Removes small companies: the market cap is the value of all the shares, in US dollars. Very small companies have noisy data and are easy to move, and many published "anomalies" come from them.
Example: `1000000000` is 1 billion dollars: a company worth 400 million is removed.

### `max_fundamentals_age_days` — Age of the results
Removes the stocks whose last published results are too old, because their ratios then describe a past situation. 0 turns the check off (for a strategy that only uses prices).
Example: `120` rejects a company whose last results came out more than four months ago.

### `gates` — Safety gates
Pass or fail rules applied before any ranking. They remove companies that lose money or look fragile. You can switch each rule on or off and change its value.
Example: "operating margin > 0" removes the companies that lose money on their core business.

### `on_missing` — If the figure is missing
What to do when a stock has no value for the figure of a gate. `reject` counts it as a failure, `ignore` skips the rule for that stock.
Example: the Altman score is not computed for some sectors, so its gate is set to `ignore` instead of removing all of them.

### `min_peer_group` — Smallest group
A stock is ranked against comparable stocks (see "Compare inside"). A group with fewer stocks than this number is too small to rank against, so the next larger group is used.
Example: `15`: if only 9 eligible stocks of a sector remain in a country, they are ranked against that whole sector in the capture.

### `peer_scope` — Compare inside
Which stocks a stock is compared with. "The sector of the same country" compares a Japanese software company with the Japanese software companies; "the sector, all countries together" compares it with the software companies of every country.
Example: a P/E of 20 can be usual in one country and high in another, so comparing inside the same country avoids mixing them.

### `components` — Score themes
The score is built from themes (profitability, growth, safety...). A theme averages a few metrics, each metric being a rank among comparable stocks. Tick or untick a metric to use it or not.
Example: the "profitability" theme averages gross profit / assets, ROIC and operating margin.

### `weight` — Weight
How much a theme counts in the final score. 0 switches the theme off.
Example: weights `2` and `1` make the first theme count twice as much as the second.

### `higher_is_better` — Direction
Whether a high or a low value of a metric is good.
Example: for the operating margin higher is better, for debt / equity lower is better.

### `valuation_cap` — Valuation cap
Rejects the most expensive stocks of their group, so that quality is not bought at any price. A stock whose valuation is unknown is not rejected, it only gets a note.
Example: `80` keeps the 80 % cheapest by EV/EBIT and removes the 20 % most expensive of each group.

### `flags` — Warnings
Notes shown next to a stock, never a rejection: something to look at before trusting its score.
Example: "assets grew by more than 30 % in a year" can mean a large acquisition or heavy spending.

## 2. Reading the results

### `in_ig` — IG
Says whether IG offers this stock: "In IG" when IG's list has the same code and a compatible name, "Not in IG" when it does not, "?" while no catalogue was captured (unknown is not a no). It is computed from the latest catalogue, so it changes after a new capture, not after a new TradingView capture.
Example: Nvidia (NVDA) shows "In IG"; a small Asian company absent from IG's list shows "Not in IG".

### `score` — Score
From 0 to 100: the average of the stock's ranks on each theme, compared with the comparable stocks that passed the filters. It is a rank, not a grade.
Example: 90 means the stock is, on average, better than 90 % of the stocks it is compared with.

### `rank` — Rank
Position in the ranking of this capture with this profile: 1 is the best score.
Example: rank 20 is the twentieth best of the ranked stocks.

### `watch` — Watch
Adds the stock to your watchlist. The next sync looks it up on IG by its ISIN and fetches its prices in euros.
Example: after "Watch" on a stock, the Watchlist page shows whether IG offers it.

### `results_age` — Age of the results (days)
Days since the company last published results.
Example: 45 means the last report came out about six weeks ago.

### `market_cap_basic` — Market cap
The value of all the shares, in billions of US dollars.
Example: 12.5 is 12.5 billion dollars.

### `change` — Day %
Change of the price over the last trading day, in %, in the currency of the stock.
Example: +1.2 means the price rose by 1.2 % since yesterday's close.

### `Perf.W` — Week %
Change of the price over one week, in %.
Example: -3.5 means the price fell by 3.5 % in a week.

### `Perf.1M` — 1M %
Change of the price over one month, in %.
Example: +8 means the price rose by 8 % in a month.

### `Perf.3M` — 3M %
Change of the price over three months, in %.
Example: +15 means the price rose by 15 % in three months.

### `Perf.6M` — 6M %
Change of the price over six months, in %. It is also the second metric of the momentum theme.
Example: -10 means the price fell by 10 % in six months.

### `Perf.YTD` — YTD %
Change of the price since 1 January, in %.
Example: +20 means the price is 20 % above its level at the start of the year.

### `Perf.Y` — 1Y %
Change of the price over one year, in %.
Example: +30 means the price rose by 30 % in a year.

### `Perf.5Y` — 5Y %
Change of the price over five years, in %.
Example: +100 means the price doubled in five years.

## 3. Score themes

### `theme_profitability` — Profitability
How much the company earns from what it owns and sells. Metrics: gross profit / assets, ROIC, operating margin.
Example: a company that earns a lot on its capital scores high.

### `theme_growth` — Growth
How fast sales and profits grow. Metrics: gross profit growth, sales growth, sales growth over five years.
Example: sales growing 20 % a year score higher than sales growing 2 %.

### `theme_safety` — Safety
How solid the balance sheet is. Metrics: debt / equity (lower is better), Altman score, Piotroski score.
Example: a company with little debt and a high Piotroski score is safer.

### `theme_earnings_quality` — Earnings quality
Whether the reported profit is backed by cash. Metric: accruals (lower is better).
Example: a company whose cash exceeds its profit scores high.

### `theme_valuation` — Valuation
How cheap the stock is: yields (profit per unit of price), higher means cheaper. Metrics: EBIT yield, free cash flow yield, earnings yield.
Example: a company that earns 12 per 100 of its value is cheaper than one that earns 3.

### `theme_shareholder_yield` — Shareholder yield
What the company gives back to its shareholders each year, through dividends and buybacks.
Example: 3 % of dividend plus 2 % of buybacks make 5 %.

### `theme_quality` — Quality
Checks that a cheap stock is not cheap for a bad reason (a "value trap"). Metrics: Piotroski score, gross profit / assets.
Example: a cheap company with a high Piotroski score is more trustworthy than one with a low score.

### `theme_momentum` — Momentum
Stocks that have been rising tend to keep rising for a while. Metrics: change over a year without the last month, change over six months.
Example: a stock up 60 % over the year scores higher than one down 20 %.

### `theme_high_proximity` — Closeness to the yearly high
Stocks close to their 52-week high tend to keep doing well. Metric: price / 52-week high.
Example: a stock at 0.98 of its high scores higher than one at 0.60.

## 4. Metrics

### `ttm` — TTM and FQ
Names ending in `_ttm` cover the last twelve months, names ending in `_fq` the last reported quarter.
Example: `operating_margin_ttm` is the operating margin over the last twelve months.

### `operating_margin_ttm` — Operating margin
Share of sales left as operating profit once the costs of running the business are paid, in %.
Example: 15 means 15 of profit for every 100 of sales; below 0 the company loses money on its core business.

### `free_cash_flow_margin_ttm` — Free cash flow margin
Cash left after paying for operations and investments, as a share of sales, in %.
Example: 10 means 10 of free cash for every 100 of sales.

### `return_on_invested_capital_fq` — ROIC
Profit made for each unit of money invested in the business, in %.
Example: 15 means that 100 invested produce about 15 of profit a year.

### `altman_z_score_ttm` — Altman Z score
A bankruptcy-risk score computed from the balance sheet and the profits. Above about 3 is considered safe, below 1.8 is the distress zone (Altman's classic thresholds, made for industrial companies). It is not computed for every sector.
Example: 5 is comfortable, 1.2 is a warning.

### `piotroski_f_score_ttm` — Piotroski score
Counts nine good signs in the accounts (profits, debt, efficiency), from 0 to 9.
Example: 8 or 9 is strong, 0 to 2 is weak.

### `gross_profit_to_assets` — Gross profit / assets
Gross profit (sales minus the direct cost of what is sold) divided by total assets: what the company earns from what it owns, before overheads and the cost of debt.
Example: 0.40 means 40 of gross profit for every 100 of assets.

### `accruals` — Accruals
The gap between the profit the company reports and the cash it really earned, relative to its assets: (net income - operating cash flow) / total assets. Lower is better.
Example: 0.10 means the reported profit exceeds the cash by 10 % of the assets, a warning sign; -0.02 means cash is ahead of profit.

### `gross_profit_yoy_growth_ttm` — Gross profit growth
Change of the gross profit compared with a year earlier, in %.
Example: 12 means 12 % more gross profit than a year ago.

### `total_revenue_yoy_growth_ttm` — Sales growth (1 year)
Change of the sales compared with a year earlier, in %.
Example: 8 means sales 8 % higher than a year ago.

### `total_revenue_cagr_5y` — Sales growth (5 years)
Average yearly growth of the sales over five years, in %.
Example: 10 means sales grew about 10 % a year on average.

### `debt_to_equity_fq` — Debt / equity
Debt compared with the money of the shareholders. Lower means less indebted.
Example: 0.5 means 50 of debt for every 100 of shareholders' money; 3 is heavily indebted.

### `ebit_yield` — EBIT yield
Operating profit (EBIT) as a share of the whole value of the company (shares plus net debt), in %. The inverse of EV/EBIT: higher means cheaper.
Example: 12 means the company earns 12 per 100 of its value; a loss gives a negative yield and ranks last.

### `fcf_yield` — Free cash flow yield
Free cash flow as a share of the price, in %. Higher means cheaper.
Example: 8 means 8 of free cash per 100 of market value.

### `earnings_yield` — Earnings yield
Profit as a share of the price, in %: the inverse of the P/E. Higher means cheaper.
Example: a P/E of 10 is a yield of 10 %; a P/E of 50 is 2 %; a loss gives a negative yield.

### `shareholder_yield` — Shareholder yield (metric)
Dividend yield plus buyback yield, in %. A negative value means the company issued more shares than it bought back.
Example: 3 % of dividends and 2 % of buybacks give 5 %.

### `enterprise_value_to_ebit_ttm` — EV / EBIT
The whole value of the company (shares plus net debt) divided by its operating profit: how many years of profit the price represents. Lower is cheaper.
Example: 10 means that the price is 10 years of operating profit.

### `momentum_12_1` — 12-1 momentum
Change of the price over the past year without the last month, in %. The last month is left out because prices often partly reverse after a month.
Example: +40 means the stock rose by about 40 % between a year ago and a month ago.

### `high_proximity` — Price / 52-week high
Where the price stands compared with its highest level of the last year; 1.00 is at the high.
Example: 0.80 means the price is 20 % below its yearly high.

### `total_assets_yoy_growth_fq` — Asset growth
Growth of everything the company owns over one year, in %. Research found that companies growing their assets very fast tend to do worse afterwards.
Example: 40 means the assets grew by 40 % in a year, more than the 30 % warning.

## 5. Why a stock was rejected

### `reason_country` — Country
The company is not based in one of the countries of the list.
Example: a Dutch company when the list is `United States`.

### `reason_not_on_ig` — Not on IG
The stock is not in IG's list and the profile keeps only the stocks that IG offers.
Example: a Korean stock that IG does not sell is rejected here.

### `reason_sector` — Sector
Its sector is one of the sectors left out.
Example: a bank when `Finance` is left out.

### `reason_exchange` — Exchange
It trades on one of the exchanges left out.
Example: a stock traded over the counter (OTC).

### `reason_missing_cap` — Market cap unknown
The data has no market cap for this stock, so the size filter cannot be applied.
Example: a very recent listing.

### `reason_missing_date` — Results date unknown
The data does not say when the company last published results, so their age is unknown.
Example: a company that has not published results yet.

### `reason_not_enough_data` — Not enough data
Passed the filters but a whole theme of the score has no usable figure for this stock, so it cannot be ranked fairly.
Example: no figure at all for the growth metrics.

### `reason_missing_field` — Figure missing
The figure needed by a safety gate is unknown for this stock and the gate is set to reject in that case.
Example: no operating margin published.

### `reason_gate` — Safety gate failed
The stock does not pass a safety gate.
Example: an operating margin of -4 against the rule "> 0".

## 6. Ready-made profiles

### `profile_default` — default: quality and growth
Looks for profitable, growing, solid companies bought at a reasonable price. Themes: profitability, growth, safety, earnings quality, and a cap on the most expensive. United States by default.
Example: a company with high ROIC, growing sales, little debt and cash-backed profits ranks high.

### `profile_value` — value
Looks for cheap companies that are not cheap for a bad reason. Themes: valuation (yields), shareholder yield, quality. United States by default.
Example: a company earning 12 per 100 of its value, paying dividends and with a high Piotroski score ranks high.

### `profile_momentum` — momentum
Looks for stocks that have been rising and are close to their yearly high. Prices only: the age of the results is not checked. United States by default.
Example: a stock up 50 % over the year and near its high ranks high.

### `profile_all-three` — all three
Mixes quality, value and momentum with equal weight for each family. Gates are those of quality and value. United States by default.
Example: a good, reasonably priced company whose price has also been rising ranks high.

## 7. The capture

### `capture` — The capture
One request to TradingView returns the whole world: ordinary shares with a primary listing and a market cap of at least the floor of config.yaml, amounts in US dollars. The filters above are then applied here, on the stored capture, so changing a setting needs no new request.
Example: the same capture can be ranked for the United States today and for Europe tomorrow.

## 4. ETFs (the ETFs page)

### `etf_match` — Found on TradingView
IG's list of ETFs has no prices and no fees. Each ETF of IG is looked up among TradingView's funds by its code and its name (a fund is listed on several exchanges, and one of them carries IG's code). An ETF that is not found has no figure to filter on, so it is shown as rejected instead of being hidden.
Example: an IG code written with a suffix such as `.USD` can be missed.

### `etf_asset_class` — Equity fund
Keeps the funds whose asset class, as TradingView gives it, is equity (shares). Bonds, commodities, currencies and multi-asset funds are left out. TradingView does not document its class codes: the code of the equity group was read off the names of the funds.
Example: a government bond ETF is rejected as "not an equity fund".

### `etf_aum` — Net assets (AUM)
The size of the fund, in millions of US dollars, as TradingView gives it. A small fund is more likely to close or to trade with wide spreads. The minimum is in config.yaml.
Example: a fund with 40 million dollars is below a 100 million minimum.

### `etf_fee` — Fees
The yearly cost of the fund (its expense ratio), in percent, taken from the net asset value. It is not an IG fee. The maximum is in config.yaml.
Example: 0.20 means 20 euros a year for every 10,000 euros invested.

### `etf_dividend` — Dividends
IG's own label. An accumulating fund keeps the dividends inside the fund, a distributing fund pays them out.
Example: "Accumulating" for a fund that reinvests its dividends.

### `etf_countries` — First country (IG)
The first of the countries IG lists for the fund (at most 10, without weights). The order looks like a ranking by weight (most S&P 500 funds start with the United States) but IG does not say so, and it is not an exposure figure. Hover the cell to see the whole list.
Example: a world fund starts with the United States.

### `etf_score` — Score and rank
Compares the ETFs that are shown: by default half of the score is the fee percentile (the cheapest is best) and half is the size percentile (the largest is best); the weights are in config.yaml. The score is recalculated on the rows that the Filter box leaves, so typing `S&P 500` ranks the S&P 500 funds among themselves. It measures the cost and the size of the fund, not what it invests in, and not how closely it follows its index. With a single row there is nothing to compare.
Example: among the S&P 500 funds, the cheapest and largest one gets a score close to 100.

## 8. Glossary

General definitions of the terms used on the pages. They give no figure of the system: the figures are on the pages themselves.

### `term_snapshot` — Account snapshot
A photo of your IG account at one moment: positions, quantities, value and cash. A snapshot is never changed afterwards; the history of the account is the series of these photos.
Example: each sync stores one snapshot.

### `term_pnl` — Gain or loss
What an investment is worth now minus what you paid for it, transaction tax included. It is unrealized while you hold it and realized once you sell.
Example: bought for 1,000 EUR and worth 1,100 EUR now: a gain of 100 EUR, or +10 %.

### `term_gain` — Gain
The value of the account minus all the money you put in (the credits you classified as deposits). It counts everything: sales, lines still held, dividends, tax and costs. It is the figure of the Today and Performance pages, read at the latest value IG gives.
Example: 4,000 EUR put in and an account worth 3,600 EUR: a gain of -400 EUR.

### `term_gain_lines` — Gain, line by line
The same gain of the account, split by stock and ETF: what the sales brought, what the part still held is worth above or below its cost, and the dividends. It is read on the last closed day of the reference ETF, so that the comparison with the ETF uses the same day on both sides: it can differ from the Today page by the moves of one day.
Example: a line bought 100 EUR, half sold 60 EUR, the other half worth 45 EUR: +5 EUR for that line.

### `term_unrealized` — Unrealized gain of the held lines
IG's gain on the positions you still hold, at the latest snapshot: their value minus what they cost. What your past sales gained or lost and the dividends are not in it.
Example: a line sold last month at a 50 EUR loss: that loss is no longer in this figure, it is still in the gain of the account.

### `term_twr` — Time-weighted return
The performance of the account itself, with the effect of your own deposits and withdrawals removed. It is the figure to compare with an ETF or with another investor.
Example: a large deposit just before a fall does not change it, because each period is chained to the next.

### `term_xirr` — Money-weighted return (XIRR)
The yearly rate at which the money you put in would have grown to reach today's value, each deposit counted from its own date. It depends on when you deposited. Over a short period the yearly figure is extrapolated and unreliable.
Example: 5 % means your deposits grew as if they had earned 5 % a year.

### `term_flat_tax` — Flat tax (PFU)
In France, the single rate that taxes the gains from selling securities and the dividends of an ordinary securities account. The Performance page only estimates it, with the rate set in config.yaml: it is not a tax return.
Example: a net realized gain of 1,000 EUR is taxed at the flat rate, and a net loss is carried forward to offset later gains.

### `term_shadow` — Shadow portfolio
What your deposits would be worth today if each had been put, on the same date, into a reference ETF instead of into your own choices. It answers: would doing nothing clever have been better?
Example: if your account is worth less than the shadow portfolio, the ETF did better.

### `term_spread` — Spread
The gap between the price at which you can buy and the price at which you can sell at the same moment. It is a cost you pay at every trade.
Example: bought at 100.10 and sold right after at 100.00: the spread cost 0.10 per share.

### `term_isin` — ISIN
The international code that identifies a security: two letters for the country, nine characters and a check digit. It is the same on every exchange, so it identifies the company or fund, unlike a ticker.
Example: the same share listed on two exchanges has two tickers but a single ISIN.

### `term_pack` — Analysis pack
The file Python prepares for an analysis: your holdings, the figures of the stock, its prices and the rules. It holds only facts that Python computed. You never write it yourself.
Example: the pack of a stock holds its price history, its ratios and the size of your position.

### `term_prompt` — Prompt
The text you copy into ChatGPT or Claude: the rules, the task, the format of the answer and the pack. Copy it as it is, in full.
Example: pressing Copy the prompt puts it in your clipboard; you paste it in the chat of the model.

### `term_verdict` — Verdicts
The decision the model proposes. For a stock you hold: HOLD (keep), ADD (buy more), TRIM (sell part), EXIT (sell everything). For a stock you do not hold: BUY, WATCH (follow it without buying), AVOID. Python applies its own rules before showing the final verdict, and you place the order yourself.
Example: TRIM on a stock that has become a very large share of the account.

### `term_conviction` — Conviction
How sure the model says it is of its verdict: low, medium or high. It is a statement of the model, not a measured probability.
Example: a high conviction still has to pass Python's rules before an order is sized.

### `term_thesis` — Thesis
The reason for holding or buying a stock, in a few sentences: what the company does well, why the price should rise, and what the market may be missing.
Example: a leader of its sector whose margins are growing and whose price does not yet show it.

### `term_kill` — Invalidation signal
A fact which, if it happens, proves the thesis wrong and calls for a new look at the stock, whatever the price does.
Example: sales fall two quarters in a row.

### `term_entry` — Entry condition
What must be true before buying a stock that is only being watched: a price, or an event such as new results.
Example: buy if the price falls below 40.

### `term_max_buy` — Maximum buy price
The highest price at which, according to the analysis, buying is still worth it. Above it, the advice is to wait.
Example: with a maximum buy price of 50, a stock at 55 is not a purchase yet.

### `term_p_beat` — Probability of beating the benchmark
The model's own estimate that the stock will do better than the reference ETF over the horizon of the analysis. It is an opinion of the model, not a measured result: the Track record page checks afterwards whether such opinions were right.
Example: 60 % means the model thinks the stock more likely than not to beat the ETF.
