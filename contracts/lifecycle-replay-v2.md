# Lifecycle accounting bundle and native replay, version 2

This is an explicit accounting extension. Existing research bundles and native
requests remain [version 1](replay-v1.md). The version-2 frozen evaluation record
is a separate schema: it does not make v1 return panels lifecycle-aware.
This contract supplies realized accounting observations, not a historical vendor
dataset, eligibility decisions or a train-only selection procedure.

## Bundle

`manifest.json` has exactly these fields:

- `schema_version`: integer 2; `kind`: `portfolio-lifecycle-bundle`.
- `run_id`: nonempty string; `assets`: ordered, unique stable IDs (v1 ID rules).
- `calendar`: `XNYS`; `currency`: `USD`.
- `sessions`: consecutive exchange dates, initial valuation then evaluation.
- `initial_states`: one state per asset at initial valuation.
- `initial_capital`, `cost_bps_per_side`, `max_weight`: v1 numeric contracts.
  JSON integer capital is limited to uint64; represent larger finite amounts as
  JSON floating-point numbers explicitly, matching native double accounting.
- `bankruptcy_policy`: `absorbing_zero_cancel_targets`.
- `synthetic_data`: boolean; `description`: nonempty source/limitation text.
- `observations_file`: `observations.json`; `targets_file`: `targets.csv`.
- `sha256`: exactly the two payload digests.
- `configuration_sha256`: SHA-256 of canonical manifest without `sha256` and
  `configuration_sha256`, using sorted-key indent-2 finite JSON plus LF.

`targets.csv` is unchanged: `signal_session,asset_id,target_weight`, full vectors
in asset order, chronological signals, first signal at valuation, execution next
session close. Weights are strictly nonnegative, at most cap +1e-8 and sum to one
within 1e-8; no inferred zeros, clipping, renormalization or partial fills.

`observations.json` has exactly `schema_version: 2`, `assets` (same ordered IDs)
and `observations`, one record per evaluation session. Records have exactly
`session` and `values`, an asset-ordered array. Each cell has exactly `state`,
`total_return`, `settlement_factor`, `source_ref` (nonempty single-line source
evidence, no ASCII control characters below 32).
State is `prelisting`, `active`, `suspended` or `settled`.

| Prior -> current | total_return | settlement_factor | Meaning |
|---|---|---|---|
| prelisting -> prelisting | null | null | No invented observation or holding |
| prelisting -> active | null | null | First listing close; no prior interval return |
| active/suspended -> active/suspended | finite >-1 | null | Explicit total-return valuation, including during suspension |
| active/suspended -> settled | null | finite >=0 | Final cash value / exposure entering this interval |
| settled -> settled | null | null | Permanently retired ID, no repeated payout |

Other transitions fail. Initial states may use any of the four states, since all
initial exposures are zero. Every cell retains evidence; null is meaningful,
never silently replaced with a zero return. Suspended holdings require an
explicit valuation return; stale/zero marks require source justification and
are never assumed. Missing/unknown settlement outcomes fail.

## Accounting and execution

Apply ordinary total returns to entering exposures. On settlement, credit
`entering_exposure * settlement_factor` to cash and remove that exposure. The
factor includes the entire final interval and final payout; do not also apply an
ordinary return or dividend. A factor of zero is a total loss; positive factors
can include gains. Retain a settlement ledger row for every transition, including
zero entering exposure. Settlement is a corporate event, not a trade: it incurs
no modeled trading fee and contributes no traded notional. Any real settlement
fee must already reduce the source-declared net payout factor. Delayed/uncertain
receivables, in-kind conversions and additional action types are unsupported.

Then execute the complete target due at the close, solving the same self-financing
fee equation as v1. V2 records post-rebalance cash as the explicit target budget
residual `(1 - compensated_sum(weights)) * solved_post_equity`, independently
reconciling it against entering cash plus payouts minus actual trades and fees.
Thus an exact unit budget has exact zero cash even when fee-root rounding would
leave a tiny artificial residual. This is a declared cash representation, not
clipping or deletion of an actual budget residual. Non-unit budgets within the
1e-8 target tolerance keep their residual cash. Actual equity remains pre-equity
minus actual fees and must reconcile with solved equity and cash plus exposures.
Only the budget-cash versus actual-cashflow comparison additionally allows
`2e-14 * pretrade_equity`, the two normalized fee-root tolerances, because their
cancellation can leave a small currency residual at large capital. This does
not relax cash continuity, invent a holding, or change recorded budget cash.

A positive target requires the asset to be `active` at its signal close. A
funded target additionally requires it to remain `active` at execution; this
check occurs after interval returns and settlements establish pretrade equity.
Bankrupt cancellations are not purchases and bypass execution-state checks.
A listing therefore cannot
be bought on its first close from a signal before it existed. Nonactive targets
must be exactly zero. Suspended holdings continue earning explicit marks between
signals; a target that would trade a suspended asset fails the whole replay.
There is no automatic sale, skipped rebalance, redistribution or partial fill.
Once settled, an asset is never purchased again under the same stable ID.

Zero total portfolio equity is represented as absorbing bankruptcy, not positive
roundoff capital or a restart. The loss session has net return -1; subsequent
zero-equity sessions have return 0 by this explicit convention. Cash/exposures
and realized weights are exactly zero. Later targets produce zero-notional rows
marked `bankrupt_cancelled`; no fees or new capital arise. Validated observations
continue through the requested end. Negative/nonfinite equity still fails.

Currency, root and realized-weight tolerances match v1. Prelisting/settled exposures and
targets must be exactly zero: tolerance is not permission to delete holdings or
trade an unavailable security. Initial cash earns zero; no terminal liquidation.

## Native boundary

Native `replay-request.json` schema 2 uses the exact v1 request fields plus
`initial_states` and `bankruptcy_policy`. The `sha256` inventory is exactly
`observations.json`, `targets.csv`, `bundle-manifest.json`; the original manifest
bytes identify the Python-validated lifecycle bundle. `assets`, `sessions`,
capital/cost/cap/calendar and the two new fields must match that source.
Kind remains `portfolio-replay-request`. C++ verifies Gregorian labels and
consistency; Python additionally verifies the XNYS exchange calendar. Unknown or
duplicate fields/keys, booleans as numbers, invalid nullability/state transitions,
escaping paths, missing/extra cells and checksum mismatches fail. All files are
limited to 64 MiB; relative payloads must stay inside their bundle/request root.

Result kind stays `portfolio-replay-result`, with schema version 2 and the same
identity/build/status fields as v1. Success requires every evaluation session.
The checksum inventory contains `equity.csv`, `holdings.csv`, `trades.csv`,
`settlements.csv`. Equity/holdings headers stay unchanged. Trade header adds
`execution_status` after `allocated_cost`: `filled` or `bankrupt_cancelled`.
Every scheduled execution retains every asset, including zero trades.

Settlement header is:
`session,asset_id,entering_exposure,settlement_factor,cash_proceeds,source_ref`.
Rows follow session then canonical asset order and cover exactly settlement
transitions. Cash proceeds are independently reconciled, including zero losses.
Python verifies complete input/native identities, every transition, settlement,
trade, fee, cash balance, return and weight without simulating a fee root.

New outputs only, snapshots and diagnostics, success-last publication and failed
invocation rejection follow v1. No Python simulation fallback. The low-level
accounting API does not open a reserved evaluation, freeze a procedure, infer
historical eligibility or make arbitrary caller targets training-only. The
research experiment command has a separate explicit lifecycle history/export
contract and schema-3 frozen policy; see
[lifecycle-research-v1.md](lifecycle-research-v1.md). Original schema-1 experiment
requests continue using the complete-panel contract.
