"""CoinGecko Onchain + CoinGecko Spot + Solana Mainnet RPC client with TTL caching."""

from __future__ import annotations

import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

USER_AGENT = "SolanaPoolLab/1.0 (+https://github.com/NOyu015/solana-pool-lab)"
SOLANA_RPC_URL = os.environ.get("SOLANA_RPC_URL", "https://api.mainnet-beta.solana.com")

# Well-known Solana token mints for instant preset lookup and pair comparison
KNOWN_TOKENS: dict[str, dict[str, str]] = {
    "SOL": {"mint": "So11111111111111111111111111111111111111112", "cg_id": "solana", "name": "Solana"},
    "USDC": {"mint": "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v", "cg_id": "usd-coin", "name": "USD Coin"},
    "JITOSOL": {"mint": "J1toso1uCk3RLmjorhTtrVwY9HJ7X8V9yYac6Y7kGCPn", "cg_id": "jito-staked-sol", "name": "Jito Staked SOL"},
    "JUP": {"mint": "JUPyiwrYJFskUPiHa7hkeR8VUtAeFoSYbKedZNsDvCN", "cg_id": "jupiter-exchange-solana", "name": "Jupiter"},
    "RAY": {"mint": "4k3Dyjzvzp8eMZWUXbBCjEvwSkkk59S5iCNLY3QrkX6R", "cg_id": "raydium", "name": "Raydium"},
    "BONK": {"mint": "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263", "cg_id": "bonk", "name": "Bonk"},
    "WIF": {"mint": "EKpQGSJtjMFqKZ9KQanSqYXRcF8fBopzLHYxdM65zcjm", "cg_id": "dogwifcoin", "name": "dogwifhat"},
    "POPCAT": {"mint": "7GCihgDB8fe6KNjn2MYtkzZcRjQy3t9GHdC8uHYmW2hr", "cg_id": "popcat", "name": "Popcat"},
}

# Realistic default DEX swap fee tiers in basis points
DEX_DEFAULT_FEE_BPS: dict[str, float] = {
    "orca": 4.0,
    "orca-whirlpool": 4.0,
    "raydium-clmm": 5.0,
    "raydium": 25.0,
    "raydium-cpmm": 25.0,
    "meteora": 10.0,
    "meteora-dlmm": 10.0,
    "pumpswap": 25.0,
    "pump-fun": 100.0,
    "lifinity": 10.0,
    "phoenix": 2.0,
}


class TTLCache:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._store: dict[str, tuple[float, Any]] = {}

    def get(self, key: str) -> Any | None:
        now = time.monotonic()
        with self._lock:
            entry = self._store.get(key)
            if entry is None:
                return None
            exp, val = entry
            if now > exp:
                self._store.pop(key, None)
                return None
            return val

    def set(self, key: str, value: Any, ttl_sec: float = 90.0) -> None:
        with self._lock:
            self._store[key] = (time.monotonic() + ttl_sec, value)


_CACHE = TTLCache()
_RATE_LOCK = threading.Lock()
_LAST_REQ_AT = 0.0


def _cg_api_key() -> tuple[str | None, bool]:
    """Return (api_key, is_pro) from environment without ever logging or exposing it."""
    pro = os.environ.get("COINGECKO_PRO_API_KEY", "").strip()
    if pro:
        return pro, True
    demo = os.environ.get("COINGECKO_API_KEY", "").strip()
    if demo:
        return demo, False
    return None, False


def _onchain_base_url() -> tuple[str, dict[str, str]]:
    """Use CoinGecko Pro Onchain API when Pro key is set, else public CoinGecko/GeckoTerminal v2."""
    key, is_pro = _cg_api_key()
    headers = {"Accept": "application/json", "User-Agent": USER_AGENT}
    if key and is_pro:
        headers["x-cg-pro-api-key"] = key
        return "https://pro-api.coingecko.com/api/v3/onchain", headers
    return "https://api.geckoterminal.com/api/v2", headers


def _spot_base_url() -> tuple[str, dict[str, str]]:
    key, is_pro = _cg_api_key()
    headers = {"Accept": "application/json", "User-Agent": USER_AGENT}
    if key and is_pro:
        headers["x-cg-pro-api-key"] = key
        return "https://pro-api.coingecko.com/api/v3", headers
    if key:
        headers["x-cg-demo-api-key"] = key
    return "https://api.coingecko.com/api/v3", headers


def _http_json(
    url: str,
    headers: dict[str, str],
    body: bytes | None = None,
    timeout: float = 12.0,
    cache_ttl: float = 90.0,
    retries: int = 2,
) -> Any:
    cache_key = f"{url}::{body.decode('utf-8') if body else ''}"
    cached = _CACHE.get(cache_key)
    if cached is not None:
        return cached

    global _LAST_REQ_AT
    last_err: Exception | None = None
    for attempt in range(retries + 1):
        with _RATE_LOCK:
            wait = 0.35 - (time.monotonic() - _LAST_REQ_AT)
            if wait > 0:
                time.sleep(wait)
            _LAST_REQ_AT = time.monotonic()
        req = urllib.request.Request(url, data=body, headers=headers, method="POST" if body else "GET")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                _CACHE.set(cache_key, data, ttl_sec=cache_ttl)
                return data
        except urllib.error.HTTPError as exc:
            last_err = exc
            if exc.code == 429 and attempt < retries:
                time.sleep(1.2 * (attempt + 1))
                continue
            raise RuntimeError(f"Upstream HTTP {exc.code} for {url.split('?')[0]}") from exc
        except Exception as exc:
            last_err = exc
            if attempt < retries:
                time.sleep(0.6 * (attempt + 1))
                continue
            raise RuntimeError(f"Upstream request failed: {exc}") from exc
    raise RuntimeError(f"Upstream request failed: {last_err}")


def infer_fee_bps(dex_id: str, pool_name: str = "") -> float:
    """Infer realistic swap fee in bps from DEX identifier and pool name (e.g. '0.05%')."""
    lower = (dex_id or "").lower()
    if "%" in pool_name:
        for tok in pool_name.replace("(", " ").replace(")", " ").split():
            if tok.endswith("%"):
                try:
                    pct = float(tok[:-1])
                    if 0.001 <= pct <= 5.0:
                        return round(pct * 100.0, 2)
                except ValueError:
                    pass
    for k, v in DEX_DEFAULT_FEE_BPS.items():
        if k in lower:
            return v
    return 25.0


def _normalise_pool(item: dict[str, Any]) -> dict[str, Any]:
    attr = item.get("attributes") or {}
    rel = item.get("relationships") or {}
    dex_id = ((rel.get("dex") or {}).get("data") or {}).get("id") or "solana-dex"
    base_id = (((rel.get("base_token") or {}).get("data") or {}).get("id") or "").replace("solana_", "")
    quote_id = (((rel.get("quote_token") or {}).get("data") or {}).get("id") or "").replace("solana_", "")
    vol = attr.get("volume_usd") or {}
    chg = attr.get("price_change_percentage") or {}
    name = attr.get("name") or "Unknown Pool"
    return {
        "address": attr.get("address") or (item.get("id") or "").replace("solana_", ""),
        "name": name,
        "dex": dex_id,
        "fee_bps": infer_fee_bps(dex_id, name),
        "base_token": base_id,
        "quote_token": quote_id,
        "base_price_usd": _to_float(attr.get("base_token_price_usd")),
        "quote_price_usd": _to_float(attr.get("quote_token_price_usd")),
        "reserve_usd": _to_float(attr.get("reserve_in_usd")),
        "fdv_usd": _to_float(attr.get("fdv_usd")),
        "volume_24h_usd": _to_float(vol.get("h24")),
        "volume_1h_usd": _to_float(vol.get("h1")),
        "price_change_24h_pct": _to_float(chg.get("h24")),
        "pool_created_at": attr.get("pool_created_at"),
    }


def _to_float(val: Any, default: float = 0.0) -> float:
    try:
        if val is None or val == "":
            return default
        f = float(val)
        return f if f == f else default
    except (TypeError, ValueError):
        return default


def get_trending_solana_pools(limit: int = 12) -> dict[str, Any]:
    base, headers = _onchain_base_url()
    url = f"{base}/networks/solana/trending_pools?page=1"
    raw = _http_json(url, headers, cache_ttl=120.0)
    pools = [_normalise_pool(p) for p in (raw.get("data") or [])[:limit]]
    return {"source": url, "pools": pools}


def search_solana_pools(query: str, limit: int = 12) -> dict[str, Any]:
    q = (query or "").strip()
    base, headers = _onchain_base_url()
    upper = q.upper()
    if upper in KNOWN_TOKENS:
        mint = KNOWN_TOKENS[upper]["mint"]
        url = f"{base}/networks/solana/tokens/{mint}/pools?page=1"
        raw = _http_json(url, headers, cache_ttl=90.0)
        pools = [_normalise_pool(p) for p in (raw.get("data") or [])]
        pools.sort(key=lambda p: p.get("volume_24h_usd", 0.0), reverse=True)
        return {"source": url, "query": q, "pools": pools[:limit]}
    # If looks like a Solana base58 address (32-44 chars), try direct pool then token pools
    if 32 <= len(q) <= 44 and q.isalnum():
        try:
            url = f"{base}/networks/solana/pools/{q}"
            raw = _http_json(url, headers, cache_ttl=90.0, retries=1)
            if raw.get("data"):
                return {"source": url, "query": q, "pools": [_normalise_pool(raw["data"])]}
        except Exception:
            pass
        url = f"{base}/networks/solana/tokens/{q}/pools?page=1"
        raw = _http_json(url, headers, cache_ttl=90.0)
        pools = [_normalise_pool(p) for p in (raw.get("data") or [])[:limit]]
        return {"source": url, "query": q, "pools": pools}

    url = f"{base}/search/pools?query={urllib.parse.quote(q)}&network=solana&page=1"
    raw = _http_json(url, headers, cache_ttl=90.0)
    pools = [_normalise_pool(p) for p in (raw.get("data") or [])[:limit]]
    return {"source": url, "query": q, "pools": pools}


def get_pool_details(pool_address: str) -> dict[str, Any]:
    base, headers = _onchain_base_url()
    url = f"{base}/networks/solana/pools/{urllib.parse.quote(pool_address)}"
    raw = _http_json(url, headers, cache_ttl=90.0)
    data = raw.get("data")
    if not data:
        raise RuntimeError(f"Pool not found: {pool_address}")
    return {"source": url, "pool": _normalise_pool(data)}


def get_pool_ohlcv(
    pool_address: str,
    timeframe: str = "hour",
    aggregate: int = 1,
    limit: int = 168,
) -> dict[str, Any]:
    if timeframe not in ("minute", "hour", "day"):
        timeframe = "hour"
    limit = max(24, min(int(limit), 500))
    base, headers = _onchain_base_url()
    url = (
        f"{base}/networks/solana/pools/{urllib.parse.quote(pool_address)}"
        f"/ohlcv/{timeframe}?aggregate={int(aggregate)}&limit={limit}"
    )
    raw = _http_json(url, headers, cache_ttl=120.0)
    rows = ((raw.get("data") or {}).get("attributes") or {}).get("ohlcv_list") or []
    # GeckoTerminal returns newest-first; sort ascending by timestamp
    candles = []
    for row in rows:
        if len(row) >= 6:
            candles.append(
                {
                    "t": int(row[0]),
                    "o": float(row[1]),
                    "h": float(row[2]),
                    "l": float(row[3]),
                    "c": float(row[4]),
                    "v": float(row[5]),
                }
            )
    candles.sort(key=lambda x: x["t"])
    return {"source": url, "timeframe": timeframe, "aggregate": aggregate, "candles": candles}


def get_pool_trades(pool_address: str, limit: int = 100) -> dict[str, Any]:
    base, headers = _onchain_base_url()
    url = f"{base}/networks/solana/pools/{urllib.parse.quote(pool_address)}/trades"
    raw = _http_json(url, headers, cache_ttl=60.0)
    trades = []
    for item in (raw.get("data") or [])[:limit]:
        a = item.get("attributes") or {}
        trades.append(
            {
                "tx_hash": a.get("tx_hash"),
                "timestamp": a.get("block_timestamp"),
                "kind": a.get("kind"),
                "volume_usd": _to_float(a.get("volume_in_usd")),
                "price_usd": _to_float(a.get("price_from_in_usd") if a.get("kind") == "sell" else a.get("price_to_in_usd")),
                "from_amount": _to_float(a.get("from_token_amount")),
                "to_amount": _to_float(a.get("to_token_amount")),
                "tx_from": a.get("tx_from_address"),
            }
        )
    return {"source": url, "trades": trades}


def get_spot_prices(cg_ids: list[str]) -> dict[str, Any]:
    base, headers = _spot_base_url()
    ids_csv = ",".join(sorted(set(cg_ids)))
    url = f"{base}/simple/price?ids={urllib.parse.quote(ids_csv)}&vs_currencies=usd&include_24hr_change=true&include_24hr_vol=true"
    raw = _http_json(url, headers, cache_ttl=90.0)
    return {"source": url, "prices": raw}


def solana_rpc(method: str, params: list[Any]) -> Any:
    headers = {"Content-Type": "application/json", "User-Agent": USER_AGENT}
    payload = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode("utf-8")
    raw = _http_json(SOLANA_RPC_URL, headers, body=payload, timeout=10.0, cache_ttl=45.0, retries=1)
    if "error" in raw:
        raise RuntimeError(f"Solana RPC error ({method}): {raw['error']}")
    return raw.get("result")


def fetch_solana_wallet_snapshot(wallet_address: str) -> dict[str, Any]:
    """Read live SOL balance + SPL token accounts from Solana Mainnet RPC and value with CoinGecko."""
    addr = (wallet_address or "").strip()
    if not (32 <= len(addr) <= 44 and addr.isalnum()):
        raise ValueError("Invalid Solana wallet address (expected base58 public key).")

    bal_res = solana_rpc("getBalance", [addr])
    sol_amount = float((bal_res or {}).get("value", 0)) / 1e9

    tok_res = solana_rpc(
        "getTokenAccountsByOwner",
        [
            addr,
            {"programId": "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"},
            {"encoding": "jsonParsed"},
        ],
    )
    mint_to_meta = {v["mint"]: {"symbol": k, **v} for k, v in KNOWN_TOKENS.items()}
    holdings: list[dict[str, Any]] = []
    cg_ids = ["solana"]
    for acc in (tok_res or {}).get("value") or []:
        info = (((acc.get("account") or {}).get("data") or {}).get("parsed") or {}).get("info") or {}
        amt_obj = info.get("tokenAmount") or {}
        ui_amt = _to_float(amt_obj.get("uiAmount"))
        if ui_amt <= 0:
            continue
        mint = info.get("mint") or ""
        meta = mint_to_meta.get(mint)
        if meta:
            cg_ids.append(meta["cg_id"])
        holdings.append(
            {
                "mint": mint,
                "symbol": meta["symbol"] if meta else f"{mint[:4]}..{mint[-4:]}",
                "name": meta["name"] if meta else "SPL Token",
                "amount": ui_amt,
                "cg_id": meta["cg_id"] if meta else None,
            }
        )

    spot = get_spot_prices(cg_ids)
    prices = spot["prices"]
    sol_price = _to_float((prices.get("solana") or {}).get("usd"))
    sol_usd = sol_amount * sol_price

    total_usd = sol_usd
    enriched: list[dict[str, Any]] = [
        {
            "mint": KNOWN_TOKENS["SOL"]["mint"],
            "symbol": "SOL",
            "name": "Solana",
            "amount": round(sol_amount, 6),
            "price_usd": sol_price,
            "value_usd": round(sol_usd, 2),
            "change_24h_pct": _to_float((prices.get("solana") or {}).get("usd_24h_change")),
        }
    ]
    for h in holdings:
        p = _to_float((prices.get(h["cg_id"]) or {}).get("usd")) if h["cg_id"] else 0.0
        val = h["amount"] * p
        total_usd += val
        enriched.append(
            {
                "mint": h["mint"],
                "symbol": h["symbol"],
                "name": h["name"],
                "amount": round(h["amount"], 6),
                "price_usd": p,
                "value_usd": round(val, 2),
                "change_24h_pct": _to_float((prices.get(h["cg_id"]) or {}).get("usd_24h_change")) if h["cg_id"] else 0.0,
            }
        )
    enriched.sort(key=lambda x: x["value_usd"], reverse=True)
    return {
        "wallet": addr,
        "rpc_source": SOLANA_RPC_URL,
        "price_source": spot["source"],
        "total_known_usd": round(total_usd, 2),
        "token_count": len(enriched),
        "holdings": enriched[:25],
    }
