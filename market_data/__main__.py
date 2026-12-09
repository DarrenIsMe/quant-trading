"""Command-line entry point for the historical market data pipeline."""

import argparse
import sys

from market_data.aggregation import aggregate_trade_candles
from market_data.coinbase import ExchangeError, closed_candle_range, fetch_candles, fetch_trades
from market_data.models import INTERVAL_SECONDS, interval_delta, parse_utc
from market_data.storage import read_candles, read_trades, write_candles, write_trades
from market_data.validation import validate_candles, validate_trades


def _parser():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    trades = commands.add_parser("trades", help="Download recent Coinbase Exchange trades")
    trades.add_argument("--symbol", default="BTC-USD")
    trades.add_argument("--limit", type=int, default=1000, help="Maximum unique trades")
    trades.add_argument("--timeout", type=float, default=10, help="Request timeout in seconds")
    trades.add_argument("--output", default="data/trades.csv")

    candles = commands.add_parser("candles", help="Download historical Coinbase Exchange candles")
    candles.add_argument("--symbol", default="BTC-USD")
    candles.add_argument("--interval", choices=INTERVAL_SECONDS, default="1m")
    candles.add_argument("--limit", type=int, default=100, help="Number of candle windows to request")
    candles.add_argument("--end", help="Exclusive UTC cutoff, for example 2025-01-02T00:00:00Z")
    candles.add_argument("--timeout", type=float, default=10, help="Request timeout in seconds")
    candles.add_argument("--output", default="data/candles.csv")

    aggregate = commands.add_parser("aggregate", help="Build candles from a trade CSV")
    aggregate.add_argument("--input", default="data/trades.csv")
    aggregate.add_argument("--interval", choices=INTERVAL_SECONDS, default="1m")
    aggregate.add_argument("--output", default="data/trade_candles.csv")

    validate = commands.add_parser("validate", help="Check a saved CSV")
    validate.add_argument("kind", choices=("trades", "candles"))
    validate.add_argument("input")

    chart = commands.add_parser("chart", help="Draw candles and volume from CSV")
    chart.add_argument("--input", default="data/candles.csv")
    chart.add_argument("--output", default="data/candles.png")
    return parser


def _report_warnings(warnings):
    for warning in warnings:
        print(f"Warning: {warning}", file=sys.stderr)


def main(argv=None):
    args = _parser().parse_args(argv)
    try:
        if args.command == "trades":
            trades = fetch_trades(args.symbol, limit=args.limit, timeout=args.timeout)
            if len(trades) < args.limit:
                _report_warnings([f"Coinbase returned {len(trades)} of {args.limit} requested trades"])
            write_trades(args.output, trades)
            print(f"Wrote {len(trades)} trades to {args.output}")

        elif args.command == "candles":
            cutoff = parse_utc(args.end) if args.end else None
            start, end = closed_candle_range(args.interval, args.limit, cutoff)
            candles = fetch_candles(args.symbol, args.interval, start=start, end=end, timeout=args.timeout)
            _report_warnings(validate_candles(candles))
            expected = (end - start) // interval_delta(args.interval)
            if len(candles) < expected:
                _report_warnings([f"Coinbase returned {len(candles)} of {expected} requested windows"])
            write_candles(args.output, candles)
            print(f"Wrote {len(candles)} candles to {args.output}")

        elif args.command == "aggregate":
            candles = aggregate_trade_candles(read_trades(args.input), args.interval)
            _report_warnings(validate_candles(candles))
            write_candles(args.output, candles)
            print(f"Wrote {len(candles)} trade-derived candles to {args.output}")

        elif args.command == "validate":
            if args.kind == "trades":
                records = read_trades(args.input)
                validate_trades(records)
                if not records:
                    _report_warnings(["No trade rows found"])
            else:
                records = read_candles(args.input)
                _report_warnings(validate_candles(records))
            print(f"Validated {len(records)} {args.kind} in {args.input}")

        elif args.command == "chart":
            from market_data.chart import save_candlestick_chart

            candles = read_candles(args.input)
            _report_warnings(validate_candles(candles))
            save_candlestick_chart(candles, args.output)
            print(f"Wrote candlestick chart to {args.output}")
    except (ExchangeError, OSError, OverflowError, ValueError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
