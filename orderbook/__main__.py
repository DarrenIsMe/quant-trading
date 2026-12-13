"""Launch the Coinbase Exchange order book visualiser or a headless smoke test."""

import argparse
import asyncio
import sys
from contextlib import suppress
from threading import Event, Thread

from market_data.models import normalize_symbol
from orderbook.feed import DisplaySnapshot, LatestSnapshot, run_feed


def _positive_int(value):
    count = int(value)
    if count < 1:
        raise argparse.ArgumentTypeError("Expected a positive integer")
    return count


def _arguments(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--symbol", default="BTC-USD", type=normalize_symbol)
    parser.add_argument("--levels", type=_positive_int, default=12, help="Displayed levels per side")
    parser.add_argument("--imbalance-levels", type=_positive_int, default=10, help="Levels per side for imbalance")
    parser.add_argument("--refresh-ms", type=_positive_int, default=250, help="Display refresh interval in milliseconds")
    parser.add_argument("--connect-timeout", type=_positive_int, default=10, help="WebSocket opening timeout in seconds")
    parser.add_argument("--smoke-test", type=_positive_int, metavar="SECONDS",
                        help="Wait for live data and report without opening the dashboard")
    return parser.parse_args(argv)


async def _stop_feed(task):
    task.cancel()
    with suppress(asyncio.CancelledError):
        await task


async def _smoke_test(mailbox, options, seconds):
    task = asyncio.create_task(run_feed(mailbox, **options))
    try:
        async with asyncio.timeout(seconds):
            while True:
                view = mailbox.read()
                if view.status == "Live" and view.updates and view.heartbeats:
                    print(
                        f"{view.symbol} live: subscription and snapshot confirmed, "
                        f"{view.updates} update messages and {view.heartbeats} heartbeats received"
                    )
                    print(f"Best bid {view.metrics.best_bid} | Best ask {view.metrics.best_ask}")
                    return 0
                if task.done():
                    await task
                    break
                await asyncio.sleep(0.05)
    except TimeoutError:
        pass
    finally:
        view = mailbox.read()
        await _stop_feed(task)

    print(f"Smoke test failed: {view.status}. {view.detail}", file=sys.stderr)
    return 1


async def _feed_until_end(mailbox, options, stop):
    task = asyncio.create_task(run_feed(mailbox, **options))
    try:
        while not stop.is_set() and not task.done():
            await asyncio.sleep(0.05)
    finally:
        await _stop_feed(task)


def _feed_worker(mailbox, options, stop):
    try:
        asyncio.run(_feed_until_end(mailbox, options, stop))
    except Exception as error:
        mailbox.publish(DisplaySnapshot(
            mailbox.read().symbol, "Unavailable", f"Feed stopped: {error}", mailbox.read().last_update
        ))
        raise


def main(argv=None):
    args = _arguments(argv)
    mailbox = LatestSnapshot(args.symbol)
    options = {
        "levels": args.levels,
        "imbalance_levels": args.imbalance_levels,
        "refresh": args.refresh_ms / 1000,
        "connect_timeout": args.connect_timeout,
    }
    if args.smoke_test is not None:
        return asyncio.run(_smoke_test(mailbox, options, args.smoke_test))

    from orderbook.dashboard import show_dashboard

    stop = Event()
    worker = Thread(
        target=_feed_worker, args=(mailbox, options, stop), name="Coinbase feed", daemon=True
    )
    worker.start()
    try:
        show_dashboard(mailbox, args.levels, args.imbalance_levels, args.refresh_ms)
    except KeyboardInterrupt:
        pass
    except ImportError as error:
        print(f"Unable to open Matplotlib TkAgg dashboard: {error}", file=sys.stderr)
        return 1
    finally:
        stop.set()
        worker.join(timeout=4)
        if worker.is_alive():
            print("Feed shutdown is taking longer than expected", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
