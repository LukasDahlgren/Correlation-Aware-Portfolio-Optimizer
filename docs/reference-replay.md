# Independent Python reference replay

`tests/reference_replay.py` is a deliberately small accounting oracle for testing
the C++ engine. It shares the version-1 input reader, but no simulation
logic with that engine. It is not part of the installed `portfolio_lab` package
and does not add a production replay command.

From the repository root, run this with `uv run python`:

```python
from pathlib import Path

from tests.reference_replay import replay_bundle

result = replay_bundle(Path("tests/fixtures/tiny_accounting/input"))
print(result.initial_session, result.initial_capital)
print(result.equity)
print(result.holdings)
print(result.trades)
```

`replay_bundle(directory: Path) -> ReferenceReplay` loads and validates a saved
bundle, then returns three pandas tables. The initial valuation session and
capital are separate fields, so the first daily return includes deployment fees.
Columns and ordering match the hand-calculated fixture's `expected/` CSVs:

| Table | Columns |
|---|---|
| `equity` | `session`, `equity_before_trades`, `costs`, `equity_after_trades`, `net_daily_return`, `gross_traded_notional`, `cash` |
| `holdings` | `session`, `asset_id`, `exposure`, `weight` |
| `trades` | `signal_session`, `execution_session`, `asset_id`, `pre_exposure`, `post_exposure`, `signed_traded_notional`, `allocated_cost` |

Dates are pandas timestamps. Sessions are chronological; assets retain manifest
order. Every asset has a holdings row each day and a trade row at every scheduled
execution, including zero exposures and zero trades. No trade rows are added on
other days. The reference returns tables in memory; it writes no files or engine
status, and leaves bundle files unchanged.

## Event order and costs

All initial capital is cash. For each session, apply close-to-close total returns
to existing exposures, record pre-trade equity, execute targets due at that close,
deduct fees and carry the resulting holdings and cash forward. Cash earns zero.
New holdings first earn returns in the following interval. There is no daily
weight reset, capital reset at month ends, or terminal liquidation.

With current exposures `h`, target weights `w`, pre-trade equity `E`, and per-side
cost rate `c = cost_bps_per_side / 10000`, solve:

```text
z + c * sum(abs(w_i * z - h_i / E)) - 1 = 0
E_solved = E * z
post_exposure_i = w_i * E_solved
trade_i = post_exposure_i - h_i
cost_i = c * abs(trade_i)
E_after = E - sum(cost_i)
cash_after = cash_before - sum(trade_i) - sum(cost_i)
```

SciPy's bracketed Brent solver searches `z` in `[0, 1]`, equivalent to searching
post-trade equity in `[0, E]`. Normalizing removes currency scale from the root
problem. Both absolute and relative root tolerances are `1e-14` in dimensionless
units; the solver uses its default 100-iteration limit. Fees apply to purchases
plus sales without halving, including entry. The reference recomputes actual
fees and equity from trades and checks the root solution against them.

## Numerical policy and errors

Currency reconciliation uses:

```text
abs(actual - expected) <= 1e-8 + 1e-10 * max(abs(actual), abs(expected))
```

Version 1 accepts target bounds and budget residuals up to absolute `1e-8`.
Those weights are preserved without clipping or renormalizing. Any resulting
cash residual is carried explicitly, including a tiny negative balance when
weights sum slightly above one. Negative exposures and cash are permitted only
within `1e-8 currency units + 1e-8 * current equity`; this balance allowance does
not relax the stricter accounting equalities. If a negative rounding exposure
later grows beyond that allowance, replay fails. Post-trade realized weights
must match the supplied targets within absolute `1e-8`. Market moves may push
later weights above the target cap without triggering a trade.

The reader raises `ValueError` for invalid bundles. Accounting failures raise
`ReplayError` naming the session: nonfinite state, nonpositive equity, material
negative balances, an unbracketed/failed fee solve, or failed reconciliation.
Extreme inputs can overflow or lose sufficient precision to fail these checks;
no repaired state or partial result is returned.

## Verification and next step

Run `uv run pytest tests/test_reference_replay.py`. Tests compare every field of
all three ledgers with the hand-calculated fixture and cover entry delay, zero
returns, zero costs, drift, no-trade rebalances, changing stock sets and zero
targets, accepted rounding residuals, currency scales, high costs, invalid state,
determinism, unchanged inputs and isolation from future returns. Seeded examples
exercise 1, 5 and 20 assets. All three scheduled strategies are also exported,
loaded and replayed continuously over 46 sessions and four signals with five
synthetic assets.

C++ replay now matches the hand-calculated fixture and this independent oracle
on synthetic multiasset cases and all scheduled strategies. See
[the native replay guide](cpp-replay.md) for output validation and sanitizer checks.
The reference remains tests-only; production Python never falls back to it when
C++ fails. These accounting tests do not establish a successful strategy.

## Broader development experiment

Phase 3's [fixed-pilot baseline comparison](pilot-baselines.md) now uses this
oracle explicitly from an experiment script, preserving its tests-only status.
Six matched 2024 runs over 30 securities retain and reproduce every ledger field,
with source/configuration/code hashes. The result is exploratory evidence with
current-directory bias. The later C++ implementation is verified separately on
offline fixtures without rerunning or tuning these market experiments.
