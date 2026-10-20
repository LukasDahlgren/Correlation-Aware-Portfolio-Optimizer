# Correlation-Aware Portfolio Optimizer

A project to study how return correlations can help build diversified portfolios
and compare their risk against equal weighting on unseen data, after trading costs.

Python will handle data preparation, statistics, optimization, and reports. C++17
will simulate holdings, rebalancing, and transaction costs.

**Status:** the Python CLI supports Yahoo Finance downloads, help and version
output. Python APIs load verified snapshots, calculate daily returns and estimate
training-window correlations and covariance. The C++ CLI supports help and
version output; portfolio optimization and simulation are not implemented yet.

## Getting started

Requirements: uv, Python 3.13, CMake 3.20+, and a C++17 compiler.

```bash
uv sync --locked
uv run portfolio-lab --help

cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build
./build/portfolio_sim --help
```

## Download market data

Yahoo Finance access is installed through `yfinance`; no API key is needed.

```bash
uv run portfolio-lab download \
  --tickers AAPL MSFT \
  --start 2024-01-01 --end 2024-02-01 \
  --currency USD --calendar XNYS
```

The end date is exclusive. Each download saves a new snapshot under `data/yahoo/`
with provider history, adjusted closing prices, metadata and checksums. Missing
sessions or invalid prices fail explicitly. Survivorship bias is accepted during
development and recorded in the snapshot.

See [docs/market-data.md](docs/market-data.md) for options and data conventions.

## Calculate daily returns

In Python (`uv run python`), load a completed snapshot and calculate returns:

```python
from pathlib import Path
from portfolio_lab.preparation import calculate_returns, load_yahoo_snapshot

snapshot = load_yahoo_snapshot(Path("data/yahoo/my-snapshot"))
returns = calculate_returns(snapshot.prices, calendar=snapshot.metadata["calendar"])
print(returns.head())
```

Replace the path with the directory printed by your download. The loader checks
metadata, all source-file checksums and the complete requested trading calendar.
Returns are decimals: `0.02` means 2%. The first price establishes the initial
valuation, so N price sessions produce N − 1 return rows.

## Estimate training-window statistics

Using the prepared `returns` table above, explicitly select observations available
at a signal close:

```python
from portfolio_lab.statistics import estimate_statistics

training_returns = returns.loc[:"2024-01-31"]
statistics = estimate_statistics(training_returns)
print(statistics.correlation)
print(statistics.sample_covariance)
print(statistics.ledoit_wolf_covariance)
print(statistics.ledoit_wolf_condition_number)
```

This short example needs at least two return rows and nonconstant assets. The
planned strategy will require 252 training returns. Estimates preserve asset
order and daily units; missing or nonfinite values fail explicitly. Sample
covariance uses N−1, while Ledoit–Wolf shrinks the N-denominator empirical
covariance. See [docs/statistics.md](docs/statistics.md) for validation rules,
numerical tolerances and conditioning diagnostics. Window scheduling and
optimization are not implemented yet.

## Development checks

```bash
uv run pytest
uv run ruff check .
uv run ruff format --check .
ctest --test-dir build --output-on-failure
```

Python code is in `src/portfolio_lab/`, C++ code in `cpp/`, and Python tests in
`tests/`. Keep local data in `data/` and generated runs in `runs/`; both are
ignored by Git.

See [PROJECT_PLAN.md](PROJECT_PLAN.md) for the methodology, data and accounting
contracts, and implementation milestones.
