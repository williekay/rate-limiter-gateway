"""CLI: serve the gateway, run the demo, or check a client in-process."""
from __future__ import annotations

import argparse
import json
import sys

from .config import Settings
from .demo import run_demo
from .errors import GatewayError
from .server import serve
from .service import GatewayService


def main(argv=None):
    parser = argparse.ArgumentParser(prog="rate-limiter-gateway")
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("serve", help="run the HTTP gateway (default)")
    sub.add_parser("demo", help="run the offline synthetic demo")
    check = sub.add_parser("check", help="one in-process check, JSON out")
    check.add_argument("client_id")
    check.add_argument("--cost", type=float, default=1)
    check.add_argument("--repeat", type=int, default=1)
    sub.add_parser("policies", help="print default limit and tiers as JSON")
    args = parser.parse_args(argv)
    try:
        if args.command == "demo":
            run_demo()
        elif args.command == "check":
            service = GatewayService(settings=Settings.from_env())
            decisions = [service.check(args.client_id, cost=args.cost).to_dict()
                         for _ in range(max(1, args.repeat))]
            print(json.dumps({"decisions": decisions,
                              "metrics": service.metrics()}, indent=2))
        elif args.command == "policies":
            service = GatewayService(settings=Settings.from_env())
            print(json.dumps(service.policies(), indent=2))
        else:
            serve()
    except GatewayError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
