# SolanaPoolLab

**Honest numbers for Solana DEX traders and LPs: strategy backtests that pay real fees and price impact, LP fee-vs-impermanent-loss planning, and execution-cost audits — all on live CoinGecko Onchain data plus Solana Mainnet RPC.**

Demo video (2:29): https://youtu.be/KYvkQ94e4FA

## Who it's for

- **Solana traders** comparing simple long/flat strategies after estimated swap costs.
- **Liquidity providers** exploring hypothetical full-range or concentrated positions.
- **Treasury teams** reviewing pool activity and inspecting a wallet's read-only holdings.

Pool discovery and market history come from CoinGecko Onchain data. The app flags some thin, inactive, or sharply drawn-down pools, but it does **not** have a historical universe of pools that later disappeared.

## Three modules

1. **DEX strategy backtester** — Runs `ema_cross` (EMA 8/24), `mean_reversion`, `vol_breakout`, or `buy_and_hold` on pool OHLCV. It reports gross and net returns, estimated costs, risk metrics, a trade ledger, and pool warnings. The one-way cost estimate is:

   `min(0.50, max(fee_bps, 0)/10,000 + trade_usd/(0.5 × max(TVL_usd, 1) + trade_usd) + max(extra_slippage_bps, 0)/10,000)`

   The terms are the swap fee, a constant-product AMM impact approximation, and extra slippage; the combined rate is capped at 50%. Costs are applied on position changes. Sharpe is `(mean bar return / sample standard deviation) × √periods_per_year`; Sortino uses the same annualization and mean, divided by the root-mean-square of negative bar returns (including zero for non-negative bars). The annual periods are 8,760 for `hour`, 365 for `day`, and 35,040 for other timeframe labels.

2. **LP impermanent-loss vs. fee planner** — Simulates a hypothetical deposit and reports time in range, estimated fees, IL, and LP value versus 50/50 hold. For full-range positions, `IL = 2√r/(1+r) − 1`, where `r` is the price ratio to the initial candle. For a concentrated band with price-ratio bounds `pa` and `pb`, it calculates initial unit-liquidity holdings `x0 = max(0, 1 − 1/√pb)` and `y0 = max(0, 1 − √pa)`, then `V_hold = x0·r + y0`. LP holdings are `(1/√pa − 1/√pb, 0)` below the range, `(0, √pb − √pa)` above it, or `(1/√r − 1/√pb, √r − √pa)` inside it; `IL = (r·xLP + yLP)/V_hold − 1`. At `range_pct = 0` the implementation uses near-full-range bounds (`10⁻⁶` to `10⁶`). Fee income is an estimate based on the observed 24-hour volume/TVL ratio and fee tier, scaled hourly by the modeled capital-efficiency factor while in range—not fees collected by an LP position.

3. **Execution and wallet audit** — Compares pool trades returned by CoinGecko with the median price in that same sample. It estimates direction-adjusted slippage and sums positive estimated slippage in USD. The wallet view reads SOL and SPL token-account balances and applies CoinGecko spot prices where token IDs are known.

## Risk & limitations

- The web UI requests **hourly** OHLCV for backtests and LP scenarios. This is historical candle data, not transaction-by-transaction strategy execution.
- The impact calculation is an approximation using pool TVL as a proxy for reserves; it is not a route quote or a simulator for every AMM curve.
- Execution-audit comparisons use the sample median as their reference, not an independent oracle or pre-trade quote. The result is an estimate, not a definitive measure of execution quality.
- Pool fee tiers may be approximate: a percent in the pool name is parsed when available; otherwise a DEX-specific default (or a 25 bps fallback) is inferred. You can override the fee in the API.
- Wallet connection is read-only. The app requests a public key and reads balances; it does not sign or submit transactions. Unknown SPL tokens can be shown without a CoinGecko price.
- Warnings flag selected thin, stale, and severe-drawdown conditions. They do not reconstruct delisted or dead pools, and results are not investment advice.

## CoinGecko data in the product

The app uses the public GeckoTerminal-compatible Onchain API by default and switches to the CoinGecko Pro Onchain base URL when `COINGECKO_PRO_API_KEY` is set. Spot prices use the CoinGecko API.

| CoinGecko endpoint | What it drives |
| --- | --- |
| `GET /networks/solana/trending_pools` | Trending-pool list |
| `GET /search/pools?query=…&network=solana` | General pool search |
| `GET /networks/solana/tokens/{mint}/pools` | Pool search for known token symbols or a mint |
| `GET /networks/solana/pools/{address}` | Pool details used for analysis |
| `GET /networks/solana/pools/{address}/ohlcv/hour` | Hourly candles for backtests and LP scenarios |
| `GET /networks/solana/pools/{address}/trades` | Trade sample for the execution audit |
| `GET /simple/price?ids=…&vs_currencies=usd` | Wallet holding valuations (known CoinGecko IDs) |

Onchain requests use `https://api.geckoterminal.com/api/v2` without a Pro key and `https://pro-api.coingecko.com/api/v3/onchain` with one. Spot requests use `https://api.coingecko.com/api/v3` (or the Pro API base URL with a Pro key). A Demo key is sent to the Spot API; it does not switch the Onchain API to Pro.

## Solana usage

Wallet inspection calls Solana Mainnet RPC `getBalance` and `getTokenAccountsByOwner` (parsed SPL Token Program accounts), then values known assets using CoinGecko Spot prices. Phantom and Solflare browser providers can connect to supply a public key; alternatively, paste an address. No transaction signing or submission is implemented.

## Quickstart

Requirements: Python 3.10+. The app has no runtime pip dependencies and uses the Python standard library.

```bash
git clone https://github.com/NOyu015/solana-pool-lab.git
cd solana-pool-lab
python3 -m solana_pool_lab --port 8810
```

Open <http://localhost:8810>. Optional API keys:

```bash
export COINGECKO_API_KEY="your-demo-key"
# Or use a Pro key (takes precedence over the Demo key):
export COINGECKO_PRO_API_KEY="your-pro-key"
```

Run the deterministic quant tests:

```bash
python3 tests/run_tests.py
```

## HTTP API

| Method and path | Purpose |
| --- | --- |
| `GET /api/health` | App version, key mode, and known token symbols |
| `GET /api/pools/trending?limit=12` | Trending Solana pools |
| `GET /api/pools/search?q=SOL&limit=12` | Search by symbol, mint, or pool address |
| `GET /api/lp-compare?q=SOL&deposit_usd=10000` | Rank matching pools for an LP comparison |
| `GET /api/execution-audit?pool={pool_address}` | Audit up to 100 returned pool trades |
| `GET /api/wallet?address={public_key}` | Read-only wallet snapshot |
| `POST /api/backtest` | Backtest a strategy on the selected pool's candles |
| `POST /api/lp-plan` | Simulate an LP position on hourly candles |

Backtest JSON fields accepted by the server:

| Field | Meaning |
| --- | --- |
| `pool_address` | Required Solana pool address |
| `strategy` | `ema_cross` (default), `mean_reversion`, `vol_breakout`, or `buy_and_hold` |
| `trade_size_usd` | Trade size; defaults to 5000 and is floored at 10 |
| `timeframe` | Candle timeframe; defaults to `hour` |
| `limit` | Candle count; defaults to 168 (the data client bounds it to 24–500) |
| `fee_bps` | Optional fee override; otherwise uses the pool's inferred tier |
| `extra_slippage_bps` | Extra slippage estimate; defaults to 5 |

Example:

```bash
curl -X POST http://localhost:8810/api/backtest \
  -H 'Content-Type: application/json' \
  -d '{
    "pool_address": "YOUR_SOLANA_POOL_ADDRESS",
    "strategy": "ema_cross",
    "trade_size_usd": 5000,
    "timeframe": "hour",
    "limit": 168,
    "fee_bps": 25,
    "extra_slippage_bps": 5
  }'
```

The LP-plan body accepts `pool_address` (required), `deposit_usd` (default 10000, minimum 10), `range_pct` (default 20; `0` selects full range), `limit` (default 168), and optional `fee_bps`.

## Built for the hackathon

Built from scratch during the CoinGecko Long Tail hackathon in December 2026.

## License

MIT
