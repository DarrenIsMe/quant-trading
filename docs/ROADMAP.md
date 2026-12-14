# Development Roadmap

Work through phases in order. For each milestone, record the assumptions, read the core implementation, and check it against a small example before expanding the scope.

## Phase 1 — Market Data and Market Microstructure

**Milestone 1 complete.** The Coinbase Exchange REST pipeline fetches public trades and historical candles, normalises UTC times and decimal values, checks data quality, writes local CSVs, and charts OHLCV and volume. UTC candle reconstruction reuses the original OHLCV calculation. Offline tests and a live BTC-USD run verified the pipeline. See the [Milestone 1 walkthrough](learning/01_market_data.md).

**Milestone 2 complete.** The live Coinbase Exchange Level 2 dashboard reconstructs the book in receive order, displays the ladder and cumulative depth, and resynchronises after disconnects. Offline tests check the book, feed, reconnects, and dashboard. Live BTC-USD data verified the feed and Windows GUI. See the [Milestone 2 walkthrough](learning/02_order_book.md).

**Milestone 3 complete.** The offline exchange simulator maintains individual orders and matches by price and then FIFO at each price. It records deterministic fills, supports cancellations, projects the remaining orders into L2, and measures VWAP and simulated slippage. Offline tests and the Windows Tk demonstration verified matching and the simulator controls. See the [Milestone 3 walkthrough](learning/03_matching_engine.md).

**Milestone 4 implemented.** The live order flow workstation combines Coinbase trades, bounded reconciliation, UTC candles, delta and CVD, footprints, executed volume profiles, and sampled resting liquidity. It records coverage events and replays normalized data offline. Verification includes deterministic tests and separate public WebSocket and REST checks. See the [Milestone 4 walkthrough](learning/04_order_flow.md).

Phase 1 exercises can now compare simulated queue priority, live resting depth, and actual executed flow without treating them as interchangeable measurements.

## Phase 2 — Quantitative Research and Financial Mathematics

**Milestone 5 implemented.** The headless research workflow loads historical candles, individual trades and recorded order flow, then builds causal features and time-aligned labels with chronological validation. It supports repeatable descriptive studies and moving-block uncertainty estimates. Daily momentum and mean-reversion experiments ran on public BTC-USD candles. The short order-flow recording verified plumbing and coverage; longer captures are needed to evaluate its hypotheses. See the [Milestone 5 walkthrough](learning/05_quantitative_research.md).

- Work through simple and log returns, compounding, volatility, correlation, and drawdowns using small price series.
- Form a testable hypothesis, choose a baseline, and use chronological splits to check for look-ahead bias and overfitting.
- Document market data coverage, missing observations, transaction-cost assumptions, and limits on interpretation.
- Finish when the dataset, calculations, and conclusions can be reproduced from recorded inputs and parameters.

## Phase 3 — Backtesting Engine

- Design a deterministic replay loop with explicit event ordering and separation of market events, signals, orders, and fills.
- Track cash, positions, realised and unrealised P&L, fees, and simulated fills. State the assumptions for slippage and order timing.
- Compare a short replay against hand-calculated trades and balances. Add tests for timing, costs, and partial fills as support is introduced.
- Finish when identical inputs produce identical results and the cash and position ledger reconciles.

## Phase 4 — Algorithmic Trading Strategies

- Start with one simple hypothesis, such as momentum or mean reversion. Specify the signal, sizing, entry, and exit rules before testing.
- Compare with a baseline across chronological samples. Test sensitivity to parameters and trading costs.
- Report results from reproducible runs, including unfavourable outcomes and the conditions under which the hypothesis fails.
- Finish when you can explain how the signal behaved out of sample and which assumptions materially affected the result.

## Phase 5 — Risk Management

- Measure exposure, leverage, concentration, drawdown, and turnover. Define position limits, order limits, and a loss threshold.
- Test how a risk check handles positions near a limit, stale prices, and orders that would increase an existing breach.
- Finish when a fixed set of scenarios shows which actions are allowed or blocked and why.

## Phase 6 — Paper Trading and Execution

- Implement the order lifecycle incrementally in a simulator or paper trading environment. Cover acknowledgement, rejection, cancellation, and partial fills.
- Test duplicate events, disconnects, reconciliation, and recovery after restart. Record order decisions and state transitions.
- Finish when a paper session can be reconciled from its logs and restart tests recover the expected orders and positions.

## Phase 7 — C++ and High-Frequency Trading Engineering

- Learn modern C++ ownership, data layout, concurrency, and profiling through small programs with tests.
- Measure Python replay latency and throughput with a fixed workload. Port one measured bottleneck to C++ and compare correctness, latency distributions, and throughput.
- Study timestamping, queues, allocation costs, and cache locality as profiling results warrant.
- Finish when a repeatable benchmark documents the workload, hardware, measurement method, and correctness checks.
