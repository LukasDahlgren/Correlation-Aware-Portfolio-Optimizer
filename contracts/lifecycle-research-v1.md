# Lifecycle research history and audited export, version 1

This connects decision-known research to [lifecycle replay v2](lifecycle-replay-v2.md).
It does not supply historical vendor evidence or authorize an actual holdout run.

## History

The source JSON has exactly `schema_version: 1`,
`kind: "portfolio-lifecycle-history"`, `calendar: "XNYS"`, `assets`, `sessions`,
`initial_states`, `observations`, and
`availability_policy: "ordinary_252_session_close_v1"`.
Assets are unique ordered stable IDs; sessions are consecutive exchange labels,
starting with an initial state close before the first observation. Observations
are the same dated cell records as native-v2 `observations.json`, without its
outer schema/assets fields. All state, source, nullability and transition rules
apply. The availability policy declares that realized state/return evidence was
available by its session close; a vendor with delayed/revised records requires
another policy. Declarations/hashes are not proof of actual source availability.

At a decision close query the separate known-at/effective eligibility ledger,
including only announcements then known through the next execution session.
Among these known candidates require an active realized decision-close state
and 252 consecutive finite ordinary returns through that close. Prelisting,
first-listing and terminal cells are null, never invented zeros. Explicit
suspension marks may enter the window, but a currently suspended asset cannot
be selected. Audit every known candidate's reasons/counts, including insufficient
history. Do not expose future-discovered identities as earlier eligible stocks.
Missing entire rows or malformed/missing active marks fail source validation;
they are not silently converted into history-based exclusions.

Initial and true month-end signals use the original fixed K/score budget/cap and
subset method, equal-weight all training-eligible candidates or full-eligible
Ledoit–Wolf minimum variance. All compared methods share dates and eligible pool.
An insufficient pool, infeasible cap or failed fit fails the procedure; no new K,
replacement, partial result or fallback method is inferred. Future realizations
and unknown future events cannot change earlier fits.

## Export and research record

Source output contains the exact native-v2 `manifest.json`, `observations.json`
and `targets.csv`, plus `lifecycle-history.json` (canonical complete source),
`selection-audit.json` (complete reproducible schedule) and `research.json`.
Native evaluation observations are sliced strictly after valuation through end;
initial states are taken at valuation. Targets are full vectors with zeros.

`research.json` has exactly schema_version1,
kind `portfolio-lifecycle-research`, strategy (subset/equal_weight/full_min_variance),
assets, calendar, valuation_start_session, first_evaluation_session,
last_evaluation_session, max_weight, all RunSettings fields (run_id, currency,
initial_capital, cost_bps_per_side, provenance, software, experiment), and sha256.
The sha256 inventory is exactly manifest.json, selection-audit.json and
lifecycle-history.json. Provenance metadata adds the same exact selection
method/K/budget/training fields as the original adapter. Baselines use null K
and score budget0; no fabricated estimator/optimizer/search diagnostics.

Regeneration validates every history/audit/source hash, reconstructs ledger and
schedule, and checks all low-level observations, dates, settings and targets.
The original research sources remain outside the native snapshot and must be
retained. Research acceptance binds the native source-manifest digest to this
export, checks its intended schedule/audit, and checks entering holdings and
actual trades against contemporaneously known identity/listing/exit/tradability.
An explicit native settlement supports an exit; a held exit with ordinary-return
accounting or unknown outcome still fails. Membership removal permits an ordinary
sale; symbol changes retain stable IDs. Actual unavailable trading cannot become
a free sale or replacement. Realized terminal knowledge never enters earlier
selection decisions.

## Freeze, command and metrics

EvaluationSpec adds `accounting_contract="lifecycle_v2"` and
`history_policy="ordinary_252_session_close_v1"`. These require a schema-3 freeze
with an explicit comparison_strategies array. Original schema1/2 freezes retain
their implicit `complete_panel_v1` / `complete_panel_252_v1` policy and original
serialized fields. Mixed policies are invalid; an old freeze cannot authorize
new lifecycle accounting. Native bundle schema2 is a separate schema.

Experiment request schema2 replaces returns_file with lifecycle_file, retaining
the other request fields and date/phase rules. Gate dates before reading history;
final requests require the whole frozen period and one consumed claim before
observation loading. Development history is an exact frozen artifact. The frozen
code/engine/lockfile, eligibility and issuer group identities remain mandatory.
Every ordered strategy × cost cell must pass research export regeneration,
frozen policy checks, native four-ledger reconciliation and held safety before
successful summary publication. Saved loading repeats these checks without
native execution or a new claim; complete canonical retained history must match
the frozen root input, including post-signal observations.
`input/execution-origin.json` retains the original absolute input directory;
each cell's provenance must contain exactly every retained root input hash plus
its two short audit/history source hashes. Revalidation reconstructs those keys
using the original directory and current snapshot bytes, so whole result copies
remain portable without allowing omitted or invented source claims.

Lifecycle results use experiment status/summary schema3 with explicit accounting
and history policies. Growth/drawdown include zero bankruptcy equity; daily
returns use -1 on loss then0. Gross turnover is0 on zero-pretrade-equity days
only if traded notional is0. Concentration/HHI/effective-assets statistics use
funded end-of-day sessions only; all zero bankrupt rows are excluded rather than
treated as a diversified portfolio. V1 metric behavior stays unchanged. These
policies are fixed before evaluation; no winner is chosen using final data.
