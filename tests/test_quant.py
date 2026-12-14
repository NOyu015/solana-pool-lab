"""Deterministic unit tests for SolanaPoolLab quantitative finance engine."""

import math
import unittest

from solana_pool_lab.coingecko import infer_fee_bps
from solana_pool_lab.quant import (
    analyze_lp_position,
    audit_pool_execution,
    compare_pools_for_lp,
    concentrated_il_ratio,
    estimate_one_way_cost_rate,
    run_backtest,
    survivorship_warnings,
)


def _sample_pool(tvl: float = 1_000_000.0, vol24: float = 500_000.0, fee_bps: float = 25.0) -> dict:
    return {
        "address": "TestPool11111111111111111111111111111111111",
        "name": "SOL / USDC",
        "dex": "raydium",
        "fee_bps": fee_bps,
        "reserve_usd": tvl,
        "volume_24h_usd": vol24,
        "base_price_usd": 150.0,
    }


def _sample_candles(prices: list[float]) -> list[dict]:
    base_t = 1_700_000_000
    return [
        {"t": base_t + i * 3600, "o": p, "h": p * 1.01, "l": p * 0.99, "c": p, "v": 10000.0}
        for i, p in enumerate(prices)
    ]


def test_full_range_il_exact_v2_formula():
    # At 2x price move, Uniswap v2 IL = 2*sqrt(2)/3 - 1 ~= -5.719%
    il_2x = concentrated_il_ratio(2.0, 1e-6, 1e6)
    assert math.isclose(il_2x, (2.0 * math.sqrt(2.0)) / 3.0 - 1.0, rel_tol=1e-6)
    # At 0.5x price move, IL is identical (-5.719%)
    il_half = concentrated_il_ratio(0.5, 1e-6, 1e6)
    assert math.isclose(il_half, il_2x, rel_tol=1e-6)
    # At 1.0x (unchanged price), IL is exactly 0
    assert math.isclose(concentrated_il_ratio(1.0, 1e-6, 1e6), 0.0, abs_tol=1e-12)


def test_concentrated_il_worse_than_full_range():
    full = concentrated_il_ratio(1.4, 1e-6, 1e6)
    conc = concentrated_il_ratio(1.4, 0.8, 1.2)
    assert conc < full < 0.0


def test_cost_model_monotonic_in_size_and_inverse_in_tvl():
    small = estimate_one_way_cost_rate(1000.0, 1_000_000.0, 25.0)
    large = estimate_one_way_cost_rate(50_000.0, 1_000_000.0, 25.0)
    thin = estimate_one_way_cost_rate(1000.0, 20_000.0, 25.0)
    assert large["impact_bps"] > small["impact_bps"]
    assert thin["impact_bps"] > small["impact_bps"]


def test_backtest_net_never_exceeds_gross_and_costs_reduce_return():
    prices = [100 + 10 * math.sin(i / 4.0) + 0.3 * i for i in range(80)]
    pool = _sample_pool(tvl=200_000.0, fee_bps=25.0)
    candles = _sample_candles(prices)
    res_small = run_backtest(pool, candles, strategy="ema_cross", trade_size_usd=1000.0)
    res_large = run_backtest(pool, candles, strategy="ema_cross", trade_size_usd=40_000.0)
    assert res_small["metrics"]["net_return_pct"] <= res_small["metrics"]["gross_return_pct"]
    assert res_large["metrics"]["slippage_drag_pct"] > res_small["metrics"]["slippage_drag_pct"]
    assert res_large["metrics"]["net_return_pct"] < res_small["metrics"]["net_return_pct"]


def test_survivorship_warnings_flag_thin_and_rugged_pool():
    pool = _sample_pool(tvl=12_000.0, vol24=200.0)
    candles = _sample_candles([10.0, 8.0, 5.0, 3.0, 1.5, 1.0])
    codes = {w["code"] for w in survivorship_warnings(pool, candles)}
    assert "THIN_LIQUIDITY" in codes
    assert "STALE_POOL" in codes
    assert "SEVERE_DRAWDOWN_POOL" in codes


def test_lp_analysis_earns_fees_in_range_and_tracks_out_of_range():
    prices = [100.0] * 10 + [150.0] * 10
    res = analyze_lp_position(_sample_pool(tvl=500_000.0, vol24=500_000.0), _sample_candles(prices), deposit_usd=10_000.0, range_pct=20.0)
    assert math.isclose(res["summary"]["time_in_range_pct"], 50.0, abs_tol=0.5)
    assert res["summary"]["fees_earned_usd"] > 0.0
    assert res["summary"]["final_il_pct"] < 0.0


def test_compare_pools_ranks_higher_apr_liquid_pool_first():
    p1 = _sample_pool(tvl=1_000_000, vol24=2_000_000, fee_bps=25.0)
    p2 = {**_sample_pool(tvl=1_000_000, vol24=100_000, fee_bps=4.0), "address": "Pool2", "dex": "orca"}
    ranked = compare_pools_for_lp([p2, p1])
    assert ranked[0]["address"] == p1["address"]


def test_execution_audit_computes_hidden_slippage():
    trades = [
        {"kind": "buy", "price_usd": 100.0, "volume_usd": 1000.0},
        {"kind": "buy", "price_usd": 101.0, "volume_usd": 2000.0},
        {"kind": "sell", "price_usd": 99.0, "volume_usd": 1500.0},
    ]
    res = audit_pool_execution(_sample_pool(), trades)
    assert res["trade_count"] == 3
    assert res["median_price_usd"] == 100.0
    assert res["est_hidden_slippage_usd"] > 0.0


def test_infer_fee_bps_parses_pool_name_and_dex():
    assert infer_fee_bps("orca-whirlpool", "SOL / USDC 0.05%") == 5.0
    assert infer_fee_bps("raydium", "SOL / USDC") == 25.0
