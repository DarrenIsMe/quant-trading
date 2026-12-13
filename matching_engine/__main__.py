"""Open the simulated exchange or print its deterministic demo."""

import argparse

from market_data.models import normalize_symbol

from matching_engine.demo import print_demo


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--symbol", default="BTC-USD", type=normalize_symbol)
    parser.add_argument("--demo", action="store_true", help="Print the simulated scenario without a window")
    args = parser.parse_args(argv)
    if args.demo:
        print_demo(args.symbol)
    else:
        from matching_engine.dashboard import show_simulator

        show_simulator(args.symbol)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
