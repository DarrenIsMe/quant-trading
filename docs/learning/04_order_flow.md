# Milestone 4 — Live Order Flow

The workstation studies Coinbase Exchange data from one product at a time. It displays live observations and offline replays. The separate matching engine continues to use simulated orders.

## A small hand calculation

Consider this teaching example. The displayed prices and quantities are chosen for arithmetic.

| Time UTC | Execution price | Quantity | Aggressor |
| --- | ---: | ---: | --- |
| 12:00:10 | 100 | 3 | Buy |
| 12:00:20 | 100 | 1 | Sell |
| 12:00:40 | 101 | 2 | Buy |
| 12:01:05 | 99 | 4 | Sell |
| 12:01:25 | 100 | 1 | Buy |

- **Resting liquidity versus executions.** A displayed ask of 8 at 100 is an offer waiting on the book. A 3-unit buy at 100 is an execution. The tape records those 3 units even if the level has already changed by the next displayed book sample.
- **Maker and taker.** In that 3-unit buy, the passive limit sell is the maker and the incoming buy is the taker. Coinbase's trade message calls the maker's side `sell`, which this workstation stores as aggressor `buy`. [Coinbase WebSocket channels](https://docs.cdp.coinbase.com/exchange/websocket-feed/channels)
- **Time and Sales.** Each row shows the execution time, price, base quantity, aggressor, and trade ID. Set the tape minimum to 2 and the size-1 rows disappear from the table. They still contribute to the candles, profiles, and all delta calculations.
- **UTC candles.** The first minute has `open=100, high=101, low=100, close=101, volume=6`. The window includes 12:00:00 and ends just before 12:01:00. Close follows exchange timestamp and trade ID, even when delivery order differs.
- **Delta and CVD.** The first minute has buy volume 5, sell volume 1, and delta `5 − 1 = +4`. The second has delta `1 − 4 = −3`. Session CVD goes from +4 to +1. Reset starts a new running sum with the next accepted executions and leaves the ordinary candle history visible.
- **Footprint.** With bucket width 1, the first candle at 100 reads `sell 1 | buy 3`. Total volume is 4 and delta is +2. At 101 the row reads `sell 0 | buy 2`. The price buckets sum to the candle's six executed units.
- **Footprint imbalance.** Each row uses `(buy − sell) / (buy + sell)` at the **same bucket**. At 100 it is +50%, and at 101 it is +100%. A missing row contributes no comparison. A bucket such as `[100, 101)` includes 100 but excludes 101. The charts colour cell intensity by volume and show signed imbalance.
- **Book imbalance.** A sampled top-N book with 4 bid units and 8 ask units has `(4 − 8) / (4 + 8) ≈ −33.3%`. It concerns displayed resting quantities. The executed footprint in the same interval can still be buy-heavy.
- **Volume profile and POC.** Across both minutes the executed totals are 4 at 99, 5 at 100, and 2 at 101. The Point of Control is 100 because its total is largest. If two buckets have equal maximum volume, the lower price wins. The lookback is configurable in seconds.
- **Liquidity heatmap.** Suppose three valid observations report 8, 5, and 0 resting units at 100. That creates three cells at the same price across time. Zero means the observed price range covered the bucket and contained no visible size. An unobserved range, missing sample, or stale feed gets a separate appearance.
- **Consumption and cancellation.** If the level drops from 8 to 5 and the tape reports a 3-unit buy, that trade establishes an execution. L2 changes can also contain cancellations and new orders; the two streams are independent, so the size change alone cannot assign a cause or match every queue event.
- **Absorption and divergence.** Repeated buyers can execute at 100 while new sell orders replenish 100. CVD rises as executions accumulate and price stays flat. That pattern can suggest absorption. Later cancellations, liquidity elsewhere, or other market activity can produce a similar picture. Positive CVD by itself does not predict price direction.

## Integrity and recovery

The public WebSocket subscribes to `matches`, `heartbeat`, and `level2_batch`. The first `last_match` seeds the trade-ID watermark and session boundary. A heartbeat provides a fallback baseline when required and is used to verify progress. During reconnect, these messages advance the target for reconciliation. A reconnect marker itself contributes no volume. The L2 book requires a new snapshot on each connection. [Coinbase channel behaviour](https://docs.cdp.coinbase.com/exchange/websocket-feed/channels)

The sequencer deduplicates by product and trade ID. It holds later trade IDs while a suspected hole is outstanding. Coinbase documents that matches may be dropped, recommends heartbeat last-trade IDs for detection, and offers a recent trades REST endpoint with cursor pagination. The workstation uses a numerical ID hole as a conservative trigger and requires a contiguous range before calling it reconciled. The exchange-wide message sequence does not count trades alone. If the provider ever skips trade IDs, the workstation can report a false gap rather than silently inventing coverage. [Coinbase matches](https://docs.cdp.coinbase.com/exchange/websocket-feed/channels#matches-channel) · [Trade history](https://docs.cdp.coinbase.com/api-reference/exchange-api/rest-api/products/get-product-trades) · [REST pagination](https://docs.cdp.coinbase.com/exchange/rest-api/pagination)

For example, if 40 is committed and 42 arrives, 42 waits. A REST response with 41 bridges the hole, then 41 and 42 each enter analytics once. Recovery tries a small recent lookback and then a larger bounded lookback. On a capacity breach or failed reconciliation, it logs the gap, retires the missing IDs explicitly, and keeps known buffered trades. Affected candle coverage becomes incomplete, and CVD is unavailable until a new session is started. The chart may still show observed partial quantity with its coverage marking. Entirely absent intervals stay gaps.

A healthy feed reports **verified through a heartbeat**, while an unfinished candle stays uncertain. The first partial window and windows intersecting a gap are incomplete. Multiple gaps conservatively mark the interval from the earliest affected start to the latest affected end. A disconnect leaves earlier confirmed windows intact and marks current coverage uncertain while the client resynchronises. No single quote and trade pair represents an atomic exchange snapshot.

Historical warm-up fetches exchange candles up to the open of the first live window. Red and green still indicate close versus open. A subtle blue background marks exchange provenance. They contribute price and exchange volume only. Local signed analytics use individual trade events. If a local window shares an opening time, the local view replaces the exchange row so volume is counted once.

## Architecture and data flow

```mermaid
flowchart LR
    WS[Coinbase matches heartbeat L2] --> Parser[Normalize trades and apply book events]
    REST[Coinbase recent trades] --> Gate[Trade IDs deduplicate and reconcile]
    Parser --> Gate
    Parser --> Sample[Sample resting levels]
    Gate --> Event[Normalized events with UTC times]
    Sample --> Event
    Event --> Recorder[Bounded JSONL recording]
    Recorder --> Replay[Offline paced replay]
    Event --> Analytics[Incremental bars delta and footprint]
    Replay --> Analytics
    Analytics --> View[Latest immutable display snapshot]
    View --> Tk[Tkinter tabs and Matplotlib]
```

The worker is the only writer of market state. It publishes roughly every 500 ms. Tk polls on a 700 ms timer and redraws only the active workspace. When snapshots arrive between UI polls, the latest one is sufficient for display. The receiver still processes every accepted market event and the recorder receives those events on the worker. The transport queue is bounded and applies backpressure. A disconnect invalidates the book until it receives a fresh snapshot.

Traded prices and quantities use `Decimal`. The WebSocket exchange time and local UTC receipt time are stored separately. Candles sort the first and last trade by the pair `(timestamp, trade_id)`, while the recovery path commits increasing product trade IDs. Trade event timestamps use Python datetime precision. Charts convert values to floats for rendering.

| State | Structure and cost |
| --- | --- |
| Trade identity | Contiguous cursor plus a bounded pending dictionary and recently accepted IDs. Ordinary insert and lookup are expected O(1). Abandoning a bounded buffer sorts it. |
| Candle and footprint | Dictionary of UTC windows and per-window price buckets. Accepted trades update OHLC, signed volume, and a bucket in expected O(1) time. Window pruning runs at boundaries. Up to 2,048 price buckets per candle are retained for footprint. If this cap is exhausted, candle volume and delta continue while that footprint is unavailable. |
| Tape and rolling profile | Deques bound display history and the profile's retained input. The profile scans up to 25,000 retained trades per snapshot and marks lookbacks affected by eviction. The plot displays up to 150 buckets, while POC and reconciliation use all retained eligible buckets. |
| L2 and heatmap | The book uses the Milestone 2 dictionaries and ordered snapshot calculation. The heatmap retains up to 600 configurable samples and renders a bounded price range. A price bucket extending outside sampled depth is unobserved. |
| CVD | Updates in constant time per accepted trade. Candle CVD uses chronological candle deltas and a carry from retired windows. Late arrivals can revise a retained candle. |

The replay benchmark found that figure drawing and repeated layout calculation dominated the measured workload. Reusing Overview and heatmap artists and assigning proportional plot margins once cut rendering time. The worker continues to use the existing Decimal calculations and bounded structures.

## Recording and replay

Recordings are written under `data/orderflow/<name>/`. Each directory contains an `events.jsonl` stream, ordered by integer `n`, and a `manifest.json` with schema version, venue, settings, coverage summary, gap count, and stop reason. Trade events carry product, ID, price, size, aggressor, exchange time, receipt time, and provenance. The stream also stores sampled L2 observations, connection changes, recovery and gap events, CVD resets, and exchange warm-up rows.

A dataset stops at its 100 MiB event limit. The prefix remains replayable and the manifest records the limit. Replay uses event order for determinism and recorded UTC times for pacing. Equal timestamps preserve file order. A midstream recording has its own initial coverage boundary and starts with the retained events in that file. Sampled L2 can recreate the observed heatmap and depth snapshots. Newer samples carry an optional scheduled slot time alongside the actual UTC capture timestamp. Older recordings fall back to their captured timestamp and preserve compatibility. Individual queue positions and events between samples are outside the dataset.

**LIVE** identifies direct market capture. **REPLAY** identifies a saved dataset reconstructed without exchange connectivity. **SIMULATION** belongs to Milestone 3. The recorded trade and sampled book formats retain timestamps and provenance for future research.

## Dashboard and experiments

- **Overview** aligns four UTC axes. Scroll to zoom, drag to pan, hover for an aligned crosshair and exact OHLCV, or use **Reset view**. Blue shading marks exchange history. Amber marks partial or unconfirmed local candles, and a hollow marker marks an active local candle. The **Timeframe** control starts a fresh live session at 1m, 5m or 15m. Apply it between recordings. Replay uses the recorded interval.
- **Sampled Level 2** puts the best ask above the spread and the best bid below it. Both sides share a bar scale based on the largest listed size. Select a row for full-precision base quantity and cumulative depth. Cumulative depth adds sizes from the best quote outwards. Several consecutive tape prints can share an aggressor because one order crosses several resting orders, or because several orders arrive on the same side. Increasing **Min size** affects only the tape.
- **Liquidity** shows sampled resting size and the last observed execution price. Hover shows the slot, capture time, price interval, resting size and coverage. Scroll to zoom and drag to pan. Zooming or panning holds that view until **Follow live** or **Reset view** is selected. Hover the settings for definitions. Applying new sampling settings starts a fresh session.
- **Footprint & Profile** shows up to four recent local candles ending at the selected UTC time, or opens one candle in detail. Multi-candle cells align on a real price axis, with sells on the left, buys on the right, and OHLC in the centre. Bold text marks the dominant side when the same-bucket imbalance reaches 60% in magnitude. Δ and V show total per-candle delta and volume. An asterisk flags partial coverage, unavailable cells or a display cap of 12 non-empty buckets near the close per candle. The profile shows an inclusive rolling execution window in UTC and a POC line at the start of the busiest price bucket. Its axis measures executed base quantity.
- **Recording & Replay** retains its original controls. Tape filters, tab selection and chart navigation do not change the recorded event stream. Replay the same dataset twice and compare the final summary with `--inspect-replay`. Timing controls change playback pacing.

## Why heatmap columns go grey

The worker samples a UTC-aligned slot on a monotonic schedule. Plotting uses the scheduled slot. Hover also reports the actual capture time. The previous display floored the capture time to a UTC bucket even though the sampler scheduled relative to startup. Around a UTC boundary, scheduling jitter could place two observations in one bucket and leave the adjacent bucket empty. The baseline capture contained no such collision, so the earlier grey columns seen in another session cannot be attributed to that cause from this capture alone.

| Appearance | Meaning |
| --- | --- |
| Dark blue on the quantity scale | The sampled price range covered the bucket and recorded zero displayed size. |
| Navy | Coverage did not extend through the entire bucket. |
| Purple | A capture attempt occurred while waiting for a usable L2 snapshot or after losing the feed. |
| Grey | No sample exists for that slot between the first and latest retained observations. |

A late worker records the latest due slot once and increments the missed-slot count for skipped intervals. It never copies earlier liquidity into a skipped slot. Startup and reconnect can generate honest stale observations. A quiet but connected book may legitimately retain the same levels across several observations. Heartbeat and connection checks handle liveness, while the header separately shows the age of the latest L2 update.

The price axis fits observed levels with a small margin and respects the configured price-row cap around the latest quote midpoint. Liquidity uses a power scale with the 98th percentile of positive displayed values as saturation. Equal colours can therefore represent different quantities at different times. Use hover to read the exact cell quantity.

## Reconciling session CVD

The header and chart use the same immutable view. Previously, the chart displayed the CVD values saved at visible candle boundaries. The header included the whole session, including retired bars, and a chart could stop at an earlier visible candle or be blank even when the latest session value existed. Closed candles now place CVD at the end of the UTC interval. The last dot shows the exact CVD from the published snapshot, including during an active candle and after older candles age out. Gaps break the line where it would otherwise interpolate across missing intervals. An unrecovered trade gap makes session CVD unavailable until reset. Reset preserves ordinary candle volume and delta while starting CVD at zero.

## Measuring latency and throughput

**Diagnostics** retains the latest 4,096 observations per metric. It reports sample count, p50, p95, p99 and maximum by nearest rank. Rate counters use one-second buckets and a rolling window of approximately 10 seconds. Compare distributions and counts together, especially for rare spikes when p99 and maximum coincide.

| Metric | How to read it |
| --- | --- |
| Exchange trade or L2 batch to receipt | Local UTC when the message is delivered to the Python client minus the exchange timestamp. The signed result includes clock offset, exchange publication and batching, transit, and delivery to the client. Coinbase labels a `level2_batch` update with the exchange time of the most recent match in the batch. |
| WebSocket ping RTT | Time until a pong returns on the same connection, including scheduling. It measures a round trip. |
| Parse and normalise / L2 frame processing / trade analytics | Local monotonic durations measured at separate stages. L2 frame processing includes the existing book parser's own decode and validation. The occasional full snapshot is included with incremental updates. |
| Receipt to commit / pending trades | Time and backlog between observing a trade and accepting it into the contiguous sequence. REST recovery age is reported separately because a recovered trade can be intentionally old. Transport-buffer occupancy is outside this measurement. |
| Snapshot publication / publication to display | Time to build and publish an immutable view, then elapsed time until its first Tk draw or idle widget update. |
| Receipt to display / canvas draw / UI refresh | Time from the latest newly represented WebSocket observation for that workspace to its first render. It includes waiting for worker publication and UI polling. A later canvas in a multi-chart workspace may finish separately. Canvas draw includes the Tk blit, while update time also includes chart construction and widget changes. Software completion can precede display scanout. |
| CPU and memory | Process CPU sampled as a percentage of one core and Windows process working set in MiB. Native compositor memory is outside the process. |

Use the same dataset, sample stride, rendering backend and figure dimensions for before-and-after tests. Keep real live feed measurements separate because market activity varies. Use `--renderer none` to time offline read, analytics and snapshots. Use `--renderer agg` for offscreen raster drawing or `--renderer tk` for raster drawing and a Tk blit with a withdrawn window. Offline renderer mode exercises the earlier single-candle footprint workload for comparison. It omits the live event loop and widget layout. [Coinbase channel timing](https://docs.cdp.coinbase.com/exchange/websocket-feed/channels) · [WebSockets keepalive and round-trip timing](https://websockets.readthedocs.io/en/stable/topics/keepalive.html)

### Measured results

Windows 11 build 26300, Python 3.14.3, Tk 8.6.15 and Matplotlib 3.11.2. The controlled replay used the same public BTC-USD capture before and after the changes. It ran three passes over 483 normalized events, for 1,449 events and 1,227 trade updates. It took a snapshot every third book sample, for 33 snapshot and render opportunities. It rotated through Overview, heatmap and single-candle footprint/profile at 900 × 500 pixels.

| Offline workload | Before | After |
| --- | ---: | ---: |
| No renderer, event rate | 13,184 events/s | 16,837 events/s |
| No renderer, wall time | 0.110 s | 0.086 s |
| Withdrawn Tk renderer, event rate | 216 events/s | 313 events/s |
| Withdrawn Tk renderer, wall time | 6.703 s | 4.626 s |
| Chart build and draw p50 / p95 / p99 / max, 33 frames | 183.223 / 319.052 / 324.599 / 324.599 ms | 127.374 / 207.964 / 221.185 / 221.185 ms |
| Snapshot build p50 with no renderer, 33 snapshots | 0.609 ms | 0.462 ms |

The headless run is short and the analytics implementation is unchanged, so its throughput variation is not evidence of faster algorithms. Rendering remained the dominant cost. Reusing artists and skipping repeated figure layout lowered median chart time by about 30% on this workload. If faster interaction becomes a requirement, measure per-workspace partial redraw or test a plotting toolkit such as PyQtGraph with the same dataset and frame schedule before considering a migration.

A separate 34.28 s headless live run received 940 WebSocket messages (27.42/s) and committed 385 trades (11.23/s), with zero trade gaps. It recorded 31 live and two stale startup samples, with zero missed slots. Offline replay applied the same 385 trades, giving CVD 0.02083138 BTC and profile volume 0.70346124 BTC.

| Headless live metric | n | p50 | p95 | p99 | Max |
| --- | ---: | ---: | ---: | ---: | ---: |
| Exchange trade timestamp to receipt, signed (ms) | 385 | −1,628.893 | −1,591.827 | −1,448.540 | −804.891 |
| L2 batch timestamp to receipt, signed (ms) | 520 | −1,626.760 | −1,583.754 | −1,009.209 | −572.807 |
| WebSocket ping RTT (ms) | 10 | 255.575 | 262.302 | 262.302 | 262.302 |
| Parse and normalise (ms) | 940 | 0.030 | 0.073 | 0.104 | 9.151 |
| L2 frame processing (ms) | 521 | 0.087 | 0.281 | 0.438 | 110.844 |
| Trade analytics (ms) | 385 | 0.038 | 0.072 | 0.103 | 0.166 |
| Trade receipt to commit (ms) | 385 | 0.111 | 0.249 | 0.360 | 0.611 |
| Snapshot publication (ms) | 67 | 0.652 | 1.210 | 1.533 | 1.533 |
| Sample schedule lateness (ms) | 33 | 24.924 | 44.650 | 46.436 | 46.436 |
| Pending trades | 940 | 0 | 0 | 0 | 0 |
| CPU (% of one core) | 67 | 3.032 | 23.578 | 39.373 | 39.373 |
| Working set (MiB) | 67 | 61.902 | 62.051 | 62.141 | 62.141 |

The negative signed values are consistent with a clock offset. They cannot establish one-way network latency. The L2 frame sample includes a full snapshot and incremental batches. This run had no recovered trades, so it supplies no distribution for recovery age.

A separate 30.57 s run exercised the full Tk dashboard with its window withdrawn. Navigating through all five workspaces yielded 1,253 WebSocket messages, 748 applied trades, 28 live samples, two stale startup samples and no missed slots or callback errors. The sample count advanced during every tab dwell. This shows sampling continued during that run; it does not rule out contention on a busier feed or under higher CPU load.

| Withdrawn full dashboard metric | n | p50 | p95 | p99 and max |
| --- | ---: | ---: | ---: | ---: |
| UI update and chart build (ms) | 46 | 11.790 | 40.848 | 151.351 |
| Canvas draw (ms) | 53 | 91.942 | 155.846 | 346.649 |
| Publication to first display (ms) | 43 | 306.922 | 546.989 | 579.167 |
| Market receipt to first display (ms) | 27 | 444.209 | 916.528 | 1,032.661 |
| Sample schedule lateness (ms) | 30 | 28.099 | 46.152 | 47.380 |
| CPU (% of one core) | 60 | 21.257 | 64.657 | 95.174 |
| Working set (MiB) | 60 | 134.000 | 136.379 | 136.578 |

46 updates in 30.57 s is about 1.50 updates/s including tab-triggered refreshes. Tab changes and window withdrawal affect these samples. The two live runs used different market traffic, so use the same-recording offline table for the causal before-and-after comparison.

### Try it yourself

1. Record while moving between Overview and Liquidity. Replay the file and compare the missed-slot count, capture time and colour of a stale slot against its recorded status. Disable **Follow live** and confirm new samples still enter the recording.
2. Find two local candles with consecutive aggressive buys in the tape. Reconcile the left and right footprint cells with per-candle delta, then compare the latest plotted CVD dot with the header. Reset CVD and check that past OHLCV is still visible.
3. Benchmark the same recording with `--renderer none` and `--renderer tk`. Compare p50 and p95 with frame counts, then explain why a 700 ms UI poll matters more to freshness than shaving 0.1 ms from trade analytics.

## Recommended code reading order

1. [`live.py`](../../orderflow/live.py) and [`integrity.py`](../../orderflow/integrity.py) follow normalization, the heartbeat watermark, pending trades, reconnection, and REST reconciliation.
2. [`analytics.py`](../../orderflow/analytics.py) follows `TradeBar.add()`, `Analytics._trade()`, and `profile()` for event-time OHLC, signed-volume accounting, CVD, and POC.
3. [`sampling.py`](../../orderflow/sampling.py) schedules UTC-labelled slots with a monotonic clock. [`heatmap.py`](../../orderflow/heatmap.py) maps captures to the grid and separates zero, unobserved, stale and missing cells.
4. [`recording.py`](../../orderflow/recording.py) and [`runtime.py`](../../orderflow/runtime.py) show persistence, replay pacing, ownership, and bounded display publication.
5. See `cvd_points()` for the final CVD marker, `OverviewArtists` for reused plot objects, and `TimedCanvas` for the render boundary. [Presentation](../../orderflow/presentation.py) · [Plots](../../orderflow/plots.py) · [Dashboard](../../orderflow/dashboard.py)
6. See `Performance` and `replay_benchmark()` for bounded percentiles and controlled workload comparison. [Performance](../../orderflow/performance.py) · [Benchmark](../../orderflow/benchmark.py)

For an interview, be ready to explain why arrival order differs from event time, how an ID watermark prevents double counting, how you prove volume reconciles across views, and what a bounded buffer should do when upstream goes silent or catches up too quickly. Explain how you would test each state with a synthetic event sequence and verify actual venue behaviour separately.
