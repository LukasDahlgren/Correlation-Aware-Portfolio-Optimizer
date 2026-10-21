# Correlation-Aware Portfolio Optimizer

A project to study how return correlations can help build diversified portfolios
and compare their risk against equal weighting on unseen data, after trading costs.

Python will handle data preparation, statistics, optimization, and reports. C++17
will simulate holdings, rebalancing, and transaction costs.

**Status:** the Python CLI supports Yahoo Finance downloads, help and version
output. Python APIs load verified snapshots, calculate daily returns and estimate
training-window correlations and covariance, solve constrained minimum-variance
portfolios, and generate calendar-aware rolling target schedules. The C++ CLI
supports help and version output; simulation is not implemented yet.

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
from portfolio_lab.data.preparation import calculate_returns, load_yahoo_snapshot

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
from portfolio_lab.research.statistics import estimate_statistics

training_returns = returns.loc[:"2024-01-31"]
statistics = estimate_statistics(training_returns)
print(statistics.correlation)
print(statistics.sample_covariance)
print(statistics.ledoit_wolf_covariance)
print(statistics.ledoit_wolf_condition_number)
```

This short example needs at least two return rows and nonconstant assets. The
rolling scheduler requires 252 training returns. Estimates preserve asset
order and daily units; missing or nonfinite values fail explicitly. Sample
covariance uses N−1, while Ledoit–Wolf shrinks the N-denominator empirical
covariance. See [docs/statistics.md](docs/statistics.md) for validation rules,
numerical tolerances and conditioning diagnostics.

## Optimize portfolio weights

Pass either daily covariance estimate to the pure Python optimizer:

```python
from portfolio_lab.research.optimization import minimum_variance

result = minimum_variance(statistics.ledoit_wolf_covariance, max_weight=0.6)
print(result.weights)
print(result.daily_variance)
print(result.solver_message)
print(result.budget_residual)
```

Weights are long-only and fully invested, with the supplied per-asset cap (default
`1.0`). The cap must be finite, in `(0, 1]`, and satisfy `asset_count * max_weight >= 1`.
The example's 60% cap is feasible for the two-asset download above. Solver failures
or invalid output raise `OptimizationError`; invalid inputs raise `ValueError`.
There is no fallback, clipping or renormalization. Singular covariance matrices
are accepted, but may have multiple optimal allocations. See
[docs/optimization.md](docs/optimization.md) for solver settings, diagnostics,
numerical tolerances and limitations. Run bundles and an optimization CLI command
remain planned.

## Generate rolling target schedules

Use a prepared return panel with at least 252 observations through the initial
valuation close and complete data through the evaluation end. The short download
example above needs a longer history for this step.

```python
from datetime import date
from portfolio_lab.research.walk_forward import generate_target_schedule

schedule = generate_target_schedule(
    returns,
    calendar="XNYS",
    valuation_start_session=date(2024, 1, 25),
    first_evaluation_session=date(2024, 1, 26),
    last_evaluation_session=date(2024, 5, 15),
    max_weight=0.6,
)
for signal in schedule.signals:
    print(signal.signal_session, signal.execution_session)
    print(signal.ledoit_wolf.weights)
    print(signal.sample.weights)
    print(signal.equal_weight)
```

The initial signal and subsequent exchange month ends each use the latest 252
returns available at that close. All three strategies execute at the next
exchange-session close, within the inclusive evaluation range. The initial
evaluation interval holds cash; new targets first earn the interval after
execution. No holdings, costs or performance are simulated. See
[docs/walk-forward.md](docs/walk-forward.md) for an offline example, diagnostics
and validation rules. This is a Python API; no scheduling CLI command exists yet.

## Development checks

```bash
uv run pytest
uv run ruff check .
uv run ruff format --check .
ctest --test-dir build --output-on-failure
```

## Repository layout

| Folder | Purpose |
|---|---|
| `src/portfolio_lab/` | Python package and CLI entry point |
| `src/portfolio_lab/commands/` | Python CLI command handlers |
| `src/portfolio_lab/data/` | Yahoo downloads, exchange calendars and snapshot preparation |
| `src/portfolio_lab/research/` | Training-window statistics, portfolio optimization and rolling schedules |
| `cpp/src/` | C++ sources; currently the CLI entry point only |
| `cpp/include/portfolio/` | Reserved for engine headers |
| `cpp/tests/` | Reserved for engine and accounting tests |
| `tests/unit/` | Focused Python module and CLI tests |
| `tests/integration/` | Offline provider-to-portfolio pipeline tests |
| `tests/fixtures/` | Reserved for shared synthetic or redistributable fixtures |
| `configs/` | Reserved for demo and research configurations |
| `contracts/` | Reserved for versioned Python–C++ file specifications |
| `notebooks/` | Reserved for exploration; reusable logic belongs in `src/` |
| `docs/` | Available API and methodology documentation |
| `data/` | Local market-data snapshots; ignored by Git |
| `runs/` | Generated run bundles and research outputs; ignored by Git |

Reserved folders contain guidance only, not implemented features. Git does not
retain empty directories, so create `data/` and `runs/` locally when needed.
`uv run pytest` discovers both Python test folders; run either folder explicitly
to check just that group.

See [PROJECT_PLAN.md](PROJECT_PLAN.md) for the methodology, data and accounting
contracts, and implementation milestones.
