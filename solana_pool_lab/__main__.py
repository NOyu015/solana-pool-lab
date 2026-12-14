"""CLI entrypoint: python3 -m solana_pool_lab [--host 0.0.0.0] [--port 8810]."""

import argparse
import os

from .server import run_server


def main() -> None:
    parser = argparse.ArgumentParser(description="Run SolanaPoolLab server")
    parser.add_argument("--host", default=os.environ.get("HOST", "0.0.0.0"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8810")))
    args = parser.parse_args()
    run_server(host=args.host, port=args.port)


if __name__ == "__main__":
    main()
