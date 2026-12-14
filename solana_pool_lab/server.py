"""HTTP API and Web UI server for SolanaPoolLab."""

from __future__ import annotations

import json
import os
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from . import __version__
from .coingecko import (
    KNOWN_TOKENS,
    fetch_solana_wallet_snapshot,
    get_pool_details,
    get_pool_ohlcv,
    get_pool_trades,
    get_trending_solana_pools,
    search_solana_pools,
)
from .quant import analyze_lp_position, audit_pool_execution, compare_pools_for_lp, run_backtest

WEB_DIR = Path(__file__).parent / "web"


class SolanaPoolLabHandler(BaseHTTPRequestHandler):
    server_version = f"SolanaPoolLab/{__version__}"

    def log_message(self, fmt: str, *args: Any) -> None:
        return

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def _send_file(self, path: Path, content_type: str) -> None:
        data = path.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(data)

    def _read_json_body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or "0")
        if length <= 0:
            return {}
        if length > 262_144:
            raise ValueError("Request body too large.")
        raw = self.rfile.read(length)
        return json.loads(raw.decode("utf-8"))

    def do_OPTIONS(self) -> None:
        self.send_response(HTTPStatus.NO_CONTENT)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        try:
            if path in ("/", "/index.html"):
                self._send_file(WEB_DIR / "index.html", "text/html; charset=utf-8")
                return

            if path == "/api/health":
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "app": "SolanaPoolLab",
                        "version": __version__,
                        "coingecko_key_mode": (
                            "pro"
                            if os.environ.get("COINGECKO_PRO_API_KEY")
                            else ("demo" if os.environ.get("COINGECKO_API_KEY") else "public_onchain")
                        ),
                        "known_tokens": list(KNOWN_TOKENS.keys()),
                    },
                )
                return

            if path == "/api/pools/trending":
                limit = int((qs.get("limit") or ["12"])[0])
                data = get_trending_solana_pools(limit=max(1, min(limit, 20)))
                self._send_json(200, {"ok": True, **data})
                return

            if path == "/api/pools/search":
                q = (qs.get("q") or ["SOL"])[0]
                limit = int((qs.get("limit") or ["12"])[0])
                data = search_solana_pools(q, limit=max(1, min(limit, 20)))
                self._send_json(200, {"ok": True, **data})
                return

            if path == "/api/lp-compare":
                q = (qs.get("q") or ["SOL"])[0]
                deposit = float((qs.get("deposit_usd") or ["10000"])[0])
                res = search_solana_pools(q, limit=12)
                ranked = compare_pools_for_lp(res["pools"], deposit_usd=deposit)
                self._send_json(200, {"ok": True, "query": q, "source": res["source"], "pools": ranked})
                return

            if path == "/api/execution-audit":
                pool_addr = (qs.get("pool") or [""])[0].strip()
                if not pool_addr:
                    self._send_json(400, {"ok": False, "error": "Missing ?pool=<solana_pool_address>"})
                    return
                p_res = get_pool_details(pool_addr)
                t_res = get_pool_trades(pool_addr, limit=100)
                audit = audit_pool_execution(p_res["pool"], t_res["trades"])
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "sources": [p_res["source"], t_res["source"]],
                        **audit,
                    },
                )
                return

            if path == "/api/wallet":
                addr = (qs.get("address") or [""])[0].strip()
                if not addr:
                    self._send_json(400, {"ok": False, "error": "Missing ?address=<solana_wallet>"})
                    return
                snap = fetch_solana_wallet_snapshot(addr)
                self._send_json(200, {"ok": True, **snap})
                return

            self._send_json(404, {"ok": False, "error": f"Not found: {path}"})
        except ValueError as exc:
            self._send_json(400, {"ok": False, "error": str(exc)})
        except Exception as exc:
            self._send_json(502, {"ok": False, "error": str(exc)})

    def do_POST(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        try:
            body = self._read_json_body()

            if path == "/api/backtest":
                pool_addr = str(body.get("pool_address") or "").strip()
                if not pool_addr:
                    raise ValueError("pool_address is required.")
                strategy = str(body.get("strategy") or "ema_cross")
                trade_size = max(10.0, float(body.get("trade_size_usd") or 5000.0))
                timeframe = str(body.get("timeframe") or "hour")
                limit = int(body.get("limit") or 168)
                fee_bps = None if body.get("fee_bps") in (None, "") else float(body["fee_bps"])
                extra_slip = float(body.get("extra_slippage_bps") or 5.0)

                p_res = get_pool_details(pool_addr)
                o_res = get_pool_ohlcv(pool_addr, timeframe=timeframe, aggregate=1, limit=limit)
                result = run_backtest(
                    pool=p_res["pool"],
                    candles=o_res["candles"],
                    strategy=strategy,
                    trade_size_usd=trade_size,
                    fee_bps=fee_bps,
                    extra_slippage_bps=extra_slip,
                    timeframe=timeframe,
                )
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "sources": [p_res["source"], o_res["source"]],
                        **result,
                    },
                )
                return

            if path == "/api/lp-plan":
                pool_addr = str(body.get("pool_address") or "").strip()
                if not pool_addr:
                    raise ValueError("pool_address is required.")
                deposit = max(10.0, float(body.get("deposit_usd") or 10000.0))
                range_pct = max(0.0, float(body.get("range_pct") if body.get("range_pct") is not None else 20.0))
                limit = int(body.get("limit") or 168)
                fee_bps = None if body.get("fee_bps") in (None, "") else float(body["fee_bps"])

                p_res = get_pool_details(pool_addr)
                o_res = get_pool_ohlcv(pool_addr, timeframe="hour", aggregate=1, limit=limit)
                result = analyze_lp_position(
                    pool=p_res["pool"],
                    candles=o_res["candles"],
                    deposit_usd=deposit,
                    range_pct=range_pct,
                    fee_bps=fee_bps,
                )
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "sources": [p_res["source"], o_res["source"]],
                        **result,
                    },
                )
                return

            self._send_json(404, {"ok": False, "error": f"Not found: {path}"})
        except ValueError as exc:
            self._send_json(400, {"ok": False, "error": str(exc)})
        except Exception as exc:
            self._send_json(502, {"ok": False, "error": str(exc)})


def run_server(host: str = "0.0.0.0", port: int = 8810) -> None:
    httpd = ThreadingHTTPServer((host, port), SolanaPoolLabHandler)
    print(f"SolanaPoolLab v{__version__} listening on http://{host}:{port}", flush=True)
    httpd.serve_forever()
