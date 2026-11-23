# IG endpoints observed

Source: one exploration session on 2026-11-23 (Edge, French platform, one account, 51 JSON responses, 17 distinct endpoints).
Method: structure summary (keys and types), plus a format profile of the useful responses (number precision, string shapes) and boolean consistency checks. No monetary value was read.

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
| `updatedAt` | string ending in `Z`, 26 to 27 chars | Per position. 19 distinct dates over 37 positions, so some prices are not from the same day. |

Consistency checks on all 37 positions (tolerance 0.01):
- `size × lastPrice.amount = currentValue.amount`: 37/37.
- `size × averagePrice.amount = bookCost.amount`: 37/37.
- `currentValue − bookCost = totalProfitAndLossAmount`: 37/37.
- Sum of the positions' `currentValue` = `summary.currentValue`: true.

Parsing rule: read numbers as `Decimal` from the raw JSON text (`json.loads(text, parse_float=Decimal)`), never as float.

### 1.2 `GET .../value/history?timeRange=ONE_MONTH` — total value history

Observed: `{currency, totalValueSnapshots: [{pointInTime, value, changeAmount, changeRatio}]}`. 31 points, one per day (24 h gap), `pointInTime` is a date without time, `currency` is `EUR`. `changeAmount` is an integer or a float.

Hypothesis: `value` includes cash. The last point is greater than `summary.currentValue` of the positions. To confirm against the cash shown on the platform. Other `timeRange` values were not observed.

### 1.3 Low value

`GET api.ig.com/productapplicationsgateway/client/{clientId}/account/{accountId}/pendingrequirementswithstatus` returns `{pendingRequirements: [], accountStatusCode: string}`. Observed, no use for the portfolio so far.

## 2. Not observed yet

Needed by `CLAUDE.md` section 4 and absent from the session:
- **Available cash** (liquidités). No endpoint observed. Hypothesis: it is on a page that was not visited.
- **ISIN, exchange (place de cotation), instrument currency** if different from EUR. Only an opaque id, a ticker and euro amounts were seen.
- **Transactions, dividends, fees.**
- **Per-position detail pages.**

A second exploration session on those pages is needed. Cash and the transaction history are the priority.

## 3. Authentication-related observations

- `GET api.ig.com/clientsecurity/v2/session?fields=...` and `POST www.ig.com/fr/validate/api/session`: bodies not stored by design (auth-looking URL).
- `GET www.ig.com/fr/validate/api/encryptionkey` returns `{encryptionKey: string, timeStamp: int}`. Hypothesis: the login form encrypts the credentials in the browser before sending them. If so, the automatic login (increment 1b) must fill the real form in the browser, not replay requests.
- Headers were never stored, so we do not know how the gateway authorizes its calls. Replaying requests with httpx would need that knowledge. Browser interception avoids it.
- 24 `POST` calls with a single `sensor_data` field (on `deal.ig.com` and `www.ig.com`) answer `{success: bool}` with status 201. Hypothesis: bot-detection telemetry. If so, an automated browser may be flagged more easily than a manual one. This is a risk to weigh for headless mode and auto-login.

## 4. Ignored (third-party or marketing)

Intercom (messenger), OneTrust (cookie consent, geolocation, consent receipts), Optimizely (feature flags), Yahoo pixel config, and two IG content-management carousels (`www.ig.com/graphql/execute.json/frInvestments/fr_inspirationalCarousel...`). None carries portfolio data.

## 5. Stability

Nothing here is documented by IG, so none of it is guaranteed stable. Raw responses are kept so that parsing can be redone if the format changes.
