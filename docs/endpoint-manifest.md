# Endpoint manifest
#
# This is the machine-checked source of truth for "what does this project
# capture" — kept separate from prose in README.md so a script can diff it
# against the live spec instead of a human re-reading a table and hoping
# nothing was missed. Update this file in the same commit as any client.py
# change that adds or removes an endpoint.
#
# Format: one "METHOD /path" per line. Paths with {param} segments match
# any concrete value in that position (see check_endpoint_coverage.py).
#
# Lines starting with `!` declare deliberately-out-of-scope surface: endpoints
# the checker should acknowledge and suppress instead of flagging as gaps.
# This manifest deliberately lists every known GET explicitly, so a newly
# documented GET is a failing coverage gap; only mutating methods are broadly
# suppressed. METHOD may be `*` (any verb); PATH may contain `*`.

[kalshi]
GET /account/api_usage_level/volume_progress
GET /account/endpoint_costs
GET /account/limits
GET /api_keys
GET /communications/block-trade-proposals
GET /communications/id
GET /communications/quotes
GET /communications/quotes/{quote_id}
GET /communications/rfqs
GET /communications/rfqs/{rfq_id}
GET /communications/rfqs/{rfq_id}/quotes/{quote_id}
GET /events
GET /events/{event_ticker}
GET /events/{event_ticker}/metadata
GET /events/fee_changes
GET /events/multivariate
GET /exchange/schedule
GET /exchange/status
GET /exchange/user_data_timestamp
GET /fcm/orders
GET /fcm/positions
GET /historical/cutoff
GET /historical/fills
GET /historical/markets
GET /historical/markets/{ticker}
GET /historical/markets/{ticker}/candlesticks
GET /historical/orders
GET /historical/positions
GET /historical/trades
GET /incentive_programs
GET /live_data/batch
GET /live_data/events/{event_ticker}
GET /live_data/milestone/{milestone_id}
GET /live_data/milestone/{milestone_id}/game_stats
GET /live_data/{type}/milestone/{milestone_id}
GET /live_data/weather/{city}
GET /markets
GET /markets/candlesticks
GET /markets/orderbooks
GET /markets/{ticker}
GET /markets/{ticker}/orderbook
GET /markets/trades
GET /milestones
GET /milestones/{milestone_id}
GET /multivariate_event_collections
GET /multivariate_event_collections/{collection_ticker}
GET /portfolio/balance
GET /portfolio/deposits
GET /portfolio/fills
GET /portfolio/intra_exchange_instance_transfers
GET /portfolio/intra_exchange_instance_transfers/{transfer_id}
GET /portfolio/order_groups
GET /portfolio/order_groups/{order_group_id}
GET /portfolio/orders
GET /portfolio/orders/{order_id}
GET /portfolio/orders/{order_id}/queue_position
GET /portfolio/orders/queue_positions
GET /portfolio/positions
GET /portfolio/settlements
GET /portfolio/subaccounts/balances
GET /portfolio/subaccounts/netting
GET /portfolio/subaccounts/transfers
GET /portfolio/summary/total_resting_order_value
GET /portfolio/target_balance_allocation
GET /portfolio/withdrawals
GET /search/filters_by_sport
GET /search/tags_by_categories
GET /series
GET /series/fee_changes
GET /series/{series_ticker}
GET /series/{series_ticker}/events/{ticker}/candlesticks
GET /series/{series_ticker}/events/{ticker}/forecast_percentile_history
GET /series/{series_ticker}/markets/{ticker}/candlesticks
GET /structured_targets
GET /structured_targets/{structured_target_id}

# All state-changing operations remain deliberately unavailable. The broad
# patterns do not hide new GET surface, which must always be reviewed.
! POST /*   # mutating methods are outside the project scope
! PUT /*    # mutating methods are outside the project scope
! PATCH /*  # mutating methods are outside the project scope
! DELETE /* # mutating methods are outside the project scope

[kalshi-perpetuals]
GET /account/limits/perps
GET /margin/balance
GET /margin/cross/positions/{ticker}/exit_trigger
GET /margin/enabled
GET /margin/exchange/status
GET /margin/fcm/subtraders/risk_controls
GET /margin/fee_tiers
GET /margin/fills
GET /margin/funding_history
GET /margin/funding_rates/estimate
GET /margin/funding_rates/historical
GET /margin/isolated/positions/{ticker}/exit_trigger
GET /margin/markets
GET /margin/markets/{ticker}
GET /margin/markets/{ticker}/candlesticks
GET /margin/markets/{ticker}/orderbook
GET /margin/notional_risk_limit
GET /margin/order_groups
GET /margin/order_groups/{order_group_id}
GET /margin/orders
GET /margin/orders/{order_id}
GET /margin/positions
GET /margin/risk
GET /margin/risk_parameters
GET /margin/trades
! POST /*   # mutating methods are outside the project scope
! PUT /*    # mutating methods are outside the project scope
! PATCH /*  # mutating methods are outside the project scope
! DELETE /* # mutating methods are outside the project scope

[polymarket-gamma]
GET /comments
GET /comments/{id}
GET /comments/user_address/{user_address}
GET /markets
GET /events
GET /series
GET /tags
GET /sports
GET /teams
GET /sports/market-types
GET /markets/keyset
GET /events/keyset
GET /markets/{id}
GET /markets/{id}/tags
GET /markets/slug/{slug}
GET /events/{id}
GET /events/{id}/tags
GET /events/slug/{slug}
GET /series/{id}
GET /tags/{id}
GET /tags/{id}/related-tags
GET /tags/{id}/related-tags/tags
GET /tags/slug/{slug}
GET /tags/slug/{slug}/related-tags
GET /tags/slug/{slug}/related-tags/tags
GET /public-profile
GET /public-search

# CLOB is a separate host (clob.polymarket.com) from Gamma. Paths are keyed by
# ERC-1155 token id (a Gamma market's clobTokenIds), not conditionId. The
# daily documentation synchronizer is the evidence source for this manifest;
# Polymarket has no canonical downloadable OpenAPI document for every host.
[polymarket-clob]
GET /book
GET /builder/trades
GET /clob-markets/{condition_id}
GET /data/order/{orderID}
GET /data/orders
GET /data/trades
GET /prices-history
GET /fee-rate
GET /fee-rate/{token_id}
GET /last-trade-price
GET /last-trades-prices
GET /midpoint
GET /midpoints
GET /price
GET /prices
GET /rebates/current
GET /rewards/markets/{condition_id}
GET /rewards/markets/current
GET /rewards/markets/multi
GET /rewards/user
GET /rewards/user/markets
GET /rewards/user/percentages
GET /rewards/user/total
GET /sampling-markets
GET /sampling-simplified-markets
GET /simplified-markets
GET /spread
GET /tick-size
GET /tick-size/{token_id}
GET /time

[polymarket-data]
GET /activity
GET /closed-positions
GET /holders
GET /live-volume
GET /oi
GET /positions
GET /traded
GET /trades
GET /v1/accounting/snapshot
GET /v1/activity/combos
GET /v1/builders/leaderboard
GET /v1/builders/volume
GET /v1/leaderboard
GET /v1/market-positions
GET /v1/positions/combos
GET /value

[polymarket-perpetuals]
GET /v1/account/auto-cancel
GET /v1/account/balances
GET /v1/account/config
GET /v1/account/credentials
GET /v1/account/deposits
GET /v1/account/equity
GET /v1/account/fills
GET /v1/account/funding
GET /v1/account/internal-transfers
GET /v1/account/limits
GET /v1/account/notifications
GET /v1/account/open-orders
GET /v1/account/orders
GET /v1/account/pnl
GET /v1/account/portfolio
GET /v1/account/referral
GET /v1/account/rewards
GET /v1/account/stats
GET /v1/account/withdrawals
GET /v1/info/assets
GET /v1/info/bbo
GET /v1/info/book
GET /v1/info/exchange
GET /v1/info/fees
GET /v1/info/funding
GET /v1/info/index
GET /v1/info/instruments
GET /v1/info/invite
GET /v1/info/klines
GET /v1/info/limit-tiers
GET /v1/info/mark-history
GET /v1/info/ping
GET /v1/info/portfolio
GET /v1/info/position-fills
GET /v1/info/statistics
GET /v1/info/tickers
GET /v1/info/time
GET /v1/info/trades

[polymarket-bridge]
GET /status/{address}
GET /supported-assets

[polymarket-combos-rfq]
GET /v1/rfq/combo-markets

[polymarket-relayer]
GET /deployed
GET /nonce
GET /relayer/api/keys
GET /relay-payload
GET /transaction
GET /transactions
