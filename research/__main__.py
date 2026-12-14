"""Inspect public market data and run reproducible quantitative research."""

import argparse
import json
from pathlib import Path
import sys

from market_data.coinbase import ExchangeError, fetch_candles
from market_data.models import INTERVAL_SECONDS, parse_utc
from market_data.storage import write_candles
from research.data import load_dataset
from research.workflow import ResearchConfig, run_research


def arguments(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="command", required=True)
    inspect = modes.add_parser("inspect", help="Validate a data source and show counts and provenance")
    inspect.add_argument("dataset")
    inspect.add_argument("--kind", choices=("candles", "trades", "recording"))
    inspect.add_argument("--product")
    download = modes.add_parser("fetch-candles", help="Fetch closed public Coinbase candles through Milestone 1")
    download.add_argument("--product", default="BTC-USD")
    download.add_argument("--interval", choices=INTERVAL_SECONDS, default="1d")
    download.add_argument("--start", required=True)
    download.add_argument("--end", required=True)
    download.add_argument("--output", required=True)
    run = modes.add_parser("run", argument_default=argparse.SUPPRESS, help="Build research features and reports")
    run.add_argument("--config", help="JSON object with ResearchConfig fields and optional output")
    run.add_argument("--dataset")
    run.add_argument("--kind", choices=("candles", "trades", "recording"))
    run.add_argument("--product")
    run.add_argument("--start")
    run.add_argument("--end")
    run.add_argument("--output")
    for name in ("sampling-seconds", "window", "lag", "flow-seconds", "seed", "bootstrap", "block", "minimum", "walk-folds"):
        run.add_argument(f"--{name}", type=int)
    for name in ("tolerance-seconds", "train-fraction", "validation-fraction"):
        run.add_argument(f"--{name}", type=float)
    for name in ("horizons", "depths"):
        run.add_argument(f"--{name}", type=int, nargs="+")
    run.add_argument("--experiments", choices=tuple("ABCDE"), nargs="+")
    return parser.parse_args(argv)


def main(argv=None):
    args = arguments(argv)
    try:
        if args.command == "fetch-candles":
            path = Path(args.output)
            if path.exists():
                raise FileExistsError(path)
            candles = fetch_candles(args.product, args.interval, start=parse_utc(args.start), end=parse_utc(args.end))
            if not candles:
                raise ValueError("No closed candles in the requested range")
            write_candles(path, candles)
            print(f"Saved {len(candles)} candles to {path}")
        elif args.command == "inspect":
            data = load_dataset(args.dataset, kind=args.kind, product=args.product)
            print(json.dumps({**data.metadata, "rows": {"candles": len(data.candles), "trades": len(data.trades),
                              "books": len(data.books), "coverage_events": len(data.events)},
                              "warnings": data.warnings}, indent=2, default=str))
        else:
            options = vars(args).copy()
            options.pop("command")
            config_path = options.pop("config", None)
            inputs = json.loads(Path(config_path).read_text(encoding="utf-8-sig")) if config_path else {}
            if not isinstance(inputs, dict):
                raise ValueError("Research configuration must be a JSON object")
            inputs.update(options)
            destination = inputs.pop("output", "data/research/report")
            report = run_research(ResearchConfig(**inputs), destination)
            print(f"{report['dataset']['symbol']} · {report['rows']} observations · {destination}")
            for name, split in report["splits"].items():
                print(f"{name}: {split['n']}")
    except (ExchangeError, OSError, TypeError, ValueError, KeyError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
