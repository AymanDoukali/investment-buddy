# IG endpoints observed

Source: two exploration sessions, 2026-11-23 (51 JSON responses) and 2026-11-24 (306), Edge, French platform, one account, 89 distinct paths (per-instrument paths counted separately).
Method: structure summary (keys and types), plus a format profile of the useful responses (number precision, string shapes, enumerations) and boolean consistency checks. No monetary value was read.

Legend: **Observed** = seen in the captures. **Hypothesis** = my interpretation, to confirm.
Account and client identifiers in paths are written `{accountId}` and `{clientId}`. Never commit real values.

## 1. Useful endpoints

All on host `api.ig.com`, prefix `/eu-investments-api-gateway/accounts/{accountId}`. All `GET`, status 200, JSON.

### 1.1 `GET .../assets?pageSize=20&pageNumber=N` — positions

Observed: paginated, `pageNumber` starts at 0, `pageSize=20` was used. 37 positions over 2 pages (`meta.totalResults`, `meta.totalPages`). The `summary` block is identical on every page.

```
{ meta: {pageNumber, pageSize, totalPages, totalResults},
  assets: [ position ... ],
  summary: {currentValue, totalProfitAndLossAmount, totalProfitAndLossRatio} }
```

Position fields:

| Field | Observed format | Notes |
|---|---|---|
| `instrument.instrumentData.id` | string, 36 chars, all distinct | Hypothesis: UUID (8-4-4-4-12 confirmed). **Not an ISIN.** |
| `instrument.instrumentData.name` | string, 7 to 59 chars | |
| `instrument.instrumentData.logoURL` | string URL | Not needed. |
| `instrument.instrumentData.tickerCode` | string, 2 to 5 chars, all distinct | |
| `instrument.lastPrice.amount` + `currencyIsoCode` | number with 4 decimals, `EUR` | Price in euros. |
| `size` | JSON number: integer **or** up to 10 decimals (34 of 37 had exactly 10) | The exact quantity. Mixed int/float, so parse from the raw text. Hypothesis: 10 decimals is IG's own cap, not proof of exactness. |
| `currentValue.amount` | number, 2 decimals, `EUR` | |
| `bookCost.amount` | number, 2 decimals, `EUR` | Purchase cost. |
| `averagePrice.amount` | number, 4 decimals, `EUR` | Average purchase price. |
| `totalProfitAndLossAmount.amount` | number, 2 decimals, can be negative | |
| `totalProfitAndLossRatio` | number, 2 to 9 decimals, can be negative | Unit unknown (fraction or percent). |
| `intraDayProfitAndLossRatio` | always `null` | |
| `updatedAt` | string ending in `Z`, 26 to 27 chars | Per position, 19 distinct dates over 37 positions, from 2026-03-02 to 2026-11-19. **It is not the price time**: over 6 snapshots (night and morning, markets closed then open) `lastPrice` changed for all 37 instruments while `updatedAt` never changed. Hypothesis: date of the last change of the position (an order). Earlier versions of this document and of the portfolio page read it as a price date: that was wrong. The price is as of the capture time of the snapshot. |

Consistency checks on all 37 positions (tolerance 0.01):
- `size × lastPrice.amount = currentValue.amount`: 37/37.
- `size × averagePrice.amount = bookCost.amount`: 37/37.
- `currentValue − bookCost = totalProfitAndLossAmount`: 37/37.
- Sum of the positions' `currentValue` = `summary.currentValue`: true.

Parsing rule: read numbers as `Decimal` from the raw JSON text (`json.loads(text, parse_float=Decimal)`), never as float.

### 1.2 `GET .../value/history?timeRange=...` — total value history

Observed: `{currency, totalValueSnapshots: [{pointInTime, value, changeAmount, changeRatio}]}`, `currency` is `EUR`. `changeAmount` is an integer or a float. The `timeRange` values below were observed on 2026-11-24, by clicking the period selector of the portfolio page (the owner's click log):

| Control | `timeRange` | Points | `pointInTime` |
|---|---|---|---|
| 24H | `ONE_DAY` | 24 | integer epoch in **seconds** (hourly) |
| 1S | `ONE_WEEK` | 168 | integer epoch in seconds (hourly) |
| 1M (default on load) | `ONE_MONTH` | 31 | date `YYYY-MM-DD`, one per day |
| MAX | `MAXIMUM` | 245 on that day | date `YYYY-MM-DD`, every calendar day from 2026-03-25 (the platform says "data from 26/03/2026") to the day of the call |

On the 31 days that `ONE_MONTH` and `MAXIMUM` share, the values are identical (31 of 31). The system stores the two daily ranges and ignores the hourly ones (`config.yaml`, `ig.value_history`).

The selector is a `div[role=radiogroup]` labelled "Sélectionner la période" holding four `label` elements whose text is `24H`, `1S`, `1M`, `MAX`. Each label wraps a radio input with a generated id (`_r_2_-7` for MAX), which is not stable and is not used.

Hypothesis: `value` includes cash. The last point is greater than `summary.currentValue` of the positions; the owner confirmed one figure derived this way.

### 1.3 Low value

`GET api.ig.com/productapplicationsgateway/client/{clientId}/account/{accountId}/pendingrequirementswithstatus` returns `{pendingRequirements: [], accountStatusCode: string}`. Observed, no use for the portfolio so far.

### 1.4 `GET .../instruments/{instrumentId}/details` — ISIN

Observed on 2 instruments (both `STOCK`), prefix `/eu-investments-api-gateway`. The `{instrumentId}` is the UUID found in the positions.

```
{ instrumentType, instrumentId, name, isin, tickerCode, tradingViewSymbol,
  tradegateRic, primaryRic, showAllWidgets, logoURL }
```

- `isin` matches the ISIN pattern (2 letters, 9 alphanumerics, 1 digit) on both. **This is the only place the ISIN was seen.**
- `tickerCode` differs from `tradingViewSymbol` (shape `LETTERS:LETTERS+digits`). Hypothesis: `tradingViewSymbol` is `EXCHANGE:TICKER`, so it would give the exchange. Not confirmed.
- `tradegateRic` and `primaryRic` have the shape `LETTERS.LETTERS`. Hypothesis: Reuters-style codes whose suffix identifies the venue. Not confirmed.
- Only `STOCK` was seen. The value for an ETF was not observed.
- The ISIN of an instrument does not change: fetch it once per instrument, only when the instrument is new.

### 1.5 `GET .../instruments/{instrumentId}` and `GET .../accounts/{accountId}/assets/{instrumentId}`

- `instruments/{id}`: `{instrumentData: {id, name, instrumentType}, marketSnapshotData: {bid, ask, lastTradedPrice, dailyChangeRatio}, documentData: {kid: {required, available}}}`. `bid`, `ask` and `lastTradedPrice` are **strings** here, unlike elsewhere.
- `assets/{id}`: `{size, tradableSize, currentValue: {amount, currencyIsoCode}}`. `tradableSize` equals `size` on the 2 instruments observed. Hypothesis: it differs when part of the position is locked by a pending order.
- `watchlist/instruments/{id}` returns `{inWatchlist: bool}`. Not needed.

### 1.6 `GET .../prices/{instrumentId}` — live price

`{currency, bid, ask, lastTraded, receivedAt, dailyChangeRatio}`. Observed: currency `EUR` on all 159 calls, 4 decimals, `receivedAt` has 13 digits (hypothesis: epoch in milliseconds). 36 distinct instruments were requested, 33 of them held, over 159 calls: the page polls. The positions endpoint already gives `lastPrice`, so this one is not needed for a snapshot. Note that `receivedAt` is the only field seen that could date a price (hypothesis), since `updatedAt` of the positions does not; it is not stored.

### 1.7 `GET .../orders/history?orderStatus=FILLED&pageNumber=N&pageSize=20` — executed orders

Observed: paginated, `meta` as for positions. **338 filled orders over 17 pages, but only 5 pages (100 orders) were fetched in this session.** A full history needs all pages, once.

```
orders: [ {orderId, orderReference, createdAt, status, direction, orderType,
           instrumentId, instrumentName, instrumentLogoURL, size, cashAmount, limitPrice?} ]
```

- `direction`: `BUY` or `SELL`. `status`: `FILLED` (the only one requested). `orderType`: `MARKET` or `LIMIT`. `limitPrice` is present only on `LIMIT` orders (integer or float).
- `size`: up to 10 decimals. `cashAmount`: 2 decimals. There is **no execution-price field**. Hypothesis: price = `cashAmount / size`. Whether `cashAmount` includes fees is unknown.
- `createdAt` has no fractional seconds. It is the order creation time, not necessarily the execution time.
- Checked against the ledger on all 338 orders (2026-11-24, paired by amount and booking time, read-only analysis): 294 orders have the exact amount of one `ORDER_EXECUTION` entry; the other 44 are all BUY, and the ledger debits more than `cashAmount`: 5.35 EUR in total (orders net 3705.22, ledger 3710.57). The extra is about 0.4 % of the order amount, rounded to the cent (for example 10.00 -> 10.04, 200.00 -> 200.80, 260.00 -> 261.04, 74.03 -> 74.33). 21 of the 44 are instruments with a French ISIN (35 French buys in all), the rest are spread over IE, US, IT, NL, DE, CN. Hypothesis, not confirmed: a charge (a transaction tax or a fee) that the ledger includes and the order amount does not; the French financial transaction tax is 0.4 %, but the data alone does not prove it. A few ledger entries also seem to cover several orders placed within seconds (not analysed further). Earlier note on the first 100 orders: `cashAmount` is positive for BUY and SELL; 98 of 100 equal the amount of one `ORDER_EXECUTION` entry (negative for a buy). The 2 others differ by 0.30 and 0.07 EUR (both `size` 1, market orders); one was created on the evening of 04-22 and its ledger entry is booked the next morning, so `createdAt` is not the execution time. Cause of the difference unknown (hypothesis: `cashAmount` is an estimate at order time, or includes something the ledger does not).
- The collector visits the page and scrolls until all pages arrived (`ig.pages.orders`, `collector.orders_wait_timeout_seconds`). Not yet verified on IG: the 5 pages captured so far came from the owner's scrolling.
- `GET .../orders` (no `/history`) returned an empty list: no pending order at capture time.

### 1.8 `GET .../transactions?startDate=...&endDate=...` — cash ledger

Observed: one call from `2025-08-01T00:00:00.000Z` to the capture day. `meta: {limit: 1000, results: 400, resultsIncomplete: false}`, so the whole period was returned. Newest first, all `EUR`, 2 decimals.

```
transactions: [ {classification, category, referenceId, bookingDate, valueDate, type, delta: {amount, currency}, instrument?: {name}} ]
```

| `category` | `type` | Count | Notes |
|---|---|---|---|
| `TRANSACTION` | `ORDER_EXECUTION` | 338 | Same number as filled orders. No instrument field. |
| `MISCELLANEOUS` | `VIRTUAL_CASH_INCREASE` | 18 | No instrument, `delta` always positive. **Not only deposits:** the owner's own total of deposits is lower than the sum of these entries. Seven entries do not match a deposit: six small amounts with odd cents and one round amount (found by subset-sum, the only combination matching the owner's total). Nothing in the payload distinguishes them: the fields are identical. |
| `DIVIDEND` | `CASH_DIVIDEND` | 41 | Has `instrument.name` (name only, no ticker or id). `delta` positive. |
| `DIVIDEND` | `DIVIDEND_OPTION` | 2 | |
| `DIVIDEND` | `CAPITAL_DISTRIBUTION` | 1 | |

- `classification` is `CashTransaction` on all 400.
- No withdrawal or fee type appeared in this period. Hypothesis: none occurred. Other types may exist outside it.
- `referenceId` is unique but **matches neither `orderId` nor `orderReference`** of the 100 fetched orders. To link a transaction to an order, the only candidates are the booking date and the amount. Not needed for now.
- `valueDate` has two shapes (with and without fractional seconds).
- Dividends are identified by the instrument **name** only, so they must be matched to a position by name.

### 1.9 Instrument chart: price bars on a websocket (TradingView)

Observed on 2026-11-24 with the collector on two ETF pages (diagnostic listing every request, response content type and websocket, then the raw frames). The series is **not an HTTP response**.

- The chart of the instrument page is TradingView's charting library served by IG's own micro-frontend (`deal.ig.com/eu/mfe/chart/...`), in frames `deal.ig.com/<uuid>` and `www.tradingview-widget.com/embed-widget/tradingview-datafeed/igcom/`. None of the `fetch` or `xhr` requests of the page carries a price series. The bars arrive on the websocket `widgetdata.tradingview.com/socket.io/websocket`. A second websocket, `wtp.ig.com/lightstreamer` (IG's streaming, probably live prices), was seen; its frames were not read.
- Range selector: a `role=radiogroup` whose labels read `1J`, `1M`, `6M`, `1A`, `MAX` (the same stacked-span labels as the portfolio's selector). Each range loads about 125 bars whatever their size: `1J` 15-minute bars (from 3 days ago), `1M` 4-hour bars (from 6 weeks ago), `6M` **daily** bars (about 130, from 2026-05-27), `1A` weekly bars (126, from 2024-07), `MAX` monthly bars (88, from 2019-08 for VWCE, 80 from 2020-04 for VUAA).
- Older daily bars: after `6M`, a wheel turn over the chart canvas (`[data-name="pane-top-canvas"]`, in the chart frame) then a drag to the right makes the chart ask for older bars. Each drag brings two series messages (about 15 and 90 daily bars). One drag reaches 2025-12-29, eight drags 2021-09-01 (1333 distinct days, none twice).
- Frames: text, with messages framed `~m~<length>~m~<json>`, several per frame. Messages seen: `symbol_resolved` (`p[2]`: `name`, `pro_name` such as `TRADEGATE:VWCE`, `currency_code` `EUR`, `type` `fund`, `timezone` `Europe/Berlin`, `session`, `minmov` 1, `pricescale` 1000), `qsd`, `quote_completed`, `series_loading`, `timescale_update` (`p[1]`: `{<series id>: {s: [{i, v: [epoch seconds, open, high, low, close, volume]}], node, ns, t, lbs}}`), `series_completed`, `du` (updates of the last bar), `series_deleted`, and `~h~<n>` heartbeats.
- Facts for parsing: prices carry float32 noise (68.059998 for 68.06), so they are rounded to the symbol's price step (`pricescale` 1000: 3 decimals). Daily bars are stamped about 05:30 to 07:00 UTC (the 07:30 or 08:00 Berlin opening of the Tradegate session): the bar date is the UTC date. The bar of the current day is still in progress (VWCE: close 161.88 against 162.22 to 162.36 in IG's snapshots of the same afternoon). Weekdays without a bar since 2025-12-29: 12-31, 01-01, 04-03, 04-06, 05-01 (holidays, hypothesis).
- Listings: instrument `5a9fc525-c671-4029-af7f-4e814e0c7c43` is `TRADEGATE:VWCE` (the position's ticker on IG is VWRA, ISIN IE00BK5BQT80), instrument `967ee4d9-d84e-4f34-93e1-6f3c35cd900b` is `TRADEGATE:VUAA`; both in EUR.
- What the system does with it (benchmark.py, docs/decisions.md): the collector keeps the received frames raw, one file per run in `data/benchmark_frames/`, and stores the closed daily bars in `benchmark_bar`. It is a third-party stream, undocumented and not guaranteed stable; its terms are for the owner to check. If the format changes, the run ends `partial` and the raw frames allow a re-parse.

### 1.10 Search and watchlist check (observed 2026-11-25, exploration session: searches for SEZL and BAC, no watchlist change)

Prefix `/eu-investments-api-gateway`, host `api.ig.com`. The request bodies are those the platform sent (the recorder keeps the method and the JSON body of requests).

- **`POST .../instruments/search`**, body `{"query": "<text typed>", "pageSize": 4 | 20, "pageNumber": 0}`. The search box sent it on each keystroke group with `pageSize` 4 (drop-down: `query` `ba`, then `bac`), and the results page sent `pageSize` 20. Answer: `{meta: {pageNumber, pageSize, totalPages, totalResults}, instruments: [{id, name, logoURL, tickerCode, sectors: [text], countries: [text], instrumentType}]}`. `instrumentType` seen: `STOCK`, `ETF`. `sectors` and `countries` are French labels; the text encoding of the saved file shows replacement characters on accents (to check when parsing). `logoURL` carries a signed query string (expires, signature): never store it.
- Facts about the matches: the query `SEZL` returned 6 results with Sezzle Inc (`STOCK`, `États-Unis`) first, then ETFs whose name contains it; `bac` returned 17, Bank of America (`BAC`, `États-Unis`) first. A ticker is **not unique**: `BA` is Boeing (US) and `BA.` is BAE Systems (UK) in the same answer. **The answer has no ISIN and no exchange.** The ISIN is only in `.../instruments/{id}/details` (1.4), one call per candidate.
- **`POST .../accounts/{accountId}/watchlist/instruments`**, body `{"instrumentIds": [<uuid>, ...]}` (the ids of the results being displayed), answer `{items: [{instrumentId, inWatchlist: bool}]}`. It is a membership **check** for the ids it is given, not the list of the watchlist: all answers were `false`. `GET .../accounts/{accountId}/watchlist/instruments/{id}` gives `{inWatchlist: bool}` for one instrument (instrument page).
- The watchlist of the IG platform is not used: the owner's watchlist is the one of this application (docs/decisions.md, 2026-11-25). These two calls are only context.
- The search box: an `input` with the accessible name "Barre de recherche d'instruments" (pages `/eu/web-platform/discover/...` and the instrument page). Typing triggers the drop-down search (`pageSize` 4); the results page `/eu/web-platform/search` triggered the `pageSize` 20 search; a click on a result (button whose text is `TICKER` then the name) opens `/eu/web-platform/instrument/{id}`. **How the drop-down moves to the results page (Enter, or a link) was not recorded**, and the query string of the results page is not known.

## 2. Not observed yet

- **How the search box reaches the full results page** (key or link) and the address of that page with its query: only the drop-down (4 results) is certain to be reachable by typing.
- **The frames of `wtp.ig.com/lightstreamer`** (opened by the instrument page; probably live prices).

- **Available cash.** No dedicated endpoint was seen. The owner confirms that two figures computed locally match the cash shown on the platform: the last point of `value/history` minus the sum of the positions, and the sum of all `delta` of the ledger. The owner also says the platform shows several cash figures (total, uninvested, available) on the portfolio page, which loads the positions and the history: they are probably computed on the page. Only one figure was checked, and only once. The meaning of the other two is unknown.
- **The `instrumentType` and `details` of an ETF** (only stocks were opened).
- **An explicit exchange field.** Only the hints in 1.4.
- **Orders other than FILLED** (cancelled, rejected) and the remaining 12 pages of filled orders.
- **A transaction type for withdrawals or fees.**

## 3. Authentication-related observations

- `GET api.ig.com/clientsecurity/v2/session?fields=...` and `POST www.ig.com/fr/validate/api/session`: bodies not stored by design (auth-looking URL).
- `GET www.ig.com/fr/validate/api/encryptionkey` returns `{encryptionKey: string, timeStamp: int}`. Hypothesis: the login form encrypts the credentials in the browser before sending them. If so, the automatic login (increment 1b) must fill the real form in the browser, not replay requests.
- Login page `https://www.ig.com/fr/login`, observed on 2026-11-24 with the structure probe on a fresh profile (nothing typed). Single page, no second step, no 2FA (owner). The form is `form#loginForm` with: `input#account_id` (text, label "Email/identifiant"), `input#nonEncryptedPassword` (password, label "Mot de passe"), `input#remember` (checkbox "Enregistrer mon email/identifiant", unchecked), `input#loginbutton` (submit). Hidden fields: `password`, `keyPath`, `keyTimeout`, `locale`, `exitPath`, `action` and others. Hypothesis: the page encrypts the password into the hidden `password` field before the form is sent (consistent with the `encryptionkey` call), so the real form must be filled in the browser. No cookie banner was in the way (the OneTrust buttons exist but were not visible).
- Headers were never stored, so we do not know how the gateway authorizes its calls. Replaying requests with httpx would need that knowledge. Browser interception avoids it.
- 24 `POST` calls with a single `sensor_data` field (on `deal.ig.com` and `www.ig.com`) answer `{success: bool}` with status 201. Hypothesis: bot-detection telemetry. If so, an automated browser may be flagged more easily than a manual one. This is a risk to weigh for headless mode and auto-login.
- Headless: the owner enabled it for every sync on 2026-11-24 (`browser.headless` in `config.yaml`; `collect --visible` shows the window for one run). Before that, every full run observed was visible. Whether IG treats the headless browser differently (the telemetry above) is not known: the first headless runs are the observation, and a login or a page that fails there shows as `login_required`, `login_failed` or `error` in the sync status.

## 4. Ignored (third-party or marketing)

Intercom (messenger), OneTrust (cookie consent, geolocation, consent receipts), Optimizely (feature flags), Yahoo pixel config, and two IG content-management carousels (`www.ig.com/graphql/execute.json/frInvestments/fr_inspirationalCarousel...`). None carries portfolio data.

Also seen on the instrument pages: about 30 distinct paths on `widgetlib.trkd-hs.com/inno-data-api_IG/...` (company profile, basic quotes with dividend fields, shareholders, sustainability scores, exchange list, UI translations), authorized by `api.ig.com/eu-investments-api-gateway/inno-data-api/auth/token` (body not stored). It is a third-party market-data widget library embedded by IG. Observation only: using it as a data source is a later decision, and it is not IG's portfolio API.

## 5. Platform pages

Given by the owner on 2026-11-24 (addresses of the pages he browsed, no account identifier in them). The endpoint each page triggers is what the owner reported plus the capture timing; it was not verified page by page.

| Page | Address | Triggers (observed or reported) |
|---|---|---|
| Login | `https://www.ig.com/fr/login` | `encryptionkey`, `validate/api/session` |
| Portfolio | `https://deal.ig.com/eu/web-platform/portfolio` | `assets` pages 0 and 1, then `value/history`, within about 2 s of each other; `prices/{id}` polling |
| Activity (deposits, withdrawals, dividends) | `https://deal.ig.com/eu/web-platform/activity` | `transactions` |
| Executed orders | `https://deal.ig.com/eu/web-platform/orders/executed` | `orders/history`, 20 per page; the 5 pages captured came from scrolling. Visited by the collector since increment 6 (see decisions.md). |
| Instrument | `https://deal.ig.com/eu/web-platform/instrument/{instrumentId}` | `instruments/{id}`, `instruments/{id}/details` (ISIN), `assets/{id}`, `watchlist/instruments/{id}`, `prices/{id}`, third-party widgets; the chart's bars on a websocket (1.9). The collector visits the two reference ETF pages once a day. |

`{instrumentId}` is the UUID found in the positions. The collector reads these addresses from `config.yaml`.

## 6. Stability

Nothing here is documented by IG, so none of it is guaranteed stable. Raw responses are kept so that parsing can be redone if the format changes.
