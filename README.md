# Correlation-Aware Portfolio Optimizer

A project to study how return correlations can help build diversified portfolios
and compare their risk against equal weighting on unseen data, after trading costs.

Python will handle data preparation, statistics, optimization, and reports. C++17
will simulate holdings, rebalancing, and transaction costs.

**Status:** the Python CLI supports Yahoo Finance downloads, validated C++ replay
and guarded offline experiments, plus help and version output. Python APIs load verified snapshots, calculate daily returns and estimate
training-window correlations and covariance, solve constrained minimum-variance
portfolios, generate calendar-aware rolling target schedules, and save/load
validated version-1 run bundles. Nasdaq Trader directory APIs discover current
listings and save/load verified raw and normalized snapshots. Eligibility APIs
validate explicit classifications and training/activity data, rank candidates,
and save/load frozen pilot audits. A tiny fixture
documents hand-worked accounting.
A tests-only Python reference replays bundles against hand-calculated accounting.
C++ now replays validated schedules with holdings drift, delayed execution and
self-financing costs. Python invokes it and verifies complete output ledgers.

Expansion Phases 1 and 2 are complete: discovery/screening APIs, an offline
synthetic demonstration and a frozen 30-stock market pilot are verified. The market
pilot uses a current directory and 2023 training history, with accepted
survivorship/selection bias. Phase 3 now compares the fixed pilot’s three
baselines over 2024 at zero and 10 bps per side using the Python accounting
reference. Historical eligibility mechanics, bounded subset selection and frozen
evaluation safeguards are now verified on synthetic inputs. Real historical
source coverage and final reserved-data evaluation
remain pending. See [UNIVERSE_EXPANSION_PLAN.md](UNIVERSE_EXPANSION_PLAN.md)
and [PROJECT_PLAN.md](PROJECT_PLAN.md).

## Getting started

Requirements: uv, Python 3.13, CMake 3.20+, and a C++17 compiler.

```bash
uv sync --locked
uv run portfolio-lab --help

cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build
./build/portfolio_sim --help
```

## Discover current market listings

Use the Python API to download both Nasdaq Trader directory files into a new
local snapshot, then verify it offline:

```python
from pathlib import Path
from portfolio_lab.data.discovery import download_nasdaq_snapshot, load_nasdaq_snapshot

path = download_nasdaq_snapshot(Path("data/nasdaq/my-snapshot"))
snapshot = load_nasdaq_snapshot(path)
print(len(snapshot.records))
```

Records preserve source identifiers, exchange/ETF/test evidence and unknown
classifications. This discovers current listings; it does not establish ordinary
shares, historical membership or provider mappings. No prices are downloaded.
See [docs/market-discovery.md](docs/market-discovery.md) for the snapshot contract,
access conditions and verified real-source check. There is no discovery CLI.

## Screen and freeze a pilot

Run the complete invented demonstration offline:

```bash
uv run python examples/prepare_pilot_demo.py --output data/pilot-demo
```

It audits 40 synthetic listings and selects 30 by trailing activity. The Python
APIs require explicit common-stock classification and provider mapping evidence,
253 consecutive training prices and 60 activity sessions. They retain exclusions,
fetch failures, source hashes and deterministic ranks. Failed acquisitions prevent
freezing a pilot; missing later evaluation data fails without replacement.
See [docs/pilot-selection.md](docs/pilot-selection.md) for the APIs and contracts.
The synthetic example makes no investment claim. A separate staged market
acquisition adapter verifies classification, provider identities and compatible
Yahoo Close/Volume units. See [market pilot acquisition](docs/market-pilot-acquisition.md)
for the verified 2023-12-29 pilot, source limitations and reproduction commands.
Phase 2 did not request evaluation data; Phase 3 subsequently acquired 2024
under a separate protocol. Reserved 2025 daily observations remain unused.
Phase 3 development keeps the same frozen 30 securities (29 companies, including
both Alphabet share classes). Larger universes will be separate experiments;
30 has not been established as an optimal portfolio size.

## Compare the frozen pilot baselines

The staged experiment declares a protocol before acquisition, compares equal
weighting and Ledoit–Wolf/sample minimum variance, and verifies complete ledgers:

```bash
uv run python -m examples.run_pilot_baselines --help
```

See [docs/pilot-baselines.md](docs/pilot-baselines.md) for all four stages,
the verified 2024 comparison, metric definitions and limitations. The same 30
securities run over 252 evaluation sessions and 12 signals with no subset/cap
search. Minimum variance had lower realized risk, lower growth and greater
concentration than equal weighting in this biased development year. These are
exploratory reference results. The C++ replay implementation is now independently
verified on offline fixtures; this change does not rerun or tune market results.

## Historical eligibility, stock sets and evaluation safeguards

The implementation foundations can now be tested together on synthetic data:

- [Historical eligibility](docs/historical-eligibility.md): stable IDs, as-of
  membership/listing/symbol/tradability evidence and held-position safety guards.
- [Stock-set selection](docs/stock-selection.md) and
  [monthly schedules](docs/selection-schedules.md): explicit K/budget, deterministic
  training-only correlation selection, selected-only minimum variance and complete
  zero-expanded targets replayed through C++.
- [Frozen evaluation](docs/frozen-evaluation.md): retained procedure/code hashes,
  declared metrics/settings, disjoint development bounds and a single whole-period
  holdout claim. No actual reserved 2025 observations were opened.

```bash
uv run pytest tests/unit/test_eligibility.py tests/unit/test_selection.py \
  tests/integration/test_selection_schedule.py \
  tests/integration/test_frozen_evaluation.py
```

Real historical source coverage and final evaluation remain research gates.
The [source assessment](docs/historical-source-feasibility.md) records the
requirements for a real historical-data adapter and the reviewed source limits.
Version 1 still requires complete fixed panels and returns greater than -100%;
these guards reject unsupported cases rather than fabricating returns or exits.
The frozen real 30-security pilot and its prior results remain unchanged.

Explicit listing/suspension/terminal accounting is now available separately as
[lifecycle replay v2](docs/lifecycle-replay.md). It handles null prelisting
history, source-supported suspension marks, net cash payouts, total losses and
absorbing bankruptcy through C++ with four reconciled ledgers. Run its invented
example with `examples/prepare_lifecycle_demo.py` and the normal `replay` command.
Lifecycle-aware training/selection and guarded experiment integration are also
implemented: [run the complete synthetic example](docs/lifecycle-experiments.md).
It audits IPO history availability, monthly subsets/baselines, explicit payouts,
all strategy/cost results and single-claim final-period safeguards. Original v1
requests and their complete-panel guards remain supported.

Matched dynamic-eligibility comparisons are also implemented: freeze subset
selection, equal weighting over all eligible securities, and full-eligible
Ledoit–Wolf minimum variance together. The command requires every strategy ×
cost run to pass source, audit, native accounting and held-position checks.
To prepare the four-security synthetic comparison, add `--matched-baselines` to
the demo helper below and use new input/output directories. See
[matched comparisons](docs/experiments.md#matched-strategy-comparison).

## Run a guarded offline experiment

With the native engine built, prepare invented inputs once and run the complete
pipeline through one command:

```bash
uv run python examples/prepare_experiment_demo.py \
  --engine build/portfolio_sim --output data/experiment-command-demo-v2
uv run portfolio-lab experiment \
  --config data/experiment-command-demo-v2/experiment.json \
  --engine build/portfolio_sim --output runs/experiment-command-demo-v2
```

The frozen procedure supplies K, method, budget, cap and the complete cost matrix.
The command gates dates before reading returns, validates code/source/engine
identity, retains/regenerates selection audits, runs C++ and requires accounting
and entering-held-position safety before publishing a summary. Failed or partial
matrices remain failed. This fixture uses invented 2024 observations; actual
reserved 2025 data is untouched. Existing destinations are never overwritten.
See [docs/experiments.md](docs/experiments.md) for input formats, saved-result
verification and the explicit complete-panel/historical-source limits.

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
numerical tolerances and limitations. An optimization CLI command remains planned.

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

## Save simulation inputs

`portfolio_lab.run_bundle.write_run_bundle` saves a selected strategy's evaluation
returns, targets, signal diagnostics and declared source/software/holdout records
to a new directory. `load_run_bundle` validates hashes, complete calendars, weights
and independently derived next-session executions. Existing runs are never
overwritten. See [docs/run-bundles.md](docs/run-bundles.md) for an offline example
and [contracts/run-bundle-v1.md](contracts/run-bundle-v1.md) for the exact format.

The [tiny accounting fixture](tests/fixtures/tiny_accounting/README.md) contains
hand-calculated expected costs, holdings and trades. The independent Python
reference replay verifies these ledgers, delayed execution, drift and
self-financing costs. See [docs/reference-replay.md](docs/reference-replay.md)
for the tests-only API and numerical policy. C++ ledgers now match this independent
reference and hand calculations; broader development comparisons above remain
recorded Python-reference experiments.

## Run an offline C++ backtest

Build with the Getting started commands, then run the hand-calculated fixture:

```bash
uv run portfolio-lab replay \
  --bundle tests/fixtures/tiny_accounting/input \
  --engine build/portfolio_sim \
  --output runs/cpp-tiny-accounting-v2
```

Use a new output directory. Python validates and snapshots the full bundle,
C++ owns the numerical replay, and Python reconciles every output ledger.
Missing/invalid inputs, timeouts, failed status and incomplete outputs fail
without simulation fallback. See [docs/cpp-replay.md](docs/cpp-replay.md) for the
API, contracts, test coverage and sanitizer workflow. No new market evaluation
or holdout use is needed to test the engine.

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
| `src/portfolio_lab/run_bundle.py` | Versioned run input writing, loading and validation |
| `src/portfolio_lab/replay.py` | C++ invocation, result loading and ledger reconciliation |
| `src/portfolio_lab/experiment.py` | Frozen offline selection/cost matrix orchestration and verified summaries |
| `cpp/src/` | Numerical replay library, native file adapter and CLI |
| `cpp/include/portfolio/` | Typed replay inputs, ledgers and API |
| `cpp/tests/` | Pure C++ accounting and validation tests |
| `tests/unit/` | Focused Python module and CLI tests |
| `tests/integration/` | Offline provider-to-portfolio pipeline tests |
| `tests/reference_replay.py`, `tests/test_reference_replay.py` | Independent accounting oracle and ledger/timing checks |
| `tests/fixtures/` | Shared synthetic accounting inputs and expected ledgers |
| `configs/` | Declared experiment configurations |
| `contracts/` | Versioned Python–C++ input file specification |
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
