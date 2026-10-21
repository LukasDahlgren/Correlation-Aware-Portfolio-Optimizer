# Frozen 30-security baseline comparison

Phase 3 is an exploratory development experiment, using the existing tests-only
Python accounting oracle. It does not add production replay or a C++ result.
The fixed universe is the Phase 2 pilot: 30 securities, including GOOG and GOOGL
as two Alphabet share classes (29 companies). Membership is never replaced after
observing later history or performance.

## Declared protocol

`configs/pilot-baselines-2024.json` is the reusable protocol template. Declaration
adds the verified pilot manifest hash, exact ordered IDs and UTC declaration time.
The local experiment is `runs/pilot-baselines-2024-v1/`; its protocol was saved
before acquiring 2024 daily observations. Training begins 2022-12-28, the initial
decision is 2023-12-29, and development evaluation covers all 252 XNYS sessions
from 2024-01-02 through 2024-12-31. The exclusive source end is 2025-01-01.
The reserved holdout is 2025-01-02 through 2025-12-31; its daily observations are
not requested. This is a retrospective current-directory demonstration with
accepted survivorship/selection bias, not historical membership evidence.

The three fixed strategies are monthly equal weight, Ledoit–Wolf minimum variance
and sample-covariance minimum variance. All use the same panel and dates,
252 trailing training returns, long-only fully invested targets and
`max_weight=1.0`. Each runs at zero and 10 basis points per side with USD100,000
initial capital. There is no cap tuning, subset selection or terminal liquidation.
The initial signal and subsequent exchange month-end signals execute at the next
session close; the first evaluation interval holds cash. Holdings drift between
trades, cash earns zero and transaction costs are self-financing, including entry.
Adjusted returns already include dividends; no separate dividend cashflows occur.

## Run the stages

Run as a module from the repository root so the experiment can import the
independent accounting oracle in `tests/reference_replay.py`:

```bash
uv run python -m examples.run_pilot_baselines --stage declare \
  --pilot runs/pilot-market-2023-12-29-v1/pilot \
  --run runs/pilot-baselines-2024-v1
uv run python -m examples.run_pilot_baselines --stage acquire \
  --run runs/pilot-baselines-2024-v1 --cache data/pilot-baselines-2024-v1
uv run python -m examples.run_pilot_baselines --stage run \
  --run runs/pilot-baselines-2024-v1 --cache data/pilot-baselines-2024-v1
uv run python -m examples.run_pilot_baselines --stage verify \
  --run runs/pilot-baselines-2024-v1 --cache data/pilot-baselines-2024-v1
```

Use new paths for a new experiment. Declaration and results refuse existing
outputs. Only acquisition accesses the network: at most 30 sequential raw Yahoo
chart requests, spaced by at least 0.25 seconds, with a 30-second timeout and
20 MiB cap per response. There are no automatic retries, fallback symbols or
providers. Interrupted acquisition may reuse retained responses; a completed
failed acquisition remains failed and audited. Missing later history fails the
whole experiment without replacement. HTTP bodies, timestamps, headers, identity
and SHA-256 evidence stay in ignored `data/`.

A consistent new training/evaluation adjusted-close panel is acquired for the
frozen IDs. Yahoo may revise historical adjustments; this does not trigger
reselection or overwrite the Phase 2 inputs. Current quote metadata can appear
in historical responses; it is retained but ignored. The original Phase 2
activity ranking is not recalculated from this new panel. Complete requested
sessions and positive finite USD adjusted prices are mandatory; no gap filling
or separately added dividends are permitted.

## Outputs and verification

`results/` contains the complete price/return panel including training,
frozen-membership evaluation audit, six version-1 bundles, all equity/holdings/
trade ledgers, `report.md`, `comparison.csv`, `summary.json`, source/code hashes and a result
manifest. Bundle provenance includes the saved protocol, reserved holdout and
current-list bias. The software inventory includes uncommitted package sources,
the experiment script, accounting oracle and lockfile, plus Git revision/dirty
state. Local source datasets and generated runs remain excluded from Git.

Verification checks source/result/code hashes, reparses all original responses,
regenerates chronological targets and replays the six bundles. It requires the
saved ledgers to match exactly after lossless CSV loading and metrics to reproduce.
It saves `verification.json` outside the immutable result manifest. An interrupted
or failed run records `failure.json` and has no successful result manifest.

Primary descriptive metrics are annualized volatility and maximum drawdown.
Secondary metrics are net/annualized growth, fees, gross turnover and concentration:

- Volatility: sample standard deviation of daily net returns times sqrt(252).
- Growth: final equity / initial capital minus one; annualization uses 252/N.
- Drawdown: minimum equity/running-maximum minus one, including initial capital.
- Turnover: sum of gross purchases plus sales / pre-trade equity, without halving,
  including entry. Fees are currency amounts, not this dimensionless turnover.
- Concentration: maximum realized security and issuer weights, average HHI
  (sum of squared security weights, with cash as a separate exposure), and minimum
  1/HHI. GOOG/GOOGL are combined only for issuer concentration. Other known issuer
  groupings would need explicit evidence before extending this fixed universe.

These measurements describe one development period. They do not demonstrate a
successful strategy, remove current-list bias or justify choosing caps, stock
sets or universe sizes from favorable results. Production claims still require
C++ ledger parity and validated output handling.

## Verified market checkpoint (2026-10-21)

All six comparisons cover the same 252 evaluation sessions and 12 signals.
The 10 bps/side results are:

| Strategy | Net growth | Annualized volatility | Maximum drawdown | Fees USD | Gross turnover | Max security weight |
|---|---:|---:|---:|---:|---:|---:|
| Equal weight | 37.85% | 16.76% | -12.26% | 189.73 | 1.754 | 5.48% |
| Ledoit–Wolf minimum variance | 18.11% | 8.99% | -5.54% | 318.35 | 2.979 | 22.29% |
| Sample minimum variance | 17.00% | 8.92% | -4.88% | 356.57 | 3.337 | 26.31% |

At zero cost, net growth is 38.10%, 18.46% and 17.39%, respectively. The results
show lower realized volatility and shallower drawdowns for minimum variance,
accompanied by lower growth, greater concentration and higher gross turnover.
They do not establish that a method will remain superior under another universe
or period. No rules or settings were changed in response to the results.

The local report is `runs/pilot-baselines-2024-v1/results/report.md`, with
`comparison.csv`, `summary.json`, `sources.json` and `result-manifest.json` in the
same directory. The top-level `verification.json` confirms raw-source parsing,
regenerated targets and six reproduced ledger/metric outputs. All 511 offline
Python tests, Ruff lint/format and diff checks pass. No dependencies or C++ code
changed; C++ checks were not rerun.

The first output is retained in `initial-results-before-verifier-fix/`, alongside
`verification-implementation-note.json`. A CSV verifier correction restored
declared numeric/date dtypes (float zero costs and nanosecond session labels)
before exact comparison. The same protocol, retained raw prices and economic
settings were rerun with the corrected verifier; all six metric rows are exactly
unchanged. Neither acquisition nor performance rules were altered.

Next is Phase 4's historical-data requirements and source-feasibility gate:
as-of membership, permanent identities/symbol changes, listings/suspensions,
exits and delisting/terminal-return treatment. Current pilot baselines remain
fixed; production C++ parity is a separate engineering task.
