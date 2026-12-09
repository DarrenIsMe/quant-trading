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
| Market data interfaces | Requests for HTTP, WebSockets for streaming |
| Automated testing | Pytest |
| Version control | Git and GitHub |
| Later engineering phases | Modern C++, compiler and profiling tools |

## Planned architecture

| Area | Responsibility |
| --- | --- |
| `market_data/` | Normalise market events and build the order book from snapshots and updates. |
| `data/` | Store local downloads and derived market datasets. Git tracks the directory placeholder. |
| Research | Explore datasets, test hypotheses, and document reproducible experiments. |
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

The repository has the initial directory structure, a verified set of pinned Python dependencies, a learning roadmap, and development guidelines. Market data code and the first automated tests are planned for Phase 1.

## Development roadmap

1. Market Data and Market Microstructure
2. Quantitative Research and Financial Mathematics
3. Backtesting Engine
4. Algorithmic Trading Strategies
5. Risk Management
6. Paper Trading and Execution
7. C++ and High-Frequency Trading Engineering

See [the roadmap](docs/ROADMAP.md) for exercises and completion criteria and [the development guidelines](AGENTS.md) for how we’ll work through each phase.
