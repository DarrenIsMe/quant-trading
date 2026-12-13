# Milestone 2 — Live Order Book Visualiser

The dashboard follows one product on Coinbase Exchange. It shows resting interest at each displayed price, the current bid and ask, and how much size sits near those prices. The examples below use small numbers for hand calculation.

## Orders, quotes, and trades

A **limit order** gives a maximum price for a buy or a minimum price for a sell. A non-marketable order can rest on the book. A **market order** seeks immediate execution against available resting orders. Its fills can occur at multiple prices. A crossing limit order can also take liquidity.

A **maker** has a resting order that gets matched. A **taker** sends the incoming order that matches it. For example, with one unit offered at 101 and four at 102, a 1.5-unit market buy can take one at 101 and half a unit at 102 if the book stays as shown. The volume-weighted average is `(101 × 1 + 102 × 0.5) / 1.5 ≈ 101.33`.

| Data | What it shows |
| --- | --- |
| L1 | The best bid and best ask, typically with their sizes |
| L2 | Total resting size at each price, across orders at that level |
| L3 | Individual visible orders and order-level events where the venue publishes them |
| Trades | Executions, with the actual price and amount matched |

Resting liquidity is an offer to trade that can change before execution. For example, if the ask at 101 goes from one unit to zero, L2 shows the disappearance. A fill, cancellation, or sequence of both can produce that same change. The L2 update alone cannot assign a cause, recover queue position, or measure traded volume.

## Read the ladder and depth chart

| Bid price | Bid size | Ask price | Ask size |
| ---: | ---: | ---: | ---: |
| 100 | 2 | 101 | 1 |
| 99 | 3 | 102 | 4 |

- The **best bid** is the highest resting buy price, 100. The **best ask** is the lowest resting sell price, 101.
- The **spread** is `101 − 100 = 1` in the quote currency. The **mid-price** is `(100 + 101) / 2 = 100.5`. The spread is about `(1 / 100.5) × 10,000 = 99.5025` basis points.
- **Cumulative depth** adds sizes from the best level outward. Bids have size 2 at 100 or better and size 5 at 99 or better. Asks have size 1 at 101 or better and size 5 at 102 or better. The ladder bars show each level's size on a scale shared across the displayed bids and asks. The depth chart uses cumulative size and covers the displayed levels.
- **Imbalance** at the top N levels is `(bid_size − ask_size) / (bid_size + ask_size)`. At N = 1 it is `(2 − 1) / 3 ≈ +33.3%`. At N = 2 it is `(5 − 5) / 10 = 0%`. An empty book has no imbalance. An available book with one side has an imbalance of +100% or −100%, but no spread or mid-price.

Imbalance depends on depth selection, the venue, and the instant sampled. Much of the displayed size can leave before anyone trades against it. News, trades on other venues, hidden liquidity, and cancellations can dominate the next move. A positive value describes the observed size distribution. It does not establish the direction of future prices.

## From a snapshot to a synchronised book

REST gives you a response to a request at a particular time. A WebSocket connection stays open and delivers messages as the exchange publishes them. This module subscribes to `level2_batch` and `heartbeat` on the public Coinbase Exchange WebSocket. The batch channel needs no credentials. Coinbase documents it as the Level 2 schema with batches every 50 ms and may acknowledge the subscription under its former name `level2_50`. [Coinbase WebSocket overview](https://docs.cdp.coinbase.com/exchange/websocket-feed/overview) · [Coinbase channel schemas](https://docs.cdp.coinbase.com/exchange/websocket-feed/channels)

A **snapshot** contains the starting bids and asks. The client validates both sides before replacing the book. An **incremental update** contains changed price levels. Each new quantity is the absolute total at its price. If a bid at 100 was size 2 and an update reports size 0.75, the result is 0.75. An update of zero removes the level.

```python
if quantity == 0:
    levels.pop(price, None)
else:
    levels[price] = quantity
```

All changes in a batch are validated before any are applied. Changes are then applied in receive order, including multiple changes at the same price. Exchange timestamps can tie and are never used to reorder frames. A recognised book message for another product is ignored. An unexpected update before the snapshot or a malformed frame for the active stream triggers resynchronisation.

Coinbase documents a delivery guarantee for Level 2 and gives the batch channel the same schema and benefits. The snapshot and `l2update` payloads do not supply consecutive Level 2 sequence numbers. Heartbeats normally arrive about once per second and include sequence and last trade IDs, but the sequence can advance between heartbeats for activity outside the subscribed stream. The client uses heartbeat arrival to detect silence. It cannot use heartbeat increments to prove every book change arrived, or use the numbers to recover a missing batch. [Channel schemas and delivery behaviour](https://docs.cdp.coinbase.com/exchange/websocket-feed/channels) · [Coinbase sequence guidance](https://docs.cdp.coinbase.com/exchange/websocket-feed/overview#sequence-numbers)

## Data flow and recovery

```mermaid
flowchart LR
    Feed[Coinbase Level 2 batch and heartbeat] --> Receiver[Async receive loop]
    Receiver --> Decoder[Decode and check the product]
    Decoder --> Book[Apply snapshot or update in receive order]
    Book --> Sample[Sort top levels and calculate metrics]
    Sample --> Slot[Latest immutable display snapshot]
    Slot --> Timer[Main-thread TkAgg timer]
    Timer --> GUI[Ladder and depth chart]
```

```mermaid
stateDiagram-v2
    [*] --> Connecting
    Connecting --> Synchronising: Socket opens
    Connecting --> Disconnected: Opening fails
    Synchronising --> Live: Confirmed subscription and fresh snapshot
    Synchronising --> Disconnected: Connection or initial snapshot timeout
    Synchronising --> Unavailable: Rejected first subscription
    Live --> Disconnected: Transport closes
    Live --> Stale: Heartbeat timeout or invalid update
    Stale --> Synchronising: Reconnect after backoff
    Disconnected --> Synchronising: Reconnect after backoff
    Live --> [*]: Close window
```

The opening handshake, snapshot/acknowledgement, and heartbeat each have a timeout. Recoverable failures retry after 1, 2, 4 seconds and so on, up to 30 seconds. A successful synchronisation resets the delay. An explicit subscription rejection ends retries and shows the reason. Losing synchronisation hides prices and retains the last local receipt time. Every new connection starts with an empty book. It needs its own acknowledgement and snapshot before prices reappear.

The connection uptime uses a monotonic clock and resets when the socket opens. The message rate is the average number of received WebSocket data messages per second for that connection, including heartbeats and subscription acknowledgements. Last update age measures time since local receipt of the latest book snapshot or update. Heartbeats leave it alone. The imbalance bar extends from neutral toward green for bid-heavy depth or red for ask-heavy depth.

The worker handles all updates serially and builds a display view at most once per configured refresh interval. It overwrites a single slot under a lock. A slow window may miss intermediate **views**, while the worker still applies every **market update** from the usable connection. TkAgg reads the slot on the main thread and updates existing artists. Closing the window stops its timer, cancels the feed task, and closes the socket. The transport also bounds its receive buffer. If processing cannot keep up, backpressure or a disconnect can occur.

## Read the code in this order

| File | Start with | Why |
| --- | --- | --- |
| [`orderbook/book.py`](../../orderbook/book.py) | `OrderBook.load_snapshot()`, `apply_changes()`, `metrics()` | The book, absolute-size updates, spread, depth, and imbalance |
| [`orderbook/coinbase.py`](../../orderbook/coinbase.py) | `CoinbaseSession.receive()` | Product checks, the subscription acknowledgement, and exchange-specific message shapes |
| [`orderbook/feed.py`](../../orderbook/feed.py) | `_consume()`, `run_feed()`, `LatestSnapshot` | Clock deadlines, reconnecting safely, and publishing the latest view |
| [`orderbook/dashboard.py`](../../orderbook/dashboard.py) | `OrderBookDashboard.refresh()`, `show_dashboard()` | Formatting, TkAgg timer, and graph artists |
| [`orderbook/__main__.py`](../../orderbook/__main__.py) | `main()` | CLI arguments, worker lifetime, and the headless smoke test |
| [Book tests](../../tests/test_orderbook.py) and [feed tests](../../tests/test_orderbook_feed.py) | Batch replacement and reconnect tests | Small fixtures with expected states you can verify by hand |

The core keeps one dictionary per side mapping `Decimal` prices to `Decimal` sizes. A snapshot with M levels takes O(M) expected time and space. A batch of K replacements and removals takes O(K) expected time and O(K) temporary space for validation. A display sample sorts bid and ask prices, using O(M log M) worst-case time and O(M) temporary space for sorting, then builds running depth up to the larger of the display and imbalance level counts. Sorting happens at display cadence. The lock protects a single reference to a view that contains only the displayed levels and summary values.

## Try it

1. Launch from PowerShell. Compare the best bid and ask with the spread, then watch how the first two depth steps change as the nearby price levels change.

   ```powershell
   .\.venv\Scripts\python.exe -m orderbook --symbol BTC-USD --levels 12 --imbalance-levels 10
   ```

2. Change `--imbalance-levels` to 1 while leaving the ladder depth at 12. Hand-calculate the value from the two best sizes and compare it with the dashboard. Repeat on a wider depth and observe how the choice changes what you see.
3. Temporarily disconnect the machine from the network. Observe the heartbeat timeout or disconnect, the hidden prices, and the return to Live after the fresh snapshot. The automated reconnect tests demonstrate the same transition with controlled inputs.
4. Use a slower `--refresh-ms 1000` and observe how the display changes. The book still incorporates every received update. Use the [README smoke-test command](../../README.md#launch-the-live-order-book) to check connectivity separately.

## Current limits

The dashboard shows a single venue and product, and its plots show the chosen top N levels. The book stores all received levels in memory with no recording or replay. The last update time is a local UTC receipt time, which includes batching and client processing delays. Python scheduling, batch delivery, full price sorting, and periodic rendering make this an educational market view. Never interpret the screen refresh rate as exchange latency or the displayed size as a guaranteed fill.
