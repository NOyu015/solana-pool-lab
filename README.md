# SolanaPoolLab

**Survivorship-Bias-Free Solana DEX Backtester, Concentrated LP IL-vs-Fee Planner, and Execution-Quality Auditor** — built for the CoinGecko *Long Tail* Solana Hackathon (**Trading & Financial Markets** track).

## Why SolanaPoolLab?

Most crypto backtesters silently lie about Solana DEX performance:
1. They test only surviving large-cap tokens on centralized-exchange mid-prices (ignoring dead/thin pools).
2. They assume zero swap fees and zero AMM price impact, turning losing strategies into fake `+40%` equity curves.
3. LP calculators quote headline fee APR without simulating real historical **Impermanent Loss** or **% Time In-Range** across Raydium, Orca, and Meteora.

**SolanaPoolLab** fixes all three using live **CoinGecko Onchain API** pool OHLCV, TVL, volume, and trade feeds paired with **Solana Mainnet RPC**.

## Core Modules

1. **DEX Strategy Backtester (`POST /api/backtest`)**
   - Supports any Solana pool (Raydium, Orca Whirlpool, Meteora DLMM, PumpSwap) — including thin or severely drawn-down pools.
   - Models exact DEX swap fee (bps) + constant-product AMM price impact $\frac{\text{order\_usd}}{0.5 \cdot \text{TVL} + \text{order\_usd}}$ + priority/MEV slippage.
   - Displays **Gross vs Net Return**, **Fee Drag**, **Slippage Drag**, **Sharpe / Sortino**, **Max Drawdown**, **Survivorship-Bias Warnings**, Equity Curve SVG, and Trade Ledger.
2. **Concentrated & Full-Range LP Planner (`POST /api/lp-plan`, `GET /api/lp-compare`)**
   - Exact Uniswap v2 / v3 (Orca Whirlpool / Raydium CLMM) Impermanent Loss math over real hourly pool OHLCV candles.
   - Reports **% Time In-Range**, **Capital Efficiency Multiplier**, **Realized Fee Income vs IL**, **Net LP vs 50/50 HODL**, and **Multi-DEX Side-by-Side Comparison**.
3. **Execution-Quality & Solana Wallet Auditor (`GET /api/execution-audit`, `GET /api/wallet`)**
   - Audits recent live pool fills from CoinGecko Onchain `/trades` against median execution price to quantify hidden slippage in bps and USD.
   - Connects Phantom / Solflare (or accepts any Solana public key read-only) to fetch live SOL + SPL balances via Solana Mainnet RPC (`getBalance`, `getTokenAccountsByOwner`) and value them with CoinGecko `/simple/price`.

## CoinGecko API Usage

- **Spot Prices**: `GET /api/v3/simple/price` (`COINGECKO_API_KEY` / `COINGECKO_PRO_API_KEY` automatically supported via `x-cg-demo-api-key` / `x-cg-pro-api-key`).
- **Onchain Solana Pools, OHLCV & Trades**:
  - `GET /networks/solana/trending_pools`
  - `GET /networks/solana/tokens/{mint}/pools`
  - `GET /networks/solana/pools/{address}`
  - `GET /networks/solana/pools/{address}/ohlcv/hour`
  - `GET /networks/solana/pools/{address}/trades`
  - Automatically upgrades to `https://pro-api.coingecko.com/api/v3/onchain` when `COINGECKO_PRO_API_KEY` is set, with zero-key public CoinGecko Onchain (`api.geckoterminal.com/api/v2`) fallback and built-in TTL caching.

## Quickstart (Zero External Dependencies)

```bash
git clone https://github.com/NOyu015/solana-pool-lab.git
cd solana-pool-lab
python3 -m solana_pool_lab --port 8810
# Open http://localhost:8810
```

Run the deterministic math & API test suite:

```bash
pytest -v
```

## License

MIT
