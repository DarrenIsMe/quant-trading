"""Launch the order flow workstation or run a headless verification."""

import argparse
import asyncio
import sys
from math import isfinite
import platform

from market_data.models import INTERVAL_SECONDS, decimal_value
from orderflow.models import Settings
from orderflow.recording import MAX_RECORD_BYTES, read_manifest, recording_path, replay_all
from orderflow.runtime import Workstation


def arguments(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--symbol", default="BTC-USD")
    parser.add_argument("--interval", choices=INTERVAL_SECONDS, default="1m")
    parser.add_argument("--bucket", default="5", help="Price bucket width for footprint, profile and heatmap")
    parser.add_argument("--candles", type=int, default=60)
    parser.add_argument("--tape", type=int, default=300)
    parser.add_argument("--min-size", default="0", help="Presentation-only minimum tape quantity")
    parser.add_argument("--profile-seconds", type=int, default=900)
    parser.add_argument("--heat-seconds", type=int, default=1)
    parser.add_argument("--heat-samples", type=int, default=180)
    parser.add_argument("--heat-depth", type=int, default=100)
    parser.add_argument("--heat-range", type=int, default=100)
    parser.add_argument("--recovery-limit", type=int, default=5_000)
    parser.add_argument("--warmup", type=int, default=25, help="Closed exchange candles, set 0 to disable")
    parser.add_argument("--record", metavar="NAME", help="Record under data/orderflow/NAME (new folder)")
    parser.add_argument("--replay", metavar="DIRECTORY")
    parser.add_argument("--speed", type=float, default=1)
    headless = parser.add_mutually_exclusive_group()
    headless.add_argument("--smoke-test", type=float, metavar="SECONDS")
    headless.add_argument("--inspect-replay", action="store_true")
    headless.add_argument("--benchmark", action="store_true", help="Benchmark an offline --replay dataset")
    headless.add_argument("--live-benchmark", type=float, metavar="SECONDS")
    headless.add_argument("--collect", type=float, metavar="SECONDS", help="Record live data without a GUI")
    parser.add_argument("--record-max-mib", type=int, help="Collection size limit in MiB (default 100)")
    parser.add_argument("--renderer", choices=("none", "agg", "tk"), default="none",
                        help="Offline rendering backend, Tk is withdrawn")
    parser.add_argument("--passes", type=int, default=3, help="Offline passes over the same recording")
    parser.add_argument("--sample-stride", type=int, default=3, help="Render or publish every N recorded book events")
    args = parser.parse_args(argv)
    if args.replay and (args.record or any(value is not None for value in
                                          (args.smoke_test, args.live_benchmark, args.collect))):
        parser.error("Replay cannot also record or run a live command")
    if args.collect is not None and not args.record:
        parser.error("--collect requires a new --record name")
    if args.record_max_mib is not None and (args.collect is None or not 1 <= args.record_max_mib <= 4096):
        parser.error("--record-max-mib requires --collect and a size from 1 to 4096 MiB")
    if (args.inspect_replay or args.benchmark) and not args.replay:
        parser.error("--inspect-replay and --benchmark require --replay")
    if args.renderer != "none" and not args.benchmark:
        parser.error("--renderer is supported with --benchmark")
    if not isfinite(args.speed) or not .1 <= args.speed <= 100:
        parser.error("--speed must be between 0.1 and 100")
    for name, duration in (("--smoke-test", args.smoke_test), ("--live-benchmark", args.live_benchmark),
                           ("--collect", args.collect)):
        if duration is not None and (not isfinite(duration) or duration <= 0):
            parser.error(f"{name} requires a positive finite duration")
    return args


async def smoke(workstation, seconds):
    task = asyncio.create_task(workstation.run())
    try:
        async with asyncio.timeout(seconds):
            while True:
                if task.done():
                    task.result()
                    break
                view = workstation.read()
                if (
                    view.connection == "Live" and view.coverage == "verified" and view.trades_applied
                    and view.books and view.books[-1].status == "live"
                    and (not workstation.settings.warmup or workstation.feed._history is False)
                ):
                    sample = view.books[-1]
                    print(f"LIVE {view.settings.symbol} | trades {view.trades_applied} | {view.coverage_detail}")
                    print(f"L2 sampled bids {len(sample.bids)}, asks {len(sample.asks)} | gaps {view.gaps}")
                    print(f"Exchange candles {sum(row.volume is None for row in view.candles)} | "
                          f"local candles {sum(row.volume is not None for row in view.candles)}")
                    return 0
                await asyncio.sleep(.15)
    except TimeoutError:
        pass
    finally:
        workstation.stop.set()
        await task
    view = workstation.read()
    print(f"Live smoke incomplete: {view.connection}, {view.coverage_detail}, {view.trades_applied} trades",
          file=sys.stderr)
    return 1


async def benchmark_live(workstation, seconds):
    from orderflow.benchmark import format_report
    from orderflow.heatmap import heat_grid

    clock = asyncio.get_running_loop().time
    started = clock()
    task = asyncio.create_task(workstation.run())
    try:
        await asyncio.wait({task}, timeout=seconds)
    finally:
        workstation.stop.set()
        await task
    view = workstation.read()
    grid = heat_grid(view.books, view.settings)
    elapsed = clock() - started
    stats = workstation.perf.summary()
    print(format_report({
        "platform": platform.platform(), "python": platform.python_version(), "product": view.settings.symbol,
        "seconds": elapsed, "coverage": view.coverage, "gaps": view.gaps,
        "trades_applied": view.trades_applied,
        "sampled_books": len(view.books),
        "heatmap_columns": {state: sum(column.state == state for column in grid.columns)
                            for state in ("live", "stale", "missing")},
        "session_rates": {name: count / elapsed for name, count in stats["counts"].items()},
        **{name: value for name, value in stats.items() if name != "seconds"},
    }))
    return 0 if view.trades_applied and any(sample.status == "live" for sample in view.books) else 1


async def collect_live(workstation, seconds):
    """Wait until the duration, size limit, or a capture error closes the session."""
    clock = asyncio.get_running_loop().time
    deadline = clock() + seconds
    task = asyncio.create_task(workstation.run())
    try:
        while clock() < deadline and not task.done() and not workstation.recording.startswith("Recording stopped"):
            await asyncio.wait({task}, timeout=max(0., min(.2, deadline - clock())))
    finally:
        workstation.stop.set()
        await task
    path = recording_path(workstation.initial_record)
    _, manifest = read_manifest(path)
    counts = workstation.perf.summary()["counts"]
    print(f"{path} | {manifest['events']} recorded events | {manifest['bytes']} bytes | "
          f"gaps {manifest['gaps']} | {manifest['status']}")
    return 0 if counts.get("live book samples") and manifest["status"] in ("stopped", "size limit reached") else 1


def main(argv=None):
    args = arguments(argv)
    try:
        minimum = decimal_value(args.min_size)
        if not minimum.is_finite() or minimum < 0:
            raise ValueError("Minimum trade size must be finite and nonnegative")
        if args.benchmark:
            from orderflow.benchmark import format_report, replay_benchmark

            print(format_report(replay_benchmark(args.replay, passes=args.passes, renderer=args.renderer,
                                                 every=args.sample_stride)))
            return 0
        if args.inspect_replay:
            view = replay_all(args.replay)
            print(f"REPLAY {view.settings.symbol} | trades {view.trades_applied} | gaps {view.gaps} | "
                  f"CVD {view.cvd} | profile volume {view.profile.volume}")
            return 0
        settings = Settings(
            symbol=args.symbol, interval=args.interval, bucket=decimal_value(args.bucket),
            candles=args.candles, tape=args.tape, profile_seconds=args.profile_seconds,
            heat_seconds=args.heat_seconds, heat_samples=args.heat_samples, heat_depth=args.heat_depth,
            heat_range=args.heat_range, recovery_limit=args.recovery_limit, warmup=args.warmup,
        )
        limit = args.record_max_mib * 1024 ** 2 if args.record_max_mib is not None else MAX_RECORD_BYTES
        station = Workstation(settings, replay=args.replay, speed=args.speed, record=args.record,
                              record_max_bytes=limit)
        if args.collect is not None:
            return asyncio.run(collect_live(station, args.collect))
        if args.smoke_test is not None:
            return asyncio.run(smoke(station, args.smoke_test))
        if args.live_benchmark is not None:
            return asyncio.run(benchmark_live(station, args.live_benchmark))

        from orderflow.dashboard import show_dashboard

        show_dashboard(station, minimum)
        return 0
    except KeyboardInterrupt:
        return 130
    except (ValueError, OSError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
