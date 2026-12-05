# Listing, suspension and terminal accounting

Native lifecycle replay v2 implements explicit realized accounting events while
preserving the existing v1 engine/interface. Python validates source bundles and
reconciles results; C++ carries holdings/cash, executes delayed targets and solves
fees. An independent tests-only Python oracle checks complete ledgers.

## Run the invented example

```bash
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build
uv run python examples/prepare_lifecycle_demo.py --output data/lifecycle-demo
uv run portfolio-lab replay --bundle data/lifecycle-demo \
  --engine build/portfolio_sim --output runs/lifecycle-demo
```

Both destinations must be new. The same replay command recognizes the bundle
kind and dispatches the corresponding strict loader; it does not reinterpret a
v1 panel as lifecycle data. The example uses invented January 2024 observations.
No market download, real pilot change, evaluation freeze or holdout claim occurs.
Pass `--cost-bps 10` to the helper in a separate directory for fee-bearing replay.

At zero costs, the example has the following hand-calculated sequence:

| Session | Event | Resulting equity |
|---|---|---:|
| January 3 | Deploy OLD500 and STABLE500; IPO remains prelisting | 1000 |
| January 4 | OLD suspended but explicitly marked +10%; STABLE -10%; IPO first close | 1000 |
| January 5 | OLD550 settles at factor0.4, paying220; allocate335 each to IPO/STABLE | 670 |
| January 8 | IPO earns +10%, becoming368.5; STABLE stays335 | 703.5 |
| January 9 | IPO settles at factor0, losing368.5; keep STABLE335 | 335 |

IPO has null returns before and on its first listing close, rather than invented
zeros. Its first positive target is signalled after that close, executing the
next session. Settlement replaces the entire final interval with a net cash
payout factor; an ordinary return or dividend is not added again. Settlement
does not count as a trade, incurs no trading fee, and is recorded even when
entering exposure is zero. Residual payouts stay in cash until an explicit target
executes; there is no forced reinvestment or final liquidation.

## Input and evidence

The full [version-2 contract](../contracts/lifecycle-replay-v2.md) defines exact
manifest/payload fields, transitions, numerical policy and native ledgers.
`observations.json` records each asset/session state, nullable total return,
nullable settlement factor and source reference. Stable asset IDs retain their
identity; symbol strings are not keys for merging returns.

Allowed states are prelisting, active, suspended and permanently settled.
Suspension is a trading restriction, not a missing-value policy: held positions
require an explicit source-supported mark every interval. No zero return or
stale mark is assumed. A full target that would trade a suspended holding fails
the whole replay. There are no partial fills, silently skipped rebalances or
replacement assets. Positive targets require an active signal close and, when
funded, an active execution close. A settled ID cannot reappear as active.

Unknown terminal outcomes, return/settlement double counting, repeated payouts,
missing cells, unsupported transitions, invalid targets and nonfinite amounts
fail explicitly. A payout factor is the final net cash value divided by entering
exposure, including the final interval. A factor0 is a loss of that exposure;
a positive factor can represent partial recovery or a gain. Real settlement fees
must already be included in that net factor. Delayed receivables, uncertain
recoveries, in-kind conversions and other actions need additional contracts.

`synthetic_data` and description/source references are mandatory declarations,
not provider authentication or proof of historical completeness. The API accepts
explicit caller targets; it cannot establish that those targets used only past
data. Historical eligibility/selection remain separate research responsibilities.

## Bankruptcy and numerical cash

The manifest explicitly requires `absorbing_zero_cancel_targets`. A true total
portfolio loss gives exact zero equity, exposures and cash. Its session return
is -1; later zero-equity session returns are 0 by convention. Due targets produce
zero rows marked `bankrupt_cancelled`. No new capital, fee or artificial restart
is introduced. Observations and scheduled vectors must still be structurally
valid; cancellation bypasses execution tradability checks, not input validation.

V2 represents funded post-rebalance cash by the explicit target-budget residual,
independently checking actual trades/fees/cashflows. Thus a unit target budget
does not leave artificial capital from fee-root rounding. An actual budget
residual within the declared weight tolerance remains cash; it is never erased
to manufacture bankruptcy. Only the budget-cash/cashflow comparison adds the
documented equity-scaled root allowance. V1 keeps its original residual-cash
convention and output headers.

## Python APIs and saved output

`write_lifecycle_bundle(directory, *, manifest, observations, targets)` validates
all inputs before creating a new directory. Supply every manifest field except
the checksums/configuration digest, which it computes. Targets are a labelled
DataFrame in full asset order; dates use a timezone-free DatetimeIndex. See the
demo helper for a complete declaration. `load_lifecycle_bundle` verifies exact
saved bytes, shapes, nullability/transitions, calendar and target timing.

```python
from pathlib import Path
from portfolio_lab.lifecycle import run_lifecycle_cpp, load_lifecycle_result

result = run_lifecycle_cpp(
    Path("data/lifecycle-demo"),
    executable=Path("build/portfolio_sim"),
    output=Path("runs/lifecycle-demo-api"),
)
verified = load_lifecycle_result(result.directory)
print(verified.settlements)
```

Output retains the complete bundle snapshot, native request and exact inputs,
invocation/build identities, stdout/stderr and four ledgers: equity, holdings,
trades and settlements. V2 trades add execution status; settlements retain source
references. Python checks all identities, row order/counts and every accounting
transition without solving another production fee root. Failed/incomplete runs
stay failed; saved loading never reruns the engine. Existing directories are
refused and success is written only after complete accounting/output checks.

## Research integration

The normal `experiment` command now also supports explicit lifecycle history
through its schema-2 request and schema-3 frozen policy. It audits 252-return
history eligibility, generates monthly subset/baseline schedules and verifies
all research sources, native ledgers and held-position rules. See
[lifecycle experiments](lifecycle-experiments.md) for the complete synthetic
example. Original schema-1 requests keep their complete fixed v1 panels.

Do not fill prelisting data or route real reserved observations through low-level
replay to bypass phase safeguards. Real historical-source feasibility, unsupported
corporate-action types and actual final evaluation remain separate gates.

## Verification

```bash
uv run pytest tests/unit/test_lifecycle.py tests/test_lifecycle_reference.py \
  tests/integration/test_lifecycle_replay.py
ctest --test-dir build --output-on-failure
```

Tests cover hand calculations, complete native/oracle parity, listing delays,
suspension marks/blocked sales, positive/zero/unheld settlements, bankruptcy at
multiple capital/fee scales, explicit budget cash, Unicode/CSV identity, malformed
raw native inputs and rehashed ledger tampering. Tests run offline with synthetic
data and do not acquire a real historical dataset or open the reserved holdout.
