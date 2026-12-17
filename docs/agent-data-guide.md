# Agent data guide: querying the captured memory

This guide is for AI agents (and people) who **analyse the captured data**,
as opposed to changing the project (that is what `AGENTS.md` covers). It is the
map of the database, plus the traps that give wrong answers. `AGENTS.md` points
here, so an agent opened inside this repository loads it on its own.

## Access (read-only)

- Run SQL only with the reader roles, through the database container:

  ```bash
  docker compose exec -T db psql -U polymarket_bi -d polymarket -X -A -F ' | ' -c "<SQL>"
  docker compose exec -T db psql -U kalshi_bi -d kalshi -X -A -F ' | ' -c "<SQL>"
  ```

- Never use the `postgres` user. Never read `.env`. Never write, alter or delete.
- Never touch `restricted_raw` (the reader roles have no access, on purpose).
- Add `LIMIT` while exploring. Prefer aggregates over dumping rows.

## Two separate databases

`kalshi` and `polymarket` cannot be joined in SQL. Query each one separately and
compare the results yourself. Market IDs and units differ between them, and each
source brings a different kind of data in a different volume.

## Layers (use the highest layer that answers the question)

1. `analytics.*`: ready-made views. A fresh public installation provides
   `integration_health`; list the views actually present with `\dv analytics.*`.
   Some separately customized installations have additional views, but do not
   assume that `gold_market_src`, `contract_drift`, or
   `contract_drift_summary` exist in the public edition.
2. `raw.markets`, `raw.events`, `raw.series`, ...: one row per **snapshot** of
   each thing, never overwritten. Columns: the key (`condition_id` on
   polymarket; `ticker` and `event_ticker` on kalshi), `_observed_at` (when it
   was seen), `_stored_at`, and `_payload` (the full JSON as the platform sent it).
3. `raw.endpoint_responses`: the untouched original responses (exact bytes,
   SHA-256, `http_status`). The source of truth. Use it for audits, not for
   everyday analysis.

Other schemas: `operations.*` (capture tasks, runs, endpoint registry,
`contract_changes`) and `compliance.*` (rule-based flags, not legal conclusions).

## Traps that give wrong answers

- **Time.** A market has many rows. Pick a date, or use the latest row per key
  (`DISTINCT ON (condition_id) ... ORDER BY condition_id, _observed_at DESC`),
  and always say which date a number is from.
- **Stale "latest".** Many markets were seen once and never again. Check
  `_observed_at` before calling any number "current".
- **Text numbers.** Values inside `_payload` are often text. Cast them:
  `(_payload->>'volumeNum')::numeric`.
- **Polymarket `outcomePrices`** is a JSON array stored as text:
  `((_payload->>'outcomePrices')::jsonb->>0)::numeric`. Index 0 matches the
  first entry of `outcomes` (usually "Yes"). Verify.
- **The price may be misleading.** In some snapshots, `outcomePrices` matches
  the middle of `bestBid` and `bestAsk`; verify rather than assume this always
  holds. When the gap (`bestAsk - bestBid`) is wide, that middle can be
  arithmetic nobody offered. Before saying "the market thinks X%", read
  `bestBid`, `bestAsk`, `spread`, `lastTradePrice` and `volumeNum` (all in
  `_payload`). If the gap is over 10 cents, or the price is far from
  `lastTradePrice`, say the price is unreliable and show those fields.
- **Kalshi.** Most captured tickers are auto-generated multi-leg combinations
  (multivariate events). Filter on title or event before saying "Kalshi markets".
- **Volume units are not confirmed.** Report "volume as reported". Do not
  convert to dollars unless you checked the platform documentation.

## Before analysing, always do this first

Check how much data sits behind the subject and period you were asked about:
how many snapshots, over which days. Every statement should say what it rests on.

```sql
SELECT _observed_at::date AS day,
       count(*)           AS snapshots
FROM raw.markets
WHERE _payload->>'question' ILIKE '%<words from the market question>%'
  AND _observed_at >= '<from>' AND _observed_at < '<to>'
GROUP BY 1
ORDER BY 1;
```

If price history was filled in from a platform's public endpoint, it lives
outside `raw.*`. Say which points were captured and which were filled in.

## Checking one price

```sql
SELECT to_char(_observed_at, 'MM-DD HH24:MI')                           AS seen,
       ((_payload->>'outcomePrices')::jsonb->>0)::numeric               AS shown,
       (_payload->>'bestBid')::numeric                                  AS bid,
       (_payload->>'bestAsk')::numeric                                  AS ask,
       (_payload->>'bestAsk')::numeric - (_payload->>'bestBid')::numeric AS gap,
       (_payload->>'lastTradePrice')::numeric                           AS last_trade,
       (_payload->>'volumeNum')::numeric                                AS volume
FROM raw.markets
WHERE condition_id = '<condition_id of the market>'
  AND _observed_at BETWEEN '<from>' AND '<to>'
ORDER BY _observed_at;
```

## How to answer

- Separate what the **data** shows from what you infer or know from outside it.
- State the period, the number of snapshots, and the main caveat.
- Market prices are crowd estimates, not facts or forecasts you can rely on.
- No investment, trading or legal advice.
