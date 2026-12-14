# Milestone 5 — Quantitative Research and Financial Statistics

Quantitative research turns a market observation into a measurable question. A discretionary trader can interpret context and make a judgment each time. A systematic researcher writes down the observation, the mathematical rule, the decision time and the evidence that would change their conclusion. For example, define recent strength as a 20-day return and test whether it relates to returns over the next five daily candles. That is a hypothesis about price behaviour. A future strategy would also need an executable decision rule, a size, and a cost model.

## From market data to evidence

```mermaid
flowchart LR
  A[Milestone 1 candles or trades CSV] --> C[Validate identity and timestamp provenance]
  B[Milestone 4 manifests and JSONL] --> C
  C --> D[Coverage and a causal feature grid]
  D --> E[Features available at t]
  D --> F[Future targets with bounded alignment]
  E --> G[Chronological splits and boundary purge]
  F --> G
  G --> H[Prespecified experiments and block inference]
  H --> I[Config hashes charts and reports]
```

1. Choose one product, venue, source and sample cadence. Inspect coverage before defining a horizon.
2. Specify your feature and prediction target separately. Decide what could have been known at the decision timestamp, including the availability of the price used as the target basis.
3. Fix the questions, horizons, target matching tolerance and sample sufficiency rule. Choose development and final test periods using feature dates alone.
4. Explore the training sample. Learn regime boundaries or quantile cutoffs there. Use validation and optional expanding-window folds to check stability.
5. Evaluate the locked specification on the final time block. Inspect both effect size and uncertainty. Compare cost and implementation requirements before proposing any trading rule.

## Research clocks and coverage

| Input | Event time | Earliest usable information | Research use |
| --- | --- | --- | --- |
| Milestone 1 closed OHLCV CSV | UTC candle opening time | Nominal close, an explicit assumption for downloadable history | Candle features and close-to-close labels |
| Milestone 1 individual trades CSV | Exchange execution time | Original local receipt is unavailable | Descriptive event-time execution volume and VWAP. Receipt-time labels stay unavailable. |
| Milestone 4 recording trade | Exchange execution time | The later of recorded receipt and local commit, clamped to recorded sequence on wall-clock regressions | Flow available as of an L2 decision |
| Milestone 4 sampled L2 | Scheduled UTC slot when present | Actual local sample capture and position in the event sequence | Displayed depth, spread, microprice and mid-price labels |

A trade stamped 12:00:07 at the exchange can have local receipt 12:00:01.500 and be committed at 12:00:02.300 after reconciliation. A book sampled locally at 12:00:02.200 cannot include that trade in an order-flow feature. A later sample can. Sequence order resolves ties when two committed events share a timestamp. The workflow keeps exchange time, actual receipt, commit availability, scheduled slot, actual book capture and last L2 update receipt distinct. It audits signed WebSocket receipt-minus-exchange differences separately from REST recovery. A negative difference can result from clock offset and says nothing about actual one-way transit. The preceding workstation probe found a median near −1.63 seconds.

Coverage events retain local observation time and any exchange-time heartbeat watermark. For a flow window to contribute signed quantities, local feed coverage must have been verified throughout the window and the decision must have a live two-sided quote. This describes the reliability of the locally observed sequence; the exchange-time watermark does not prove every remote event up to the local decision time had arrived. A disconnected or explicitly incomplete period invalidates affected work and breaks continuity for future labels. Historical bars with missing slots and unclosed bars break their contiguous series.

A missing L2 slot has no observed sample. A stale slot records an attempted capture without a usable book. An unobserved price falls outside all or part of sampled depth. An observed zero means the price bucket was in range and contained no displayed quantity. For example, if the book spans 98–102 and the complete bucket [100, 101) holds no orders, it contributes a known zero. A bucket beyond a truncated tail has unknown quantity. The loader records gaps between retained slots and preserves actual captures. For older recordings it falls back to the UTC floor of capture time and flags same-slot collisions, which can make a legacy gap ambiguous. L2 observations describe resting size at the sampling times. Cancellations, additions, fills and individual queue positions between observations cannot generally be recovered from them.

### The earlier trade-count discrepancy

`milestone4-verified-20261214-133333` contains 16 unique consecutive trade IDs from 1185512173 through 1185512188. Replaying the prefix through event 27 applies 15 trades. Event 28 is the last trade, at 13:33:36.898370 UTC. Event 29 records shutdown at 13:33:37.233638 UTC. Full replay applies all 16 with zero gaps. The smoke command reports a previously published snapshot before awaiting shutdown. The sequence and the reporting code support a snapshot-versus-recording boundary explanation. The exact publication that produced the displayed count was outside the recorded data.

## Financial mathematics with small examples

The numbers in this section are invented for hand calculation. Real-market results appear in a later section.

| Concept | Formula and worked example | Use and common mistake |
| --- | --- | --- |
| Prices and simple returns | `r_t = P_t/P_(t−1) − 1`. Prices 100, 110 and 99 return +10% and −10%. | Return units let you compare moves across price levels. Adding those two percentages would miss the loss. Use `simple_returns()`. |
| Compounding and log returns | `R = product(1+r_t) − 1`; `g_t = ln(P_t/P_(t−1))`. The same prices compound to −1%, and the two log returns sum to `ln(.99) ≈ −.01005`. | Use log returns for additive multi-period analysis and simple returns for percentage effects. A log return is approximately a simple return only for a small move. Use `cumulative_returns()` and `log_returns()`. |
| Arithmetic and geometric means | `mean(r) = sum(r)/n`; `geometric(r) = product(1+r)^(1/n) − 1`. The arithmetic mean is zero, and the geometric mean is about −0.501% per period. | Arithmetic mean describes an average observation. Geometric mean describes constant per-period compounded growth. Use both when discussing volatility drag. |
| Variance, volatility and downside | `s² = sum((r−mean)²)/(n−ddof)`. Values 1, 2, 3 have sample variance 1 and standard deviation 1 with `ddof=1`. Downside deviation at zero is `sqrt(mean(min(r,0)²))`. Returns −20% and +20% give about 14.14% downside deviation. | The standard deviation has return units. A sample estimate uses one fewer degree of freedom by default. An above-target observation contributes zero to downside deviation, while missing data are excluded. |
| Distributions and quantiles | Empirical percentiles locate fractions of the observations. For 1, 2, 3, 4, the interpolated median is 2.5. | Use a histogram and quantiles to inspect asymmetry and tails. A standard deviation alone cannot justify assuming normally distributed returns. Use `return_distribution()`. |
| Rolling and exponentially weighted statistics | A two-point rolling mean of 2 and 4 is 3. A recursive mean `m_t = alpha*x_t + (1−alpha)*m_(t−1)` with span 2 gives `alpha=2/3` and a second mean of 3.333. | Rolling statistics require a complete window and forget its oldest value at once. EW statistics weight recent values more heavily and use bias-corrected weighted standard deviation. Try both before interpreting a volatility change. |
| Z-score | `z = (P − rolling mean)/rolling sample standard deviation`. Prices 99, 100, 101 give a last z-score of +1 for a trailing window of three. | A large positive z-score describes relative price, and it can persist during a trend. A flat history has undefined z-score. The mean-reversion study uses the negative z-score as its feature. |
| Covariance and correlation | `cov = sum((x−xbar)(y−ybar))/(n−1)`; `r = cov/(s_x*s_y)`. For X = 1, 2, 3 and Y = 2, 4, 6, sample covariance is 2 and Pearson r is +1. Spearman uses ranks and averages ranks at ties. | Correlation is unitless and association alone cannot establish a causal relationship. Pairwise statistics use only complete pairs. A constant column has undefined correlation. |
| Autocorrelation | Correlate a series with its lag. For 1, −1, 1, −1 the lag-one correlation is −1. | Look for persistence or reversal and account for dependence in inference. Chart calculations pair values within contiguous segments. A large lag with few pairs gives unstable estimates. |
| Regression and effect size | `beta = cov(x,y)/var(x)`. X = 1, 2, 3 and Y = .01, .02, .03 yield a slope of .01 return units per X unit. | Slope answers how large an association is in original units. Pearson r answers how linear it is. Both can vary across regimes, so compare them in separate time blocks. |

Returns require positive prices. A missing return breaks a directly compounded path; choose a fresh baseline for another contiguous segment. Rolling analysis uses observed per-period returns, with missing windows kept unavailable. This milestone reports per-period statistics. Annualising would require an explicit sampling frequency and a defensible assumption about dependence. [Statistics implementation](../../research/statistics.py)

## Features, targets and practical interpretation

| Feature family | Definition and required data |
| --- | --- |
| Price | Lagged simple returns, trailing momentum `P_t/P_(t−w)−1`, moving-average distance `P_t/MA_w−1`, sample volatility and rolling price z-score require a contiguous price series. Candle range is high minus low. Volume change divides current executed volume by its previous value and subtracts one. |
| Executed flow | From individual classified trades, sum buys B and sells S, compute delta `B−S`, normalised delta `(B−S)/(B+S)`, aggressor buy ratio `B/(B+S)`, count per second and mean trade size. VWAP is `sum(price × quantity)/sum(quantity)`; OHLCV alone cannot recover it. CVD change uses newly committed signed executions since the previous eligible book decision. |
| Sampled book | Spread = ask minus bid, mid = their average, and spread bps = `10,000 × spread / mid`. Top-N imbalance is `(bid depth−ask depth)/(bid depth+ask depth)`. Microprice = `(ask × bid size + bid × ask size)/(bid size+ask size)`. Displayed depth adds resting quantities; its change is a difference across adjacent samples. Classifying intervening events would require a separate event stream. |

For a synthetic bid 98 with size 3 and ask 102 with size 1, the spread is 4 quote units, the mid is 100, top-1 imbalance is +0.50 and microprice is 101. The heavier bid gives more weight to the ask in the microprice calculation. If two units trade at 99 as an aggressive buy and a single unit trades at 102 as an aggressive sell, delta is +1, normalised delta is +1/3, and VWAP is 100. Zero trading activity in a covered window gives a zero count and delta. Ratios and VWAP remain unavailable with a zero denominator. [Feature implementation](../../research/features.py)

The target file for each horizon stores requested time, matched time, simple return, log return and price direction (−1, 0 or +1). On candles it uses the exact future close. On recorded books it uses the first later mid-price observation at or after the requested elapsed time, within tolerance. For example, a 1.0-second target at 12:00:00 can use 12:00:01.100 with a 0.25-second tolerance; 12:00:01.400 is too late. A stale sample, missing slot or interruption breaks the path. Targets are kept separate from the features. Labels crossing a split boundary are purged within that split. A five-day return from Monday and a five-day return from Tuesday share four daily moves, so an independent-observation test would overstate the amount of new information. [Target construction](../../research/targets.py)

## Statistical decisions and research validation

- **Hypotheses and p-values.** Write down the effect and sign you expect, then test the null of zero Pearson association with a two-sided statistic. A low p-value means the measured statistic would be unusual under that null and the test’s assumptions. Assigning a probability to the hypothesis itself requires a different framework.
- **Confidence intervals and effect sizes.** Resample blocks of paired feature and outcome observations. If the original r is .08 and the middle 95% of resampled correlations runs from −.10 to .19, the data allow effects in both directions under the method’s assumptions. Report r, slope and high-minus-low group means together. An effect can be economically small after fees, queueing, execution slippage and spread even if its p-value is small.
- **Serial dependence and overlap.** The moving-block bootstrap preserves adjacent observations inside each block and draws blocks only within continuous runs. It reports usable pair count, block length and number of draws. The block is at least one observation longer than the nominal overlapping label horizon. A configured longer block is often appropriate for persistent features. Results are approximate and assume dependence is sufficiently stable within the period. Test block-length sensitivity on development data. [Time-series confidence intervals](https://academic.oup.com/jrsssb/article/72/3/343/7076433)
- **Selection bias and multiplicity.** Searching 20 independent true-null hypotheses at a nominal 5% level raises the probability of at least one false positive to about 64%. Dependence changes that example, and the workflow uses a Holm adjustment within each phase across hypotheses with sufficient data. Record all attempted configurations separately; rerunning 20 different configurations and reporting one result is still selection.
- **Out-of-sample and walk-forward.** A 60/20/20 split uses the earlier data for research, the next block for validation and the latest block for final evaluation. Cutoffs for effects by quantile are learned from training only. Walk-forward expands the development training window and validates on a later block, outside the final test period. Fitting an all-sample mean, choosing a horizon after seeing the final result, or splitting overlapping rows at random can all leak information.
- **Non-stationarity.** Volatility, liquidity, market participants and venue rules can vary through time. Compare the sign and size of an estimate across periods and volatility regimes. Failure to detect an effect in one sample leaves open other datasets or specifications; it does not give evidence for the effect.
- **Tradability.** Suppose a feature’s favourable bin exceeds its comparison bin by 10 bps, with a quoted half-spread of 3 bps on entry and exit and fees of 4 bps each way. The illustrative spread and fees alone total 14 bps. An association in observed mid-prices cannot show whether a trade could have been filled, at what size, or at which mark.

## Measured BTC-USD studies

The daily Coinbase Exchange sample contains **2,160 observed UTC candles** from 2021-01-01 through 2026-11-30, with zero inferred missing daily slots. The close-time train/validation/test counts are 1,296 / 432 / 432. Outcome counts below exclude labels whose endpoints crossed the split boundary. Mean simple daily return was **0.077%** and daily sample standard deviation was **2.977%**. The configured training lookback was 20 observations, with up to 499 block-bootstrap draws and a 20-observation minimum block size. [Coinbase REST candle provenance](https://docs.cdp.coinbase.com/api-reference/exchange-api/rest-api/products/get-product-candles)

| Study | Horizon | Final pairs | Pearson r | 95% block interval |
| --- | ---: | ---: | ---: | --- |
| Momentum | 1 candle | 431 | +0.033 | −0.051 to +0.106 |
| Momentum | 5 candles | 427 | +0.087 | −0.083 to +0.194 |
| Momentum | 15 candles | 417 | +0.082 | −0.099 to +0.187 |
| Mean reversion | 1 candle | 431 | −0.053 | −0.156 to +0.067 |
| Mean reversion | 5 candles | 427 | −0.093 | −0.235 to +0.088 |
| Mean reversion | 15 candles | 417 | −0.133 | −0.287 to +0.121 |

All six final-test intervals contain zero, and each Holm-adjusted p-value is 1.000 in this run. In the 15-day momentum study, the train-defined high minus low group difference was about +422 bps in the held-out period, but the correlation estimate was imprecise. The binned difference is descriptive and has no separately estimated interval here.

Imbalance studies test whether bid-heavy books precede higher mid-prices across depth and horizon. Aggressive activity studies test whether classified delta or CVD changes relate to later mid-prices. Spread studies compare spread across trailing-volatility and executed-activity regimes. These three workflows ran on a 34-second live recording with 385 trades and 33 sampled books, including two stale startup samples. That recording verifies loading and alignment only. It is too short for meaningful effect estimates at the configured thresholds, particularly for 60-second targets. The additional ten-second headless collection verification wrote 213 normalized events, including 190 trades and nine sampled books, with zero recorded gaps.

## Reproduce or extend the studies

```powershell
$py = ".\.venv\Scripts\python.exe"

& $py -m research fetch-candles --product BTC-USD --interval 1d --start 2021-01-01T00:00:00Z --end 2026-12-01T00:00:00Z --output data/research/btc-usd-1d-20210101-20261201.csv
& $py -m research run --dataset data/research/btc-usd-1d-20210101-20261201.csv --kind candles --experiments A B --walk-folds 2 --output data/research/daily-study-01

& $py -m orderflow --symbol BTC-USD --collect 3600 --record btc-l2-hour-01 --warmup 0 --heat-depth 25 --record-max-mib 250
& $py -m research inspect data/orderflow/btc-l2-hour-01 --kind recording
& $py -m research run --dataset data/orderflow/btc-l2-hour-01 --kind recording --experiments C D E --depths 1 5 10 --horizons 1 5 10 60 --output data/research/l2-study-01
```

Capture runs for the requested duration, until the size limit, or until cancelled with Ctrl+C. It writes the same versioned recorder format as the workstation. Use separate capture names across sessions and use fresh report output directories. The runner loads inputs in memory, so choose bounded captures. Dataset hashes, actual date ranges, software versions, coverage, statistical results and charts appear in the report directory. Pass the saved `config.json` to `--config` with a fresh output path to reproduce a run. The CLI accepts `--config` with fields such as `dataset`, `kind`, `product`, `start`, `end`, `window`, `depths`, `horizons`, `tolerance_seconds`, `seed` and `output`. Date limits are inclusive at `start` and exclusive at `end` on the decision clock. Explicit CLI flags override JSON values.

### Practical exercises

1. Recompute the 100 → 110 → 99 example using simple, geometric and log returns. Change the middle price and explain why the compounded result stays fixed while the average simple return changes.
2. Export a separate copy of a small candle CSV with one row removed. Check `missing_before`, the first unavailable rolling value after the gap, and the absence of labels bridging the gap. Compare the feature file prefix before and after editing a later price.
3. Draw the orders for the 98/102 microprice example by hand. Change the best-bid size from 3 to 1 and recalculate microprice. Then inspect a live recording for how frequently that change coincides with a later mid move.
4. On development data, compare momentum with `--block 20` and `--block 40`. Compare intervals and count the overlap in 15-day labels. Write down which settings you would lock before opening a new final holdout.

## Recommended source-code reading order and interview preparation

1. Follow `load_dataset()` and `liquidity_at()` for identity, manifest reconciliation, local clock uncertainty and observation states. For **Trading Systems Engineer and HFT** interviews, explain why event time, receipt time, commit time and snapshot time are different. [Data loader](../../research/data.py)
2. Work through `simple_returns()`, `rolling_volatility()` and `z_scores()` using the hand examples. For **Quantitative Developer** interviews, explain degrees of freedom, missing windows, compounding and what a correlation coefficient can establish. [Statistics](../../research/statistics.py)
3. Read `build_features()`, `book_metrics()`, `forward_targets()` and `within_split()`. For all three roles, describe how a late trade and an as-of join can cause look-ahead leakage; show a test that would catch it. [Features](../../research/features.py) · [Targets](../../research/targets.py)
4. Read `moving_block_correlation()`, `run_experiments()` and `run_research()`. For **Quantitative Developer** interviews, explain overlapping labels, unstable regimes, reproducibility and why uncertainty widens when dependence is accounted for. [Inference](../../research/inference.py) · [Experiments](../../research/experiments.py) · [Workflow](../../research/workflow.py)

Milestone 6 can consume this milestone’s validated data and causal features as inputs to an event-driven backtest. A backtest will need a separate clock model, explicit order and fill rules, cash and position accounting, and transaction-cost assumptions. The research target files are for evaluation and must stay outside the simulated strategy’s decision inputs.
