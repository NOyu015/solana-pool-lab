"""Deterministic quantitative finance engine for Solana DEX backtesting, LP IL, and execution audit."""

from __future__ import annotations

import math
from typing import Any

HOURS_PER_YEAR = 8760.0


def _ema(values: list[float], span: int) -> list[float]:
    if not values:
        return []
    alpha = 2.0 / (span + 1.0)
    out = [values[0]]
    for x in values[1:]:
        out.append(alpha * x + (1.0 - alpha) * out[-1])
    return out


def _max_drawdown(equity: list[float]) -> float:
    if not equity:
        return 0.0
    peak = equity[0]
    mdd = 0.0
    for v in equity:
        if v > peak:
            peak = v
        if peak > 0:
            dd = (peak - v) / peak
            if dd > mdd:
                mdd = dd
    return mdd


def _sharpe_and_sortino(returns: list[float], periods_per_year: float) -> tuple[float, float]:
    n = len(returns)
    if n < 2:
        return 0.0, 0.0
    mean = sum(returns) / n
    var = sum((r - mean) ** 2 for r in returns) / (n - 1)
    sd = math.sqrt(max(var, 0.0))
    ann = math.sqrt(periods_per_year)
    sharpe = (mean / sd) * ann if sd > 1e-12 else 0.0
    downside = [min(0.0, r) ** 2 for r in returns]
    dsd = math.sqrt(sum(downside) / n)
    sortino = (mean / dsd) * ann if dsd > 1e-12 else 0.0
    return sharpe, sortino


def estimate_one_way_cost_rate(
    trade_size_usd: float,
    reserve_usd: float,
    fee_bps: float,
    extra_slippage_bps: float = 5.0,
) -> dict[str, float]:
    """Constant-product AMM price impact + DEX swap fee + priority/MEV slippage."""
    fee_rate = max(0.0, fee_bps) / 10000.0
    extra_rate = max(0.0, extra_slippage_bps) / 10000.0
    safe_tvl = max(reserve_usd, 1.0)
    # Constant-product impact for swapping trade_size_usd against one side (TVL / 2):
    # impact = trade / (TVL/2 + trade)
    impact_rate = trade_size_usd / (0.5 * safe_tvl + trade_size_usd)
    total_rate = min(0.50, fee_rate + extra_rate + impact_rate)
    return {
        "fee_bps": round(fee_rate * 10000.0, 2),
        "impact_bps": round(impact_rate * 10000.0, 2),
        "extra_slippage_bps": round(extra_rate * 10000.0, 2),
        "total_one_way_bps": round(total_rate * 10000.0, 2),
        "total_one_way_rate": total_rate,
    }


def survivorship_warnings(pool: dict[str, Any], candles: list[dict[str, Any]]) -> list[dict[str, str]]:
    """Flag dying/rugged/thin-liquidity pools so backtests never hide survivorship bias."""
    flags: list[dict[str, str]] = []
    tvl = float(pool.get("reserve_usd") or 0.0)
    vol24 = float(pool.get("volume_24h_usd") or 0.0)
    if tvl < 50_000:
        flags.append(
            {
                "severity": "HIGH",
                "code": "THIN_LIQUIDITY",
                "detail": f"Pool TVL is only ${tvl:,.0f}; real execution suffers heavy AMM price impact.",
            }
        )
    elif tvl < 250_000:
        flags.append(
            {
                "severity": "MEDIUM",
                "code": "MODERATE_LIQUIDITY",
                "detail": f"Pool TVL is ${tvl:,.0f}; orders above $5,000 will incur noticeable slippage.",
            }
        )
    if tvl > 0 and vol24 / tvl < 0.05:
        flags.append(
            {
                "severity": "MEDIUM",
                "code": "STALE_POOL",
                "detail": f"24h volume/TVL ratio is {vol24 / tvl:.3f}; pool activity is low or decaying.",
            }
        )
    if len(candles) >= 5:
        closes = [c["c"] for c in candles if c["c"] > 0]
        if closes:
            peak = max(closes)
            last = closes[-1]
            dd = (peak - last) / peak if peak > 0 else 0.0
            if dd >= 0.65:
                flags.append(
                    {
                        "severity": "HIGH",
                        "code": "SEVERE_DRAWDOWN_POOL",
                        "detail": f"Token is down {dd * 100:.1f}% from window peak — classic survivorship-bias trap if omitted.",
                    }
                )
    if not flags:
        flags.append(
            {
                "severity": "INFO",
                "code": "HEALTHY_DEPTH",
                "detail": f"Active Solana pool (TVL ${tvl:,.0f}, 24h Vol ${vol24:,.0f}). Fees & AMM impact still modeled explicitly.",
            }
        )
    return flags


def run_backtest(
    pool: dict[str, Any],
    candles: list[dict[str, Any]],
    strategy: str = "ema_cross",
    trade_size_usd: float = 5000.0,
    fee_bps: float | None = None,
    extra_slippage_bps: float = 5.0,
    timeframe: str = "hour",
) -> dict[str, Any]:
    """Run a realistic long/flat Solana DEX strategy backtest with explicit fee + AMM impact drag."""
    if len(candles) < 12:
        raise ValueError(f"Need at least 12 candles for backtesting (got {len(candles)}).")

    closes = [float(c["c"]) for c in candles]
    highs = [float(c["h"]) for c in candles]
    lows = [float(c["l"]) for c in candles]
    times = [int(c["t"]) for c in candles]
    n = len(closes)

    used_fee_bps = float(pool.get("fee_bps", 25.0)) if fee_bps is None else float(fee_bps)
    cost_model = estimate_one_way_cost_rate(
        trade_size_usd=trade_size_usd,
        reserve_usd=float(pool.get("reserve_usd") or 0.0),
        fee_bps=used_fee_bps,
        extra_slippage_bps=extra_slippage_bps,
    )
    one_way_fee = cost_model["fee_bps"] / 10000.0
    one_way_slip = (cost_model["impact_bps"] + cost_model["extra_slippage_bps"]) / 10000.0

    # Generate causal position signals pos[t] in {0.0, 1.0} decided at close of bar t, applied to bar t -> t+1
    pos = [0.0] * n
    if strategy == "buy_and_hold":
        pos = [1.0] * n
    elif strategy == "ema_cross":
        fast = _ema(closes, 8)
        slow = _ema(closes, 24)
        for i in range(n):
            pos[i] = 1.0 if fast[i] > slow[i] else 0.0
    elif strategy == "mean_reversion":
        win = min(20, max(6, n // 5))
        cur = 0.0
        for i in range(win, n):
            window = closes[i - win : i]
            mean = sum(window) / win
            sd = math.sqrt(sum((x - mean) ** 2 for x in window) / win)
            z = (closes[i] - mean) / max(sd, 1e-12)
            if z < -1.1:
                cur = 1.0
            elif z > 0.4:
                cur = 0.0
            pos[i] = cur
    elif strategy == "vol_breakout":
        win = min(16, max(5, n // 6))
        cur = 0.0
        for i in range(win, n):
            hi = max(highs[i - win : i])
            lo = min(lows[i - win : i])
            mid = 0.5 * (hi + lo)
            if closes[i] >= hi * 0.999:
                cur = 1.0
            elif closes[i] < mid:
                cur = 0.0
            pos[i] = cur
    else:
        raise ValueError(f"Unknown strategy: {strategy}")

    gross_eq = [1.0]
    net_eq = [1.0]
    hodl_eq = [1.0]
    gross_rets: list[float] = []
    net_rets: list[float] = []
    trades: list[dict[str, Any]] = []

    prev_pos = 0.0
    total_fee_drag = 0.0
    total_slip_drag = 0.0
    entry_price: float | None = None
    win_trades = 0
    closed_trades = 0
    gross_profit = 0.0
    gross_loss = 0.0

    for i in range(n - 1):
        target = pos[i]
        delta = abs(target - prev_pos)
        fee_c = delta * one_way_fee
        slip_c = delta * one_way_slip
        total_fee_drag += fee_c
        total_slip_drag += slip_c

        if delta > 0:
            action = "BUY" if target > prev_pos else "SELL"
            pnl_pct = None
            if action == "BUY":
                entry_price = closes[i]
            elif action == "SELL" and entry_price is not None and entry_price > 0:
                raw_trade_ret = (closes[i] / entry_price - 1.0) - 2.0 * (one_way_fee + one_way_slip)
                pnl_pct = round(raw_trade_ret * 100.0, 3)
                closed_trades += 1
                if raw_trade_ret > 0:
                    win_trades += 1
                    gross_profit += raw_trade_ret
                else:
                    gross_loss += abs(raw_trade_ret)
                entry_price = None
            trades.append(
                {
                    "t": times[i],
                    "action": action,
                    "price": closes[i],
                    "cost_bps": round((fee_c + slip_c) * 10000.0, 2),
                    "trade_net_pnl_pct": pnl_pct,
                }
            )

        bar_ret = (closes[i + 1] / closes[i] - 1.0) if closes[i] > 0 else 0.0
        g_ret = target * bar_ret
        n_ret = g_ret - (fee_c + slip_c)
        gross_rets.append(g_ret)
        net_rets.append(n_ret)
        gross_eq.append(max(1e-6, gross_eq[-1] * (1.0 + g_ret)))
        net_eq.append(max(1e-6, net_eq[-1] * (1.0 + n_ret)))
        hodl_eq.append(max(1e-6, hodl_eq[-1] * (1.0 + bar_ret)))
        prev_pos = target

    periods_per_year = HOURS_PER_YEAR if timeframe == "hour" else (365.0 if timeframe == "day" else HOURS_PER_YEAR * 4.0)
    sharpe_net, sortino_net = _sharpe_and_sortino(net_rets, periods_per_year)
    sharpe_gross, _ = _sharpe_and_sortino(gross_rets, periods_per_year)
    mdd_net = _max_drawdown(net_eq)
    mdd_hodl = _max_drawdown(hodl_eq)

    return {
        "strategy": strategy,
        "pool": pool,
        "cost_model": cost_model,
        "warnings": survivorship_warnings(pool, candles),
        "metrics": {
            "candles": n,
            "gross_return_pct": round((gross_eq[-1] - 1.0) * 100.0, 2),
            "net_return_pct": round((net_eq[-1] - 1.0) * 100.0, 2),
            "hodl_return_pct": round((hodl_eq[-1] - 1.0) * 100.0, 2),
            "fee_drag_pct": round(total_fee_drag * 100.0, 2),
            "slippage_drag_pct": round(total_slip_drag * 100.0, 2),
            "sharpe_gross": round(sharpe_gross, 2),
            "sharpe_net": round(sharpe_net, 2),
            "sortino_net": round(sortino_net, 2),
            "max_drawdown_pct": round(mdd_net * 100.0, 2),
            "hodl_max_drawdown_pct": round(mdd_hodl * 100.0, 2),
            "trade_count": len(trades),
            "win_rate_pct": round((win_trades / closed_trades) * 100.0, 1) if closed_trades > 0 else None,
            "profit_factor": round(gross_profit / gross_loss, 2) if gross_loss > 1e-9 else None,
            "time_in_market_pct": round((sum(pos[:-1]) / max(1, n - 1)) * 100.0, 1),
        },
        "equity_curve": [
            {
                "t": times[i],
                "price": closes[i],
                "gross": round(gross_eq[i], 5),
                "net": round(net_eq[i], 5),
                "hodl": round(hodl_eq[i], 5),
            }
            for i in range(n)
        ],
        "trades": trades[-40:],
    }


def concentrated_il_ratio(price_ratio: float, range_lower_ratio: float, range_upper_ratio: float) -> float:
    """
    Exact Uniswap v3 / Orca Whirlpool / Raydium CLMM Impermanent Loss vs 50/50 HODL.
    Returns IL <= 0 (e.g. -0.057 means -5.7% vs HODL).
    """
    r = max(price_ratio, 1e-9)
    pa = max(range_lower_ratio, 1e-9)
    pb = max(range_upper_ratio, pa + 1e-6)

    # Full-range limit (Uniswap v2): IL = 2*sqrt(r)/(1+r) - 1
    if pa <= 1e-4 and pb >= 1e4:
        return (2.0 * math.sqrt(r)) / (1.0 + r) - 1.0

    sa = math.sqrt(pa)
    sb = math.sqrt(pb)
    # Initial value at r=1 with unit liquidity L=1: x0 = 1/1 - 1/sb, y0 = 1 - sa
    x0 = max(0.0, 1.0 - 1.0 / sb)
    y0 = max(0.0, 1.0 - sa)
    v0 = x0 * 1.0 + y0
    if v0 <= 1e-12:
        return 0.0

    # Value of holding the same initial assets (x0, y0) at price r
    v_hodl = x0 * r + y0

    # Value of concentrated LP at price r
    sr = math.sqrt(r)
    if r <= pa:
        x_lp = 1.0 / sa - 1.0 / sb
        y_lp = 0.0
    elif r >= pb:
        x_lp = 0.0
        y_lp = sb - sa
    else:
        x_lp = 1.0 / sr - 1.0 / sb
        y_lp = sr - sa
    v_lp = x_lp * r + y_lp
    return (v_lp / v_hodl) - 1.0


def analyze_lp_position(
    pool: dict[str, Any],
    candles: list[dict[str, Any]],
    deposit_usd: float = 10000.0,
    range_pct: float = 20.0,
    fee_bps: float | None = None,
) -> dict[str, Any]:
    """
    Simulate concentrated or full-range LP position over real CoinGecko pool OHLCV history.
    range_pct == 0 means full-range (Uniswap v2 / Raydium AMM).
    """
    if len(candles) < 5:
        raise ValueError("Need at least 5 candles for LP simulation.")

    closes = [float(c["c"]) for c in candles]
    times = [int(c["t"]) for c in candles]
    p0 = closes[0]
    tvl = max(float(pool.get("reserve_usd") or 0.0), 1.0)
    vol24 = float(pool.get("volume_24h_usd") or 0.0)
    used_fee_bps = float(pool.get("fee_bps", 25.0)) if fee_bps is None else float(fee_bps)
    fee_rate = used_fee_bps / 10000.0

    if range_pct <= 0:
        pa_ratio, pb_ratio = 1e-6, 1e6
        cap_eff = 1.0
    else:
        frac = min(0.95, range_pct / 100.0)
        pa_ratio = max(0.05, 1.0 - frac)
        pb_ratio = 1.0 + frac
        cap_eff = min(12.0, 1.0 / max(1e-4, 1.0 - math.sqrt(pa_ratio)))

    # Hourly base fee yield from live 24h volume / TVL
    base_daily_fee_yield = (vol24 / tvl) * fee_rate
    hourly_fee_yield = (base_daily_fee_yield / 24.0) * cap_eff

    in_range_bars = 0
    cum_fees_usd = 0.0
    curve: list[dict[str, Any]] = []
    worst_il_pct = 0.0

    for i, p in enumerate(closes):
        ratio = p / p0 if p0 > 0 else 1.0
        in_range = pa_ratio <= ratio <= pb_ratio
        if in_range:
            in_range_bars += 1
            if i > 0:
                cum_fees_usd += deposit_usd * hourly_fee_yield
        il = concentrated_il_ratio(ratio, pa_ratio, pb_ratio)
        il_pct = il * 100.0
        if il_pct < worst_il_pct:
            worst_il_pct = il_pct
        hodl_val = deposit_usd * (0.5 * ratio + 0.5)
        lp_no_fee = hodl_val * (1.0 + il)
        lp_with_fee = lp_no_fee + cum_fees_usd
        curve.append(
            {
                "t": times[i],
                "price": p,
                "hodl_usd": round(hodl_val, 2),
                "lp_net_usd": round(lp_with_fee, 2),
                "il_pct": round(il_pct, 3),
                "fees_usd": round(cum_fees_usd, 2),
                "in_range": in_range,
            }
        )

    time_in_range_pct = (in_range_bars / len(closes)) * 100.0
    final = curve[-1]
    net_vs_hodl_usd = final["lp_net_usd"] - final["hodl_usd"]
    net_vs_hodl_pct = (net_vs_hodl_usd / max(final["hodl_usd"], 1e-6)) * 100.0
    window_days = max((times[-1] - times[0]) / 86400.0, 1.0 / 24.0)
    est_fee_apr_pct = (cum_fees_usd / deposit_usd) * (365.0 / window_days) * 100.0
    realized_il_usd = final["hodl_usd"] * (final["il_pct"] / 100.0)
    breakeven_days = (
        abs(realized_il_usd) / max(deposit_usd * base_daily_fee_yield * cap_eff * (time_in_range_pct / 100.0), 1e-9)
        if realized_il_usd < 0 and base_daily_fee_yield > 0
        else 0.0
    )

    return {
        "pool": pool,
        "params": {
            "deposit_usd": deposit_usd,
            "range_pct": range_pct,
            "range_lower_price": round(p0 * pa_ratio, 6) if range_pct > 0 else 0.0,
            "range_upper_price": round(p0 * pb_ratio, 6) if range_pct > 0 else None,
            "fee_bps": used_fee_bps,
            "capital_efficiency_x": round(cap_eff, 2),
        },
        "summary": {
            "window_days": round(window_days, 2),
            "time_in_range_pct": round(time_in_range_pct, 1),
            "est_fee_apr_pct": round(est_fee_apr_pct, 1),
            "fees_earned_usd": round(cum_fees_usd, 2),
            "final_il_pct": round(final["il_pct"], 2),
            "worst_il_pct": round(worst_il_pct, 2),
            "hodl_final_usd": final["hodl_usd"],
            "lp_final_usd": final["lp_net_usd"],
            "net_vs_hodl_usd": round(net_vs_hodl_usd, 2),
            "net_vs_hodl_pct": round(net_vs_hodl_pct, 2),
            "breakeven_days": round(min(breakeven_days, 9999.0), 1),
        },
        "curve": curve,
    }


def compare_pools_for_lp(pools: list[dict[str, Any]], deposit_usd: float = 10000.0) -> list[dict[str, Any]]:
    """Rank multiple Solana pools (Raydium vs Orca vs Meteora) by fee yield, depth, and IL resilience."""
    ranked = []
    for p in pools:
        tvl = float(p.get("reserve_usd") or 0.0)
        vol24 = float(p.get("volume_24h_usd") or 0.0)
        fee_bps = float(p.get("fee_bps") or 25.0)
        vol_tvl = vol24 / tvl if tvl > 0 else 0.0
        est_apr = vol_tvl * (fee_bps / 10000.0) * 365.0 * 100.0
        # 5k swap impact as depth quality metric
        impact_5k_bps = (5000.0 / (0.5 * max(tvl, 1.0) + 5000.0)) * 10000.0
        ranked.append(
            {
                "address": p["address"],
                "name": p["name"],
                "dex": p["dex"],
                "fee_bps": fee_bps,
                "reserve_usd": round(tvl, 2),
                "volume_24h_usd": round(vol24, 2),
                "vol_to_tvl": round(vol_tvl, 3),
                "est_full_range_apr_pct": round(est_apr, 1),
                "est_daily_fee_usd": round(deposit_usd * vol_tvl * (fee_bps / 10000.0), 2),
                "impact_5k_bps": round(impact_5k_bps, 2),
            }
        )
    ranked.sort(key=lambda x: (x["reserve_usd"] >= 25_000, x["est_full_range_apr_pct"]), reverse=True)
    return ranked


def audit_pool_execution(pool: dict[str, Any], trades: list[dict[str, Any]]) -> dict[str, Any]:
    """Compare live pool trade fill prices against rolling median price to estimate hidden slippage."""
    valid = [t for t in trades if t.get("price_usd", 0) > 0 and t.get("volume_usd", 0) > 0]
    if not valid:
        return {
            "pool": pool,
            "trade_count": 0,
            "median_price_usd": pool.get("base_price_usd", 0.0),
            "avg_abs_slippage_bps": 0.0,
            "est_hidden_slippage_usd": 0.0,
            "buy_volume_usd": 0.0,
            "sell_volume_usd": 0.0,
            "samples": [],
        }

    prices = sorted(t["price_usd"] for t in valid)
    mid = prices[len(prices) // 2]
    buy_vol = 0.0
    sell_vol = 0.0
    total_abs_bps = 0.0
    hidden_usd = 0.0
    samples = []

    for t in valid:
        vol = t["volume_usd"]
        if t.get("kind") == "buy":
            buy_vol += vol
            slip_bps = ((t["price_usd"] - mid) / mid) * 10000.0
        else:
            sell_vol += vol
            slip_bps = ((mid - t["price_usd"]) / mid) * 10000.0
        abs_bps = abs(slip_bps)
        total_abs_bps += abs_bps
        if slip_bps > 0:
            hidden_usd += vol * (slip_bps / 10000.0)
        samples.append(
            {
                "timestamp": t.get("timestamp"),
                "kind": t.get("kind"),
                "volume_usd": round(vol, 2),
                "price_usd": t["price_usd"],
                "slippage_bps": round(slip_bps, 2),
                "tx_hash": t.get("tx_hash"),
            }
        )

    return {
        "pool": pool,
        "trade_count": len(valid),
        "median_price_usd": mid,
        "avg_abs_slippage_bps": round(total_abs_bps / len(valid), 2),
        "est_hidden_slippage_usd": round(hidden_usd, 2),
        "buy_volume_usd": round(buy_vol, 2),
        "sell_volume_usd": round(sell_vol, 2),
        "samples": samples[:30],
    }
