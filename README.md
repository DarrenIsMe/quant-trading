# Quantitative Trading Learning Project

This is a hands-on project for learning quantitative research, algorithmic trading, and high-frequency trading engineering. It starts in Python with market data and market microstructure. Later phases add research, simulation, risk controls, paper trading, and modern C++ for low-latency engineering.

## Learning objectives

- Explain how order books, spreads, liquidity, and matching affect trades.
- Use probability, statistics, and financial mathematics to form and test trading hypotheses.
- Build reproducible simulations that account for data timing, fees, slippage, and fills.
- Evaluate strategies using returns, drawdowns, exposure, and execution costs.
- Design and test risk controls and order handling in a paper trading environment.
- Profile market data processing and measure latency and throughput in Python and C++.

## Technology stack

| Role | Tools |
| --- | --- |
| Initial development | Python 3.14.3, `venv`, pip |
| Numerical analysis and visualisation | NumPy, Pandas, Matplotlib |
| Matching simulation interface | Tkinter |
| Market data interfaces | Requests for Coinbase Exchange REST data, websockets for public Level 2 |
| Automated testing | Pytest |
| Version control | Git and GitHub |
| Later engineering phases | Modern C++, compiler and profiling tools |

## Planned architecture

| Area | Responsibility |
| --- | --- |
| `market_data/` | Fetch, normalise, validate, store, aggregate, and chart historical market data. |
| `orderbook/` | Reconstruct live Coinbase Level 2 state and display a sampled view with Matplotlib. |
| `matching_engine/` | Simulate price-time matching, individual order queues, and execution analytics offline. |
| `orderflow/` | Ingest Coinbase trades and sampled depth, build order flow analytics, and record or replay sessions. |
| `data/` | Store local downloads and derived market datasets. Git tracks the directory placeholder. |
| `research/` | Validate datasets, build causal features and future labels, and evaluate prespecified studies. |
| Backtesting | Replay market events, simulate fills and costs, and account for cash and positions. |
| Strategies and risk | Generate signals, size positions, and enforce trading limits. |
| Paper trading and execution | Track order state, handle simulated fills, and reconcile positions. |
| `tests/` and `docs/` | Hold automated tests, project notes, and the learning roadmap. |

Market events will flow from normalisation into research and replay. Later, strategy signals will pass through risk checks before simulated execution. A shared event format will let the same strategy logic run against recorded and paper trading feeds.

## Local setup

From the repository root in Windows PowerShell with Python 3.14.3 installed:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pip check
```

If `.venv` already exists, start with the install command. The commands call the virtual environment’s interpreter directly, so activation is optional.

Store downloaded datasets under `data/`. Keep any future API credentials in environment variables or local ignored files.

## Current status

Milestone 1 delivers the historical market data pipeline. It downloads public trades and closed historical candles from Coinbase Exchange, saves UTC and decimal data to CSV, and builds candles from ordered trades using the original OHLCV calculation. The full pipeline has run against live `BTC-USD` data, and the automated tests use offline fixtures. See the [Milestone 1 walkthrough](docs/learning/01_market_data.md).

Milestone 2 delivers a live Level 2 order book for a configurable Coinbase Exchange product. It reconstructs the book from a WebSocket snapshot and updates, measures displayed liquidity, and hides prices when the feed becomes stale. Live BTC-USD data verified the WebSocket connection and the Windows TkAgg dashboard. See the [Milestone 2 walkthrough](docs/learning/02_order_book.md).

Milestone 3 delivers an offline matching engine simulator. It processes market and limit orders in price-time order, maintains FIFO queues, records fills, and measures execution price and slippage. The Tk window and deterministic terminal demo use simulated orders and prices. See the [Milestone 3 walkthrough](docs/learning/03_matching_engine.md).

Milestone 4 delivers the live Coinbase Exchange order flow workstation with candles, Time and Sales, delta, CVD, footprints, volume profiles, a sampled liquidity heatmap, and local replay. The [learning guide](docs/learning/04_order_flow.md) explains the calculations and coverage indicators.

Milestone 5 adds a headless quantitative research environment for Coinbase candle, trade and recorded Level 2 datasets. It builds causal features and aligned future targets, evaluates chronological samples, and generates reproducible statistical reports. See the [Milestone 5 walkthrough](docs/learning/05_quantitative_research.md).

## Run quantitative research

PowerShell from the repository root:

```powershell
$py = ".\.venv\Scripts\python.exe"
& $py -m research fetch-candles --product BTC-USD --interval 1d --start 2021-01-01T00:00:00Z --end 2026-12-01T00:00:00Z --output data/research/btc-usd-1d-20210101-20261201.csv
& $py -m research run --dataset data/research/btc-usd-1d-20210101-20261201.csv --kind candles --experiments A B --walk-folds 2 --output data/research/daily-study-01
& $py -m orderflow --symbol BTC-USD --collect 3600 --record btc-l2-hour-01 --warmup 0 --heat-depth 25 --record-max-mib 250
& $py -m research inspect data/orderflow/btc-l2-hour-01 --kind recording
& $py -m research run --dataset data/orderflow/btc-l2-hour-01 --kind recording --experiments C D E --output data/research/l2-study-01
& $py -m research run --config data/research/daily-study-01/config.json --output data/research/daily-study-02
```

The workflow exports separate feature and target CSVs, charts, a report, and a reusable configuration under the ignored `data/` directory. The collector uses the Milestone 4 recording format without opening a dashboard. Choose new recording and report directory names. Use `--help` on each command for options.

## Launch the order flow workstation

From the repository root in PowerShell:

```powershell
$py = ".\.venv\Scripts\python.exe"

& $py -m orderflow --symbol BTC-USD --interval 1m --bucket 5
& $py -m orderflow --symbol BTC-USD --interval 5m --bucket 10 --record research-01
& $py -m orderflow --replay data/orderflow/research-01 --speed 2
& $py -m orderflow --replay data/orderflow/research-01 --inspect-replay
& $py -m orderflow --symbol BTC-USD --smoke-test 25
& $py -m orderflow --symbol BTC-USD --live-benchmark 34 --record timing-01
& $py -m orderflow --replay data/orderflow/timing-01 --benchmark --renderer none
& $py -m orderflow --replay data/orderflow/timing-01 --benchmark --renderer tk
& $py -m pytest -q
```

Use **Overview** for timeframes, aligned charts, the two-sided ladder, and tape. **Liquidity** shows sampled resting size, depth, and coverage. **Footprint & Profile** compares executions across candles or inspects one candle. **Recording & Replay** controls local capture and playback. **Diagnostics** reports rates, process resource use and bounded timing distributions. `--record` uses a new ignored directory under `data/orderflow/`. Replay uses the recording's product, interval, and bucket settings. The Tk benchmark withdraws its window and measures chart drawing with the Tk backend. Use `--help` for retention, sampling, warm-up and benchmark options.

## Launch the matching engine simulator

From the repository root in Windows PowerShell:

```powershell
.\.venv\Scripts\python.exe -m matching_engine
.\.venv\Scripts\python.exe -m matching_engine --demo
```

The first command opens the dark Tk simulator with a sample book. Submit a market buy of 4, select an order to inspect its executions, or select a resting row and use **Cancel selected**. **Run demo** completes the sample scenario. **Step demo** and **Next step** review its recorded fills in priority order. **Reset** clears the simulated book and history. The second command prints the original terminal demo and exits. Both commands accept `--symbol` to label the simulated instrument.

Use **Individual Orders (L3-style)**, **Aggregated Price Levels (L2)**, and **Market Depth** to compare the same simulated book. On the chart, hover over a price for cumulative size or scroll to zoom.

## Launch the live order book

From the repository root in Windows PowerShell:

```powershell
.\.venv\Scripts\python.exe -m orderbook --symbol BTC-USD --levels 12 --imbalance-levels 10
```

The dashboard uses Matplotlib TkAgg and needs a desktop session with Tk installed. Close the window to stop the feed. Adjust the visible levels and imbalance depth independently. The display refresh interval defaults to 250 ms and can be changed with `--refresh-ms`.

To verify the live connection without a window:

```powershell
.\.venv\Scripts\python.exe -m orderbook --symbol BTC-USD --smoke-test 25
```

The dashboard subscribes to Coinbase Exchange's public `level2_batch` and `heartbeat` channels. The smoke test requires a subscription acknowledgement, a snapshot, an incremental update, and a heartbeat. It exits with an error if it cannot verify all four by the deadline. [Coinbase Exchange WebSocket channels](https://docs.cdp.coinbase.com/exchange/websocket-feed/channels)

## Run the historical data pipeline

From the repository root in PowerShell:

```powershell
$py = ".\.venv\Scripts\python.exe"

# Download recent trades and a fixed historical candle window.
& $py -m market_data trades --symbol BTC-USD --limit 1100
& $py -m market_data candles --symbol BTC-USD --interval 5m --limit 305 --end 2025-01-03T00:00:00Z

# Validate the downloads, reconstruct candles, and chart the exchange candles.
& $py -m market_data validate trades data/trades.csv
& $py -m market_data validate candles data/candles.csv
& $py -m market_data aggregate --input data/trades.csv --interval 1m
& $py -m market_data chart --input data/candles.csv --output data/candles.png

# Run the offline tests.
& $py -m pytest -q
```

The pipeline writes `data/trades.csv`, `data/candles.csv`, `data/trade_candles.csv`, and `data/candles.png` by default. Git ignores the generated files. HTTPS requests are public and require no credentials. The commands fail with an explicit message when the exchange cannot be reached.

Supported intervals are `1m`, `5m`, `15m`, `1h`, `6h`, and `1d`. For `candles`, `--limit` counts requested time windows and `--end` is an optional exclusive cutoff with an explicit UTC offset. The pipeline aligns the cutoff down and excludes the currently forming window. The API may omit windows. For `trades`, `--limit` counts unique recent trades across pages.

A reconstructed candle describes the supplied trades. A closed time window alone cannot establish complete trade coverage, so the pipeline reports that coverage as unverified. Use the exchange candle CSV for the historical chart demonstration. See the [official candle documentation](https://docs.cdp.coinbase.com/api-reference/exchange-api/rest-api/products/get-product-candles) and the [trade endpoint documentation](https://docs.cdp.coinbase.com/api-reference/exchange-api/rest-api/products/get-product-trades).

## Development roadmap

1. Market Data and Market Microstructure
2. Quantitative Research and Financial Mathematics
3. Backtesting Engine
4. Algorithmic Trading Strategies
5. Risk Management
6. Paper Trading and Execution
7. C++ and High-Frequency Trading Engineering

See [the roadmap](docs/ROADMAP.md) for exercises and completion criteria and [the development guidelines](AGENTS.md) for how we’ll work through each phase.
