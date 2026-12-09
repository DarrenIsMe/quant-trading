# Milestone 1 — Historical Market Data

This milestone turns public Coinbase Exchange data into validated research inputs. The chart displays historical exchange candles. The trade reconstruction path lets you see how individual executions create OHLCV.

## Three views of the market

| Data | What you can learn | What is lost |
| --- | --- | --- |
| Trades | When executions occurred, at what price, in what size, and which side initiated the match | Resting orders and cancellations between trades |
| OHLCV | First, highest, lowest, and last traded prices in a window, plus the amount traded | The sequence inside the window and the liquidity available at each price |
| Order book | Resting bids and asks, their spread, and displayed size at each level | Executions and hidden liquidity may require other data |

A trade's quantity is denominated in the base asset. For `BTC-USD`, the price is USD per BTC and candle volume is BTC. Multiply a trade's price by its quantity to get its USD notional. Summing quantities and summing notionals answer different questions.

## REST and Coinbase Exchange

A REST request asks a server for a snapshot of data. These public `GET` endpoints require no API credentials. The path selects the trading product, such as `BTC-USD` or `BTC-EUR`, and query parameters select a page or time range.

- `/products/{symbol}/trades` returns individual records with `trade_id`, `time`, `price`, `size`, and `side`. Coinbase's `side` names the resting maker. A maker sell means an incoming buyer was the aggressor, so the stored `aggressor_side` is `buy`. The client follows `CB-AFTER` with the `after` parameter to fetch older pages and requests at most 1,000 trades per page. [Trade endpoint](https://docs.cdp.coinbase.com/api-reference/exchange-api/rest-api/products/get-product-trades) · [Pagination](https://docs.cdp.coinbase.com/exchange/rest-api/pagination)
- `/products/{symbol}/candles` returns positional rows ordered as `[time, low, high, open, close, volume]`. Coinbase caps requests at 300 candles and may return rows outside the requested start. The client requests up to 299 windows per page to allow for an inclusive end in the response, then keeps only opens in the page's half-open range. Available intervals are 1, 5, and 15 minutes, 1 and 6 hours, and 1 day. The API can omit intervals, including those with no trades. [Candle endpoint](https://docs.cdp.coinbase.com/api-reference/exchange-api/rest-api/products/get-product-candles)
- The client uses a configurable timeout and spaces consecutive page requests. HTTP 429 triggers up to two retries using `Retry-After` when supplied or a short backoff. If the requested wait exceeds 10 seconds or attempts are exhausted, the client reports the rate limit. Other network failures, HTTP errors, and invalid responses stop the download. Limits are shared by public requests from the same IP. [Rate limits](https://docs.cdp.coinbase.com/exchange/rest-api/rate-limits)

## UTC and Unix time

Coinbase trade times use ISO 8601 with an offset. Candle opens use whole seconds since 1970-01-01 00:00:00 UTC. For example, Unix second `1735689600` is `2025-01-01T00:00:00Z`, which is also the instant represented by `2025-01-01T08:00:00+08:00`.

The pipeline stores timezone-aware UTC `datetime` objects and writes UTC ISO strings with a `Z` suffix. A timestamp without an offset is rejected because interpreting it in the computer's local timezone could move a trade into a different candle. Python `datetime` retains microseconds, so any finer timestamp precision is lost. Trade ID breaks ties for the same product when times are equal at the stored precision.

## How trades become candles

The bucket timestamp is the UTC time rounded down to a fixed interval. The loop uses half-open windows. A five-minute candle opening at 10:00 includes trades at 10:00:00 and 10:04:59.999999. A trade at exactly 10:05:00 starts the next candle.

The following arithmetic uses tiny illustrative values. It is a hand calculation.

| UTC time | Price | Quantity | Candle open time |
| --- | ---: | ---: | --- |
| 10:00:10 | 100 | 0.10 | 10:00 |
| 10:01:30 | 104 | 0.20 | 10:00 |
| 10:04:59 | 99 | 0.05 | 10:00 |
| 10:05:00 | 102 | 0.15 | 10:05 |

The 10:00 candle has open 100, high 104, low 99, close 99, and volume 0.35. Given the same set of trades, swapping the first and last trades changes open and close. It leaves high, low, and volume alone. The exercise uses `Decimal` for prices and quantities. Ingested decimal strings and numeric JSON literals retain their decimal values through storage. The chart converts values to floats for drawing.

The API client returns trades oldest first. `iter_valid_trades()` checks timestamp order and uses the numeric trade ID to break ties within a product. A product and trade ID identify a trade within this exchange. Two products can reuse the same ID. The client and aggregation accept identical repeats once, while conflicting copies fail. Standalone CSV validation also flags exact duplicates so you can investigate the source.

## Coverage and data quality

| Severity | Examples | Pipeline behaviour |
| --- | --- | --- |
| Error | Missing fields, invalid or non-finite numbers, nonpositive trade prices or sizes, a duplicate ID during validation, conflicting duplicates during ingestion or aggregation, invalid OHLC, out-of-order input | Stop and report the problem. Failed downloads do not replace a saved CSV. |
| Warning | Missing candle windows, an empty dataset, an unclosed snapshot, uncertain trade coverage, fewer windows or trades than requested | Report the issue and retain available rows. Missing intervals remain gaps. |

Valid candles satisfy `low <= open <= high` and `low <= close <= high`, with nonnegative volume. Opens must align to their UTC interval. When downloading a requested range, the CLI checks how many windows are absent, including gaps at the ends. When validating a saved candle CSV, it can detect interior gaps but cannot infer the original requested bounds from that file alone. A gap could reflect inactivity or incomplete exchange history.

A closed window has passed its closing time. `is_closed` records that timing check when the candle was downloaded or reconstructed. It does not establish that the trade sample contains every execution. Recent-trade pagination is count-based, so the first and last buckets can be cut short even after they close. The pipeline flags all trade-derived coverage as unverified. Compare a reconstructed candle to an exchange candle only if you can independently establish complete trade coverage and confirm the same venue, product, opening time, interval boundaries, price units, and volume units. The demonstration makes no such comparison.

## Data flow

```mermaid
flowchart LR
    API[Coinbase Exchange REST] --> Normalize[Normalize UTC times and decimals]
    Normalize --> Check[Check rows and order]
    Check --> Trades[Trade CSV]
    Check --> Candles[Exchange candle CSV]
    Trades --> Aggregate[Group ordered trades by UTC window]
    Aggregate --> Derived[Trade-derived candle CSV]
    Candles --> Chart[Price and volume chart]
    Derived --> Chart
```

## Code walkthrough

Read the first four rows in order for the market data logic. The last three show how to run and inspect it.

| Read | Start with | What to look for |
| --- | --- | --- |
| [`models.py`](../../market_data/models.py) | `Trade`, `Candle`, `window_start()` | Named fields and UTC window alignment. Flooring the elapsed time since the epoch gives a full opening timestamp, including the date. |
| [`coinbase.py`](../../market_data/coinbase.py) | `normalize_trade()`, `normalize_candle()`, then `fetch_trades()` and `fetch_candles()` | Maker-side inversion, positional candle fields, cursor pagination, and time-range pagination. HTTP error handling is in `_get_page()`. |
| [`aggregation.py`](../../market_data/aggregation.py) and [`candlestick.py`](../../market_data/candlestick.py) | `aggregate_trade_candles()` and `calculate_ohlcv()` | Consecutive UTC buckets feed a single OHLCV pass. Your original functions still support the time-of-day exercise. |
| [`validation.py`](../../market_data/validation.py) | `record_trade()`, `iter_valid_trades()`, `validate_candles()` | Identity, order, price and quantity rules, OHLC invariants, and gaps. |
| [`storage.py`](../../market_data/storage.py) | `write_trades()` and `read_trades()` | UTF-8 CSV round-tripping without converting financial values to floats. A temporary file protects an existing dataset if writing fails. |
| [`chart.py`](../../market_data/chart.py) | `save_candlestick_chart()` | The wick spans low to high, the body spans open to close, and the volume subplot shares the UTC time axis. |
| [`__main__.py`](../../market_data/__main__.py) | `main()` | Argument parsing, module calls, error messages, and output paths. |

The adapter hands each bucket directly to the original OHLCV code:

```python
summary = calculate_ohlcv(
    {"price": trade.price, "quantity": trade.quantity} for trade in bucket
)
```

Grouping and folding an already ordered sequence takes expected O(n) time for n trades. The duplicate check stores O(n) trade identities and the result stores O(m) candles. The client sorts downloaded trades before writing them, which can take O(n log n) time.

## Run it and experiment

Use the [README commands](../../README.md#run-the-historical-data-pipeline) to download recent trades, fetch historical candles, validate both files, and draw the chart. Successful downloads write real exchange data. An unavailable API produces an error. Automated tests use explicitly labelled synthetic records and mocked requests so they can run offline.

1. Download a fixed historical period using `--end`. Chart it at 5-minute and 15-minute intervals with the corresponding limits. Locate a price move and inspect how the wick, body, and summed volume change with the interval.
2. Inspect the first two trades in the CSV. Convert their UTC timestamps to your local timezone and determine the five-minute UTC window for each.
3. Copy the trade CSV under `data/` and duplicate a row. Validate the copy to see the duplicate error, then aggregate it to observe that an identical repeat does not add volume. Change the duplicated row's quantity and see the conflict error.
4. Run `pytest tests/test_historical_pipeline.py -q` through the virtual environment. Read the midnight test, then work out the OHLCV tuple before looking at the expected result.

## Scope and follow-up

The client works with one exchange and one product per download. Reconstructions and charts use one product at a time. CSV files are local snapshots loaded into memory. They do not store the overall request bounds or a manifest of proven coverage. For larger datasets, recording query metadata, persisting incremental history, and verifying trade completeness would make investigations and comparisons more reliable. Order book reconstruction is still ahead in Phase 1.
