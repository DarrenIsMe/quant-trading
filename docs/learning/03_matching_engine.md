# Milestone 3 — Exchange Matching Engine Simulator

All prices, orders, and trades in this module are simulated. The engine processes a single product in memory and advances a logical clock as accepted orders arrive.

## Matching rules

A **limit buy** specifies the most it can pay. A **limit sell** specifies the least it can accept. A **market order** in this simulator specifies a base-asset quantity and takes whatever opposite-side liquidity is available. A market order can fill at several prices, and its unfilled quantity is cancelled. A limit order keeps any unfilled quantity resting at its limit until matched or cancelled.

The best available opposite price has priority. A buy sees the lowest asks first. A sell sees the highest bids first. Within a price level, the earliest order goes first. This is **price-time priority**, with a first-in, first-out (FIFO) queue at each price.

The **maker** supplied an order that was already resting. The **taker** is the incoming order that crosses it. Each execution uses the maker's price. A limit order can take liquidity on arrival and make liquidity later if a remainder rests. The simulator uses this basic continuous matching model. Exchanges can additionally distinguish displayed and hidden quantities or use rules for auctions and self-trade prevention. [Coinbase matching engine](https://docs.cdp.coinbase.com/exchange/concepts/matching-engine) · [Coinbase Markets Trading Rules](https://www.coinbase.com/legal/trading_rules)

## Numerical example

The demonstration starts with the following order queues. Positions start at 1 at every price.

| Side | Price | Queue head first |
| --- | ---: | --- |
| Bid | 99 | BID-A × 2, BID-B × 3 |
| Bid | 98 | BID-C × 4 |
| Ask | 101 | ASK-A × 1, ASK-B × 2 |
| Ask | 102 | ASK-HIGH × 4 |

ASK-HIGH arrived earlier than ASK-A and ASK-B. Price priority still makes 101 trade before 102. An incoming market buy for 4 fills one from ASK-A at 101, two from ASK-B at 101, and one from ASK-HIGH at 102. This is **walking the book**. ASK-HIGH is partially filled and stays at the head of 102 with 3 units. This submission traded at two prices and fully depleted one price level.

The volume-weighted average execution price is `(1 × 101 + 2 × 101 + 1 × 102) / 4 = 101.25`. Relative to the best ask of 101 immediately before submission, the adverse slippage is 0.25 quote units per base unit. For sells, the sign reverses to `best bid − VWAP`. No fills means VWAP and slippage are undefined.

The next order is a limit sell of 6 at 99. It takes two from BID-A, then three from BID-B at 99, and rests one at 99. The next remaining bid is 98, which is outside the seller's limit. The final book has 4 bid units at 98 and 1 and 3 ask units at 99 and 102.

This slippage measures how far executions walked the displayed simulated liquidity. Real market impact can include reactions by other participants, replenishment, cancellations, and price changes around the order. The simulator has no mechanism to estimate those effects.

## Order lifecycle and desktop data flow

```mermaid
flowchart TD
    Submit[Submit market or limit order] --> Validate[Validate fields and ID]
    Validate -->|Invalid| Reject[Report rejection]
    Validate -->|Valid| Match[Match best opposite price and queue head]
    Match -->|No remainder| Filled[Filled]
    Match -->|Market remainder| Cancelled[Cancel unfilled quantity]
    Match -->|Limit remainder| Rest[Append to limit price queue]
    Rest -->|Later executions| MatchRest[Update fill and remaining quantities]
    Rest -->|Cancel by ID| CancelRest[Remove resting remainder]
    MatchRest -->|Remainder| Partial[Keep original queue priority]
    MatchRest -->|No remainder| Filled
```

```mermaid
flowchart LR
    GUI[Tk submit, cancel, or reset] --> Engine[MatchingEngine]
    Demo[Deterministic terminal demo] --> Engine
    Engine --> Orders[FIFO queues and order states]
    Engine --> Executions[Execution history and submission analytics]
    Orders --> L2[Aggregate remaining quantities into L2]
    Executions --> Trade[Adapt fills to the market data Trade model]
```

An accepted order appears in arrival order with an immutable record. A later fill or cancellation replaces its current state. The `Submission` report captures the state and analytics at arrival. A market order can have status `cancelled` and a nonzero filled amount. Its status describes the termination of the remainder. Invalid submissions raise an error before changing the book, allocating an arrival sequence, or recording a trade. An ID stays reserved for the full simulation, even after its order finishes.

Every order obeys:

```text
original quantity = filled quantity + remaining quantity + cancelled quantity
```

Each accepted order gets the next positive arrival sequence and a timestamp at that many seconds after 2000-01-01 00:00:00 UTC. All its executions share that timestamp and have increasing trade IDs. This produces the same ordering on replay and introduces no dependency on wall-clock timing.

## Important code and complexity

Read the engine before the interface.

| Start here | What to trace |
| --- | --- |
| [`engine.py`](../../matching_engine/engine.py) | `submit()` validates and timestamps the incoming order. `_match()` sorts opposite price levels and walks each FIFO queue. |
| [`models.py`](../../matching_engine/models.py) | `Order` and `Execution` separate individual order state from fills. `summarize_execution()` computes VWAP, the signed adverse slippage, and the distinction between prices traded and prices fully depleted. |
| [`engine.py`](../../matching_engine/engine.py) | `cancel()` removes a single resting ID. `resting_orders()` exposes priority and `level2()` aggregates the quantities. |
| [`test_matching_engine.py`](../../tests/test_matching_engine.py) | Trace the replay and conservation test to see how the suite checks every maker and taker against available quantity. |
| [`demo.py`](../../matching_engine/demo.py), [`dashboard.py`](../../matching_engine/dashboard.py), [`__main__.py`](../../matching_engine/__main__.py) | Sample data, Tk widgets, and command-line plumbing. Matching rules live in the engine. |

At each execution, the smaller remaining quantity determines the fill size:

```python
maker = self._orders[queue[0]]
quantity = min(remaining, maker.remaining_quantity)
remaining -= quantity
maker_remaining = maker.remaining_quantity - quantity
```

The maker stays at the queue head if it still has quantity. A filled maker is removed in constant time with `popleft()`. When a queue empties, the engine removes its price. If a limit order has a remainder, the next opposite price must be outside the limit or that side is empty. This is why the resting book stays uncrossed after each submission.

Each side maps a `Decimal` price to a `deque` of order IDs. The ID dictionary gives expected O(1) state lookup. A submission sorts P opposite prices and generates F fills in O(P log P + F) worst-case time, with O(P + F) extra space for sorting and reporting. Cancellation costs O(Q) for the search within the one queue containing Q orders. Building L2 visits each resting order once, and sorting the L2 view is separate. The engine retains accepted orders and trades in memory.

## L2, latency, and limits

An L2 ask size of 3 can be one order for 3 or a queue of orders for 1 and 2. The engine can sum its own orders into the same L2 format used by the live dashboard's core. That projection loses the IDs and time priority at each price. Coinbase L2 cannot recover those queues. `Execution.as_market_trade()` produces a record compatible with the historical pipeline for exercises such as OHLCV aggregation. Keep these records in a separate simulated dataset because the common trade model does not carry provenance.

Queue position depends on arrival at the engine. At a shared price, lower latency can mean earlier arrival and a greater chance of filling before liquidity runs out. The simulator's sequence is a teaching device. It does not model transport, exchange processing delay, or competition for queue position.

Prices and quantities accept positive finite decimals with up to 12 whole digits and 8 decimal places. Arithmetic uses a fixed decimal context, and the interface rounds displayed averages and slippage to at most eight decimal places. This local simulator uses a single serial input stream. It omits production concerns such as account balances, fees, tick and lot rules for specific products, venue-specific order instructions, durability, and recovery.

## Follow an order in the desktop workspace

The two active ladders show orders that still have open quantity. Order History includes closed orders and can filter by current status. Active includes orders with any remaining quantity. Partially filled means an order has filled some quantity and is still open. A market order with both fills and a cancelled remainder appears under Cancelled.

Select a row in a ladder or in Order History to see its current quantities and related executions as maker or taker. Average fill price covers both roles. Arrival slippage uses only the fills from the original submission, with the best opposite quote as the benchmark. Choose **Show all** to clear the inspection filter. Hover over a heading or open **Glossary** for definitions.

The coloured order-progress bar uses green for filled, blue for open, and red for cancelled. Ladder bars share a scale based on the largest individual resting order. After a match, touched price levels that remain visible and the new executions are highlighted. A fully cleared price disappears from the ladder and is explained in the activity log.

Sample aliases appear in the window while internal and terminal IDs stay stable. For example, **Sample sell 2** is ASK-A and **Sample sell 3** is ASK-B. **Step demo** starts a fresh sample book. Each submission matches as a single engine action. **Next step** highlights its actual fills one at a time so you can follow price priority and FIFO.

## From individual orders to simulated Level 2 and depth

The three tabs beside the order ticket show the same simulated book. **Individual Orders (L3-style)** shows one row per resting order, including its ID, FIFO position at its price, and open quantity. **Aggregated Price Levels (L2)** shows one row per price and side. It sums open quantity, counts resting orders at that price, and adds cumulative quantity. The L2 bars share a scale based on the largest level on either side. To cancel, select an individual order or use Order History.

Consider the seeded asks. At 101, two orders with sizes 1 and 2 form one L2 level of 3 units. At 102, one order adds 4 units.

| Ask price (USD) | Open quantities (BTC) | Resting orders | L2 quantity (BTC) | Cumulative quantity (BTC) |
| ---: | --- | ---: | ---: | ---: |
| 101 | 1 + 2 | 2 | 3 | 3 |
| 102 | 4 | 1 | 4 | 7 |

Cumulative ask depth at 102 is the size available at 102 or cheaper. A buy that can pay up to 102 can take 7 units in this example. The bid side runs in the opposite price direction. Starting at 99, the two bids total 5 units. Adding the bid of 4 at 98 gives cumulative bid depth of 9 units at 98 or better.

Resting a new order adds its open quantity to the level and every cumulative total farther from the best quote on that side. A partial fill reduces the quantity while keeping the order count unchanged. A full fill or cancellation lowers the count and removes the price level when its last order leaves. Both ladders and the chart refresh after each simulator action.

Milestone 2 receives Coinbase Exchange price-level totals and uses the same cumulative-depth calculation on the displayed levels. Here the simulator can also show order counts because it owns the individual queues. A visible size of 3 could be a single order of 3 or several orders in different arrival positions. Many different queues produce the same totals, and even a count of 2 gives neither the IDs nor their FIFO order.

### Follow the data in the code

1. [`MatchingEngine.level2()`](../../matching_engine/engine.py) walks each price queue and adds each order's remaining quantity to the level total.
2. [`read_book_views()`](../../matching_engine/book_views.py) combines that detached L2 book with the simulator's resting orders. It calls the shared [`OrderBook.metrics()`](../../orderbook/book.py) to sort prices and calculate cumulative depth, then adds the order count at each price.
3. [`MatchingDashboard._refresh()`](../../matching_engine/dashboard.py) feeds the same view to both ladders, the summary cards, and the [depth chart](../../matching_engine/depth_chart.py). Switching tabs changes what you see. The order ticket is the same across all tabs.

The **Market Depth** tab draws green bids and red asks as steps. The dashed lines mark the best prices, and the dotted line marks the midpoint when both sides exist. Hover to see the nearest resting price and its cumulative quantity. Scroll to zoom the price axis and use **Reset zoom** to restore the full range. Book changes restore the full range automatically. An empty book shows a message, and a one-sided book shows only the available curve and quote.

### Three depth experiments

1. **Group the starting orders.** Load the sample book and compare the two asks at 101 in Individual Orders with the L2 row. Check its total of 3 and count of 2. Hover near 102 on Market Depth and check that cumulative ask depth reaches 7.
2. **Separate quantity from count.** On a fresh sample, post a limit sell of 2 at 101. Take 0.5 at market twice with two buys. After the first buy, ask quantity at 101 falls from 5 to 4.5 and the count stays at 3. After the second, the first maker is fully filled, the count falls to 2, and the cumulative depth at 102 falls to 8.
3. **Watch prices disappear.** On a fresh sample, select and cancel both orders at 101. The best ask moves to 102. Cancel the last ask and check that the ask curve and midpoint disappear while the bids remain. **Reset** brings back the empty-book message.

## Try three matching experiments

1. **See FIFO change.** Load the sample book, cancel **Sample sell 2** (ASK-A), and post a new limit sell of 1 at 101. Submit a market buy of 1. **Sample sell 3** (ASK-B) should fill first because the replacement joined the back.
2. **Compare a limit with a market order.** On a fresh sample book, buy 4 with a limit of 101. Check that 3 fill and 1 rests. Reload the sample book and buy 4 at market. Explain the extra execution at 102 and the extra 0.25 in VWAP per unit.
3. **Watch a market remainder cancel.** Reload the sample book and buy 9 at market. Check that 7 fill, 2 cancel, and no buy remains in the ladder. Reconcile the quantities against the trade log.

Launch the window or print the replay using the [PowerShell commands](../../README.md#launch-the-matching-engine-simulator).
