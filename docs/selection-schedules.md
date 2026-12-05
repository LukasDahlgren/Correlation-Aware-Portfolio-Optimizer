# Historical eligibility and changing subset schedules

`portfolio_lab.research.selection_schedule` connects historical eligibility and
bounded stock selection to the existing C++ accounting engine. This is offline
implementation groundwork, verified on invented complete return panels. It does
not establish historical eligibility for the real 30-security pilot or justify a
stock-selection performance claim. No market acquisition or reserved daily data
is needed.

`generate_selection_schedule(returns, *, ledger, calendar,
valuation_start_session, first_evaluation_session, last_evaluation_session,
subset_size, candidate_score_budget, max_weight=1.0, strategy="subset")` returns a
`SelectionSchedule`. Dates are Python dates; the panel uses canonical stable
security IDs and timezone-free XNYS session labels. The initial decision is at
the valuation close. Later decisions occur at actual exchange month ends; a
truncated input month is never mistaken for month end. Execution is at the next
session close, followed by the first earned stock-return interval.

Every decision queries `EligibilityLedger` with its decision and execution dates,
using only evidence known by the decision. It fits exactly the latest 252 daily
returns through that decision and calls the declared
`greedy_mean_absolute_pearson_v1` selector. Subset size, score budget and weight
cap are fixed inputs. An insufficient budget, unavailable candidates, missing
history or failed estimator/optimizer stops the schedule; there is no fallback
portfolio. Targets contain every fixed-panel asset, with explicit zero weights
for unselected assets. Membership removal changes later targets and permits
ordinary sales; it does not remove existing holdings or historical returns.

For matched baselines, pass `strategy="equal_weight"` or
`strategy="full_min_variance"`, `subset_size=None` and
`candidate_score_budget=0`. Each baseline uses all decision-known eligible
securities, with the same dates, latest 252 returns, cap and canonical full-panel
asset order. Equal weighting assigns 1/N, retaining no invented covariance,
optimizer or search scores. Full minimum variance retains its all-eligible
Ledoit–Wolf fit and optimizer diagnostics. Neither baseline applies the subset's
K. Unsupported strategies or noncanonical baseline K/budget inputs fail.
Audited bundle regeneration and entering-held-position safety apply equally to
these schedules; [the experiment command](experiments.md) compares them only
when the complete strategy matrix was explicitly frozen beforehand.

## Export and native replay

```python
from pathlib import Path
from portfolio_lab.replay import run_cpp
from portfolio_lab.research.selection_schedule import (
    validate_selection_bundle,
    validate_selection_replay,
    write_selection_bundle,
)

# schedule, returns and RunSettings are explicitly supplied by the caller.
source = Path("runs/my-synthetic-selection/input")
write_selection_bundle(schedule, returns, source, settings=settings)
validate_selection_bundle(source)
result = run_cpp(
    source,
    executable=Path("build/portfolio_sim"),
    output=Path("runs/my-synthetic-selection/replay"),
)
validate_selection_replay(schedule, result)
```

The writer reproduces every selection from the supplied panel and ledger before
creating the destination. Existing paths are refused. Caller-supplied
`RunSettings` retain the experiment phase, holdout boundaries and software/source
identity. Selection method, subset size, candidate-score budget and training count
are recorded under `provenance.metadata.selection`.

The exported bundle uses the unchanged version-1 **fixed** strategy: explicit
full-universe vectors and null estimator diagnostics. A covariance fitted on a
selected subset is not presented as a full-universe covariance. The separate
`selection-audit.json` retains every eligibility audit, selected set/search order,
candidate score, labelled selected-only correlation/covariances and optimizer
result. `selection-training-panel.csv` preserves the complete supplied panel.
Both are hashed in `provenance.source_sha256` and must be retained with the source
bundle. `validate_selection_bundle` checks their hashes, reconstructs the ledger,
repeats the complete schedule, and checks targets, evaluation observations,
boundaries and selection metadata against the replay bundle.

The native replay snapshot copies only the existing v1 contract inventory;
these two research source files remain external to that snapshot. Keep the
original source directory for reproducibility. Calling only `run_cpp` validates
numerical accounting, not historical eligibility. Before accepting a selection
experiment, also call `validate_selection_replay`. It binds the schedule audit to
the replay's source manifest and checks exposures **entering** each interval,
plus actual traded IDs, against held-asset safety rules. Checking post-trade
weights alone would miss a delisted security that the engine sold at an
unsupported value. An unsafe replay is rejected; the adapter never substitutes a
free liquidation, fills a return or repairs holdings.

## Deliberate version-1 limits

The adapter requires one finite complete fixed asset panel, including every
training and evaluation session. All simple returns must exceed -100%. It does
not accept ragged prelisting histories, terminal total-loss returns, delisting
payouts, action cash flows or symbol-based asset-ID changes. Representing those
cases correctly needs a further data/replay contract; never fabricate zero
returns or prices to fit v1. Historical event mechanics and synthetic tests do
not supply a real point-in-time historical data source.

Integration tests cover changing selected sets and continuous sale/purchase
accounting at zero and 10 bps per side. Every C++ equity, holdings and trade field
is compared with the independent Python oracle. Additional checks cover future
mutation, true month ends, retained-source tampering, mutated schedules,
incomplete histories and held exits hidden behind zero post-trade weights.


The [experiment command](experiments.md) is the normal front door for composing
this API with frozen phase gates, mandatory audit regeneration, native replay,
held-position safety and validated summaries. Direct `run_cpp` remains the lower-
level numerical interface and does not replace these research checks.
