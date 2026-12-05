# Guarded lifecycle research experiments

Lifecycle histories now connect training-history eligibility, monthly stock-set
selection, matched baselines, frozen procedures and native v2 replay. The normal
experiment command accepts a schema-2 request and publishes schema-3 results.
Existing complete-panel requests and freezes retain their original formats.

## Run the complete invented example

```bash
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build
uv run python examples/prepare_lifecycle_experiment_demo.py \
  --engine build/portfolio_sim --output data/lifecycle-experiment-demo
uv run portfolio-lab experiment \
  --config data/lifecycle-experiment-demo/experiment.json \
  --engine build/portfolio_sim --output runs/lifecycle-experiment-demo
```

Both destinations must be new. This example uses five invented IDs, K=2, a
fixed score budget of 9, cap 1, USD 100,000 and zero/10 bps. It compares subset selection,
equal weighting and full-eligible Ledoit–Wolf minimum variance on the same six
2024-01-26 through 2024-02-02 sessions. Its reserved February 5–6 dates are invented;
the development command does not claim them or read actual reserved 2025 data.

The initial eligible pool is OLD/CORE_A/CORE_B. IPO has only 248 ordinary returns
at January 25 and is excluded with an audit reason. At January 31 it has 252, so it
joins CORE_A/CORE_B. NEW first lists January 26 and remains excluded for insufficient
history. Its identity is absent from candidate audits before the ledger makes
it known. OLD changes symbol under the same stable ID, then exits January 29 with
a net payout factor 0.4. CORE_A has a source-valued suspension January 30 and resumes
before the next decision. Native ledgers retain entering holdings, payouts,
zero-expanded targets and ordinary trading fees without replacing securities.

The output keeps every strategy/cost source bundle, complete history, audits,
research settings, native snapshots and four ledgers. A failed cell prevents a
successful matrix summary. No tuning or market-performance claim follows from
the example.

## History and as-of training eligibility

The [research contract](../contracts/lifecycle-research-v1.md) defines the exact
history wrapper and research export. History uses consecutive XNYS sessions,
ordered stable IDs, initial states and explicit source-referenced lifecycle
cells. Native [v2 accounting](lifecycle-replay.md) supplies the state/nullability
and terminal-payout rules. Null prelisting/first-close/terminal values remain
null; no ordinary return is invented.

At each initial/true month-end decision:

1. Query membership/listing/symbol/tradability/exit evidence known by that close,
   including only already-known announcements through delayed execution.
2. Among known candidates require an active decision-close state and exactly 252
   usable consecutive ordinary returns ending at that close.
3. Record each known candidate's history counts, state and exclusion reasons.
4. Fit the predeclared subset or all-eligible baseline on those same 252 sessions.

Historical explicit suspension marks can enter a training window, while a
currently suspended asset cannot be selected. A missing entire session, malformed
active mark or unknown terminal payout fails source validation rather than merely
excluding a problematic stock. An insufficient pool, infeasible cap or failed
fit fails the procedure; K is never reduced and a fallback portfolio is not
substituted. An unexpected execution suspension can still fail native replay;
earlier decisions do not gain knowledge of that later event.

`ordinary_252_session_close_v1` explicitly assumes realized source evidence was
available by its close. Delayed/revised vendor records need another policy.
Source references and hashes do not authenticate historical availability or
prove that the frozen candidate universe has no survivorship/discovery bias.

## Configuration and frozen policy

The request keeps the original common fields, with `schema_version: 2` and
`lifecycle_file` replacing `returns_file`:

```json
{
  "schema_version": 2,
  "run_id": "invented-lifecycle-research",
  "phase": "development",
  "frozen_evaluation": "frozen",
  "lifecycle_file": "lifecycle-history.json",
  "eligibility_file": "eligibility.json",
  "issuer_groups_file": "issuer-groups.json",
  "valuation_start_session": "2024-01-25",
  "first_evaluation_session": "2024-01-26",
  "last_evaluation_session": "2024-02-02",
  "data_description": "Invented lifecycle research; no historical-source claim",
  "timeout_seconds": 60
}
```

All paths resolve relative to the request. K/method/budget/cap/capital/costs,
strategy matrix, metrics and phase boundaries come from EvaluationSpec. Add
`accounting_contract="lifecycle_v2"` and
`history_policy="ordinary_252_session_close_v1"` to declare a schema-3 freeze.
It explicitly retains the strategy array. Original schema1/2 freezes retain their
implicit complete-panel policy and cannot authorize a lifecycle request. Mixed
accounting/history pairs and silent migration through a schema-1 request fail.

The same runtime package/engine/lockfile and eligibility/issuer identities are
mandatory. Development additionally binds the exact history file before running.
Date/phase gating precedes history access. Final execution requires the entire
frozen period and consumes one atomic claim before reading observations; all
strategies/costs share it. Failed/interrupted claims stay consumed. Actual final
evaluation remains separate from this synthetic implementation verification.

## Research and result acceptance

Each source bundle contains native-v2 files plus `research.json`,
`selection-audit.json` and the complete canonical `lifecycle-history.json`.
Research metadata retains RunSettings, code/source identities, frozen policy,
method and training-history audits. Regeneration reconstructs the ledger,
eligibility, fits, all targets and the exact evaluation observation slice.

After native accounting, research validation checks entering exposures and
actual trades against contemporaneously known identity/listing/tradability.
Explicit terminal settlements support known exits; ordinary returns or missing
outcomes on known held exits do not. A membership removal permits normal sales,
and symbol renames keep the same asset ID. The low-level native replay alone
does not establish these research guarantees.

The result retains raw/resolved request and origin, frozen manifest/claim,
exact input snapshots, complete hashes, summary.json and comparison.csv. Saved
verification also requires every cell's complete canonical history to match the
frozen root input, including observations after the last signal. Coherent local
audit/native regeneration with changed evaluation observations cannot substitute
for that source identity. Original frozen artifacts must remain available.

```python
from pathlib import Path
from portfolio_lab.experiment import load_experiment_result

result = load_experiment_result(Path("runs/lifecycle-experiment-demo"))
print(result.summary["accounting_contract"])
print(result.summary["metrics"])
```

Loading does not invoke C++ or open another claim. Failed/partial matrices,
strategy substitutions, source drift, malformed claims and rehashed metric
changes fail verification.

`input/execution-origin.json` preserves the original absolute input directory.
Every cell's source provenance must exactly cover all retained root input files
and its audit/history files. Verification rebuilds the original keys using the
current copied bytes; it rejects omitted or invented source claims while allowing
a whole saved result directory to be copied elsewhere.

## Bankruptcy metrics

Lifecycle summaries explicitly use the native absorbing-zero policy. Growth,
annualized growth, drawdown and full-session volatility include bankruptcy.
Returns are -1 on the total-loss session and 0 afterward. Zero-equity days have
zero turnover only when there were zero trades/fees. Concentration, HHI and
effective-asset statistics use funded end-of-day sessions only; a zero portfolio
is not reported as diversified. The original positive-equity metrics contract
remains unchanged for complete-panel experiments.

## Remaining research gates

This is reusable implementation machinery, verified with invented histories.
Real point-in-time discovery/membership/security identities, vendor availability,
source coverage and supported corporate-action outcomes must still be established
before historical investment claims. The implemented policy covers immediate net
cash settlements, not uncertain/delayed receivables or in-kind conversions. Actual
holdout evaluation remains reserved until development and source decisions are
complete and the intended procedure is frozen.
