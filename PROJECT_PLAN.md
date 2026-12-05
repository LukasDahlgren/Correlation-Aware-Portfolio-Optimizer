# Correlation-Aware Portfolio Optimizer: Project Plan

See [README.md](README.md) for a short introduction and setup instructions.

**A Python research pipeline with a C++ portfolio simulation engine.**

Explore how stocks move together, construct diversified portfolios, and test whether their estimated risk benefits survive on later, unseen data after trading costs.

**Status:** Audited training-only eligibility/ranking and frozen pilot snapshots, Nasdaq Trader current-directory discovery with verified snapshots, Yahoo Finance downloads, verified snapshot loading, daily return calculation, training-window correlation/covariance estimation, constrained minimum-variance optimization, calendar-aware rolling target schedules and version-1 input bundles are implemented. A tests-only independent Python reference replay matches hand-calculated ledgers and verifies timing/accounting invariants. C++ replay and Python output reconciliation are now implemented; guarded offline experiment orchestration and validated descriptive summaries are implemented; richer reporting remains planned. The sections below describe the intended system unless explicitly marked as available.

## Current progress and next task

**Lifecycle-aware guarded research integration (2026-10-22):** the normal
experiment command now accepts explicit lifecycle histories through request
schema 2, accounting/history/strategy freezes through schema 3, and complete
schema-3 result matrices. Known-at eligibility is combined with an active
decision state and exactly 252 consecutive ordinary returns. Null prelisting,
first-close and terminal cells remain unavailable; missing active marks fail
instead of becoming exclusions. Known candidates retain counts/reasons, and
unknown future identities are absent from earlier candidate audits.

All three methods share decision dates, training windows and the eligible pool.
Audited export regenerates the complete source history, ledger, decisions,
native-v2 observation slice, initial states and all targets. Frozen policy gates
precede observation loading; one final claim covers every strategy/cost. Native
four-ledger reconciliation and entering-held safety allow explicit net terminal
settlements but reject unsupported known exits or unavailable actual trading.
Whole-matrix source/audit/accounting failures cannot publish a successful summary.

Saved verification binds full canonical histories to frozen root inputs,
recomputes every metric and verifies the entire root input provenance inventory.
An execution-origin record preserves original absolute source keys while allowing
a result directory to be copied. Lifecycle metrics include bankruptcy in
growth/drawdown/volatility; concentration uses funded sessions only. Default v1
metric behavior and original freeze/request formats stay unchanged.

The documented `data/lifecycle-experiment-demo/` ->
`runs/lifecycle-experiment-demo/` has five invented IDs: IPO moves from 248 to 252
training returns, NEW remains history-ineligible, OLD renames then settles at 0.4,
and CORE_A suspends/resumes before a later signal. Six strategy/cost runs share
the same inputs and dates. All final-period tests use invented 2024 observations;
actual reserved 2025 data and real pilot artifacts remain untouched. See
[contract](contracts/lifecycle-research-v1.md) and
[usage](docs/lifecycle-experiments.md).

Verification: **917 Python tests pass** (one calendar performance warning).
The complete-matrix and bankruptcy cases also pass with the sanitizer engine;
the documented six-run demo and its saved-result verification pass.
The [historical-source assessment](docs/historical-source-feasibility.md) records
the remaining access, availability and terminal-payment timing decisions.

**Lifecycle accounting groundwork (2026-10-22):** separate lifecycle replay v2
now supports explicit prelisting nulls, first listing closes, source-supported
suspension marks, fee-free net settlement payouts/losses and an absorbing zero
bankruptcy convention. Stable IDs cannot be resurrected; missing/unknown marks
or settlements fail. Positive targets require an active signal close and funded
execution close. A full rebalance that would trade a suspended holding fails
without partial fills or free exits. Terminal cashflows replace the entire final
interval and are not also applied as ordinary returns/dividends.

Python validates and snapshots the explicit v2 accounting bundle, C++ carries
holdings/cash and solves fees, then Python independently reconciles all four
ledgers. Settlement rows retain entering exposure, net factor, proceeds and
source reference even for unheld securities. Exact zero equity cancels later
targets with zero-notional `bankrupt_cancelled` rows and no new capital; later
returns are zero by explicit convention. V2 represents target-budget cash
explicitly, with only the documented fee-root allowance on its comparison with
actual cashflows. Real budget residuals stay cash. V1 behavior/headers remain
unchanged; the normal `replay` command dispatches by bundle kind.

`data/lifecycle-demo/` -> `runs/lifecycle-demo/` is the documented invented
January 2024 example: initial OLD/STABLE 500 each, suspended OLD 550, net payout 220,
new IPO/STABLE 335 each, IPO 368.5 then terminal loss, final STABLE 335. No market
download, real historical claim, procedure freeze or holdout opening is involved.
See [contract](contracts/lifecycle-replay-v2.md) and
[usage](docs/lifecycle-replay.md). At this accounting checkpoint the research
adapter was separate; the newer integration above now connects it end to end.

Verification: all **812 Python tests pass**, including 96 new lifecycle cases
(62 input/reconciliation unit cases, six independent-oracle cases and 28 native
integration cases). All 28 native lifecycle cases also pass with ASan/UBSan;
Release and sanitizer CTest both pass2/2. Existing v1 native integrations remain
green. The documented CLI demo and saved replay verify; Ruff lint/format and diff
checks pass. No dependencies, market inputs, reserved observations or historical
results changed. All data and generated runs remain local/ignored.

**Matched dynamic-eligibility comparison groundwork (2026-10-22):** the normal
experiment command now runs an explicitly frozen ordered strategy × cost matrix:
subset selection, equal weighting over all eligible candidates and full-eligible
Ledoit–Wolf minimum variance. They share known-at eligibility, 252-return windows,
decision/execution sessions, full-panel order, capital, cap and costs. Baselines
do not reuse K or fabricate greedy searches; equal weighting has no estimator or
optimizer diagnostics. Each method retains regenerable audits, source panels and
complete native ledgers. Unsupported baseline held exits invalidate the entire
comparison, even when subset replay succeeds.

`EvaluationSpec.comparison_strategies` defaults to the original `("subset",)`
schema-1 policy. A new explicit matrix creates a schema-2 freeze/result; existing
artifacts stay unchanged. One final claim covers all declared strategies/costs,
with no omission or second claim per method. Saved verification checks each
cell's intended method and recomputes every metric. Every complete retained panel
must also match the frozen root input, closing the case where unchanged decision
audits alone miss changed evaluation returns after the final signal.

The documented `data/matched-experiment-demo/` ->
`runs/matched-experiment-demo/` fixture uses four invented securities, three
eligible per decision, K=2 and zero/10bps: six matched runs. No market tuning,
real historical-source claim or actual reserved-data evaluation is involved.
The complete-panel/return >-1 research limit remains. Lifecycle accounting has
since been implemented and connected to guarded research above.
See [docs/experiments.md](docs/experiments.md).

Verification: all **716 Python tests pass** (52 new), including all strategy/cost
ledgers against the independent reference, baseline-only held exits, future-data
isolation, incomplete matrices, strict versioned freeze policies, strategy swaps
and coherent altered-source outputs. The six-run CLI/parity test also passes
with the sanitizer engine. The documented demo and saved-result verification
pass; Ruff lint/format and diff checks pass. No dependencies or C++ source
changed. Real pilot artifacts and reserved observations remain untouched.

**Completed guarded offline experiment command (2026-10-21):**
`portfolio-lab experiment --config ... --engine ... --output NEW_DIRECTORY`
now composes frozen-procedure gating, historical eligibility, training-only subset
selection/optimization, audited fixed-v1 export, native replay, entering-held
safety and descriptive summaries. One frozen subset method runs every declared
cost setting with the same schedule; there is no method/K/cap search or selective
omission of costs. Version 1 supports XNYS and USD complete return panels.

The JSON request declares phase/dates and local paths; K/method/budget/cap/capital,
costs, metrics, universe/data-origin policy and reserved boundaries come from the
immutable EvaluationSpec. Paths resolve relative to the config. Runtime package
sources, exact engine, lockfile and frozen metadata/development input identities
are mandatory. Dates are gated before the requested return file is read; final
requests require the entire frozen period and consume the atomic claim before
observation loading. No actual real holdout was claimed during implementation.

Every cost run must pass frozen-policy, retained-audit/source regeneration,
numerical native accounting and entering-held-position checks. An unsupported
held exit cannot be accepted just because C++ numerical replay succeeded. A later
failed cost leaves failed experiment status and diagnostics, with no successful
partial matrix summary. Existing paths are refused. Inputs, raw/resolved config
and origin, frozen manifest/claim reference, research audits/panel, native
snapshots/logs/ledgers, file inventories, comparison.csv and summary.json remain
together. `load_experiment_result` checks their identities, regenerates selections
and metrics, and verifies original/resolved config agreement without native
execution or another claim. Explicit frozen issuer groups define concentration.

Verification: all 664 Python tests pass, including 21 new command/integration
cases; those 21 pass with the sanitizer engine too. Ruff lint/format and diff
checks pass. The documented local demonstration is
`data/experiment-command-demo-v2/` -> `runs/experiment-command-demo-v2/`: three
invented securities, K=2, six evaluation sessions, two changing-set signals,
zero/10bps and independent complete-ledger parity. Its invented reserved dates
are in 2024; the actual 2025 observations and real 30-security pilot were not
read, modified or evaluated. No dependencies or C++ code changed. See
[docs/experiments.md](docs/experiments.md).

**Parallel universe-expansion foundations (2026-10-21):** implemented historical
eligibility mechanics, stock-set selection and frozen-evaluation safeguards as
independent workstreams, then tested them together through native C++ replay.
This follows the user's implementation-first scope; it does not tune or evaluate
the real pilot or open the reserved 2025 observations.

`research/eligibility.py` defines stable security IDs and source-referenced events
with separate effective/known-at sessions. As-of audits exclude unknown state,
apply only decision-known announcements through execution, and retain reasons.
Held-position guards block missing/invalid returns, unsupported exits/delistings
and unavailable trading. Symbol changes keep the same security ID. Membership
removal permits a normal later sale; it never deletes an existing holding.
Conflicting effective assertions fail. Phase 4's **real historical source gate
remains incomplete**: lifecycle-aware research integration is implemented, but
synthetic evidence is not a point-in-time vendor dataset, and no real source has
been selected/acquired.

`research/selection.py` implements the explicitly declared engineering method
`greedy_mean_absolute_pearson_v1`: seed the lowest mean absolute peer correlation,
then greedily minimize mean absolute correlation to the chosen set. Exact ties
use stable IDs. The caller must supply K and a sufficient fixed score budget;
every evaluated candidate score is retained. Only the latest 252 consecutive
XNYS returns through the decision enter fits. Selected-only Ledoit–Wolf covariance
is optimized, then weights are expanded in full canonical order with zeros.
This method was not chosen using market outcomes; absolute correlation penalizes
strong negative correlation too, and no global or performance optimum is claimed.

`research/selection_schedule.py` queries eligibility at initial/true month-end
signals, exports explicit full vectors as unchanged **fixed** replay-v1 bundles,
and retains/regenerates external selection audits and training panels. A selected
submatrix is never presented as full-universe estimator diagnostics. After native
accounting validation, research acceptance checks holdings entering each interval
and actual trades against eligibility/exit safety, including an exit hidden by a
zero post-trade weight. The original research audit/panel must remain retained
outside the native snapshot. Complete fixed panels and returns greater than -1
remain required; ragged IPO history and terminal settlements are not filled or
silently translated into version 1.

`research/evaluation.py` freezes explicit asset order, method/K/budget, cap,
capital/costs, training count, primary metrics, data origin and disjoint phase
boundaries with copied code/config/development artifacts and checksums. It rejects
live artifact drift, development overlap, missing claims before full observation
loading, partial final periods and procedure/identity changes. An atomic directory
permits one whole-period holdout claim per frozen procedure; failed/interrupted
claims remain consumed. These are workflow safeguards, not proof against human
inspection. Actual final evaluation remains deferred until development, data
support and procedure freezing are complete.

Verification: all 643 Python tests pass (91 new), including changing A/B to B/C
through zero/10bps native replay, full independent ledger parity, future-data
mutation, retained-source tampering, held exits, code/settings drift and concurrent
claims. The 32 new integration tests also pass using the Address/UndefinedBehavior
Sanitizer engine. Ruff lint/format and diff checks pass. No dependencies, C++
code, existing market runs or holdout observations changed. See
[historical eligibility](docs/historical-eligibility.md),
[stock selection](docs/stock-selection.md),
[selection schedules](docs/selection-schedules.md) and
[frozen evaluation](docs/frozen-evaluation.md).

**Completed C++ replay vertical slice (2026-10-21):** the C++17 numerical library
now applies returns to existing exposures, executes targets at the next validated
session close, solves self-financing proportional fees, and carries holdings/cash
continuously. It supports arbitrary asset counts, zero targets, changing sets,
weight drift, explicit roundoff cash, entry costs and no terminal liquidation.
Typed inputs/state and accounting are separate from the CLI/file adapter.

`portfolio-lab replay --bundle ... --engine ... --output NEW_DIRECTORY` validates
the complete research bundle, snapshots it, invokes C++, then checks status,
checksums, complete dates/assets/trades and every cash/fee/exposure transition.
No Python replay fallback occurs on failure. Native errors identify their stage
and accounting session; successful status is written only after full ledgers.
Existing destinations are refused. Exact executable and build/compiler/source
identities, inputs, invocation and logs are retained together.

**Explicit interface refinement:** research bundle v1 remains unchanged. Python
owns full exchange-calendar, signal/holdout and estimator validation; it derives
a smaller native request with validated sessions and original CSV bytes. C++
independently checks request schema, hashes, dates, dimensions and numeric rules,
then derives execution as the next supplied session. It does not independently
reconstruct market holidays or estimator diagnostics. The normative request and
result/status contract is [contracts/replay-v1.md](contracts/replay-v1.md).

The fee solver uses normalized bisection (1e-14 interval tolerance, at most 100
iterations), independently of the reference's Brent solver. Nonoverlapping
partial sums preserve cash cancellation residuals. Internal money/weight/state
tolerances match the reference; cross-engine cash-only comparison additionally
allows the two roots' currency effect, 2e-14 times maximum pretrade equity, while
internal cash reconciliation remains strict. No ledger values are repaired.

Verification: 552 Python tests pass, including 41 native integration cases;
Release and Address/UndefinedBehaviorSanitizer builds pass CTest and native Python
integration checks; Ruff lint/format and diff checks pass. Tests compare every
ledger with the hand fixture and independent oracle, including 1/5/20 assets,
all three scheduled strategies over 30 assets/four signals at zero/10 bps,
currency scales/high costs, residual weights/cash, future mutation, changing
holdings, CSV/Unicode, invalid input/output and process failures. The verified
local CLI fixture is `runs/cpp-tiny-accounting-v2/`. No market results or reserved
holdout were rerun. Vendored MIT-licensed JSON/SHA headers are pinned with
checksums/licenses for offline builds; numerical replay has no third-party code.
See [docs/cpp-replay.md](docs/cpp-replay.md).

**Completed Phase 3 fixed-universe baselines (2026-10-21):**
`examples/run_pilot_baselines.py` declares, acquires, runs and verifies a matched
six-run development comparison. The protocol was retained before later daily
acquisition. The same 30 securities / 29 companies use 253 initial prices from
2022-12-28, decision 2023-12-29, and all 252 evaluation sessions from 2024-01-02
through 2024-12-31. Twelve initial/month-end signals execute at the next session
close. Equal weight, Ledoit–Wolf minimum variance and sample minimum variance
use `max_weight=1.0`, USD100,000, and costs of zero and 10 bps per side. No cap,
subset or universe tuning occurred. Reserved 2025 daily observations remain unused.

All 30 raw chart histories are complete and mapped to frozen IDs. The new panel
is consistent across training/evaluation; provider adjustment revisions do not
reselect names or overwrite Phase 2 inputs. Missing later history fails the whole
experiment without filling or replacement. Source responses, protocol/pilot/code
hashes, full training/evaluation panels, version-1 bundles, target diagnostics,
continuous equity/holdings/trade ledgers, metrics and failure handling are saved.
The independent Python reference preserves entry delay, drift, self-financing
costs, zero cash return and no terminal liquidation. This remains an exploratory
experiment using a tests-only oracle, not a production replay implementation.

At 10 bps per side, net growth / annualized volatility / maximum drawdown were:
equal weight 37.85% / 16.76% / -12.26%; Ledoit–Wolf 18.11% / 8.99% / -5.54%;
sample 17.00% / 8.92% / -4.88%. Maximum realized security weights were 5.48%,
22.29% and 26.31%, respectively. Lower realized risk accompanied lower growth
and greater concentration. This single current-list-biased year does not
establish future performance or justify selecting a winner.

Local artifacts are in `runs/pilot-baselines-2024-v1/` and
`data/pilot-baselines-2024-v1/`. Verification reparses original sources,
regenerates targets and reproduces all six complete ledgers and metric rows.
The first output is retained separately after a CSV dtype-verification fix;
protocol/data/economic settings were unchanged. See
[docs/pilot-baselines.md](docs/pilot-baselines.md) for reproduction and evidence.
All 511 Python tests, Ruff lint/format and diff checks pass; 11 new tests cover
hand-calculated metrics, issuer/cash concentration, a full synthetic 30-security
six-run replay, tampering, membership changes, holdout overlap and missing later
history. No dependencies or C++ code changed; C++ checks were not rerun.

**Completed Phase 2 market pilot (2026-10-21):** the public-source acquisition
adapter now retains Nasdaq directory, OpenFIGI classification and raw Yahoo
chart evidence, with explicit source-symbol/exchange mapping. Policy v2 uses
unfiltered TICKER requests with actual listing MICs; legacy v1 snapshots still
replay under their original policy. Activity uses split-adjusted Close times
inverse-split-adjusted Volume, with documented units; adjusted close supplies
training returns only. Missing observations are never filled.

The declared decision is 2023-12-29, with 253 training prices from 2022-12-28
and a trailing 60-session activity median. The audit covers 13,293 listings,
with 3,646 eligible and 9,647 excluded. Thirty securities are frozen mechanically;
there is no liquidity threshold or performance-driven name selection. Every
listing, exclusion, acquisition outcome, median and rank is retained. Unknown
classifications/mappings are ineligible; unresolved acquisition failures prevent
freezing the whole pilot. Raw source replay reproduces the frozen audit.

The local protocol, source manifest, selection summary and verification are in
`runs/pilot-market-2023-12-29-v1/`; caches are in
`data/pilot-market-2023-12-29-v1/`. One failed classification batch was retained
and recovered by a separately declared identical-request pass. No source error
was silently dropped. These ignored local artifacts are not redistributed.
See [docs/market-pilot-acquisition.md](docs/market-pilot-acquisition.md) for counts,
source evidence, bounds and reproduction commands.

Verification: all 500 Python tests pass; Ruff lint/format and diff checks pass.
Tests cover original batch bytes/indexing, cache tampering, source identity,
missing volume, split units, unavailable history and acquisition-to-freeze replay,
in addition to the existing eligibility/accounting tests. No dependencies or
C++ sources changed; C++ checks were not rerun. The offline 40-listing/30-stock
synthetic demonstration remains available.

This is a current-directory/classification demonstration with accepted
survivorship/selection bias, not historical membership evidence. No performance
comparison, evaluation daily data or reserved 2025 daily observations were used.

**Development scope:** keep these same 30 securities throughout Phase 3 baseline
development. They represent 29 companies because GOOG and GOOGL are distinct
Alphabet share classes. Thirty is a manageable pilot size, not an empirically
optimal portfolio size. Expanding the universe requires a separate experiment
with its rules declared before evaluating results.

**Completed expansion Phase 1 (2026-10-21):** added
`portfolio_lab.data.discovery` with strict Nasdaq/other-listings parsing,
two-file HTTPS acquisition, exact raw-byte retention, deterministic normalized
records, UTC retrieval time, source creation labels/URLs/parser version and
SHA-256 checksums. The loader reparses raw sources and compares normalized
records and provenance, rejecting malformed/incomplete/conflicting snapshots.
Unknown evidence is preserved; common-share classification and provider mapping
remain null. Real trailing name spaces and legacy footer widths are retained
under explicit tested rules. There is no new CLI, price download or eligibility
inference. See [docs/market-discovery.md](docs/market-discovery.md).

A real-source download/load smoke check saved 13,293 listings (5,622 Nasdaq,
7,671 other) in ignored `data/nasdaq/discovery-smoke-2026-10-21-v1/`, retrieved
at `2026-10-21T14:51:38.387005+00:00`. Both source labels are 2026-10-21 10:01,
timezone unknown. These are directory records, not eligible ordinary stocks.
Only invented source fixtures are included in the repository. Public access was verified; usage scope
and redistribution limitations are documented, with broader other-exchange
usage still requiring separate rights review. Existing price/replay artifacts
and the reserved holdout are unchanged.

Verification: 82 focused discovery tests and the full Python suite (366 tests)
pass, as do Ruff lint/format and diff whitespace checks. No dependencies changed.
C++ checks were not rerun because its sources/build configuration did not change.
This Phase 1 checkpoint is historical; Phase 2 verification is recorded above.

**Structure update (2026-10-21):** created the reserved `configs/`, `contracts/`,
`cpp/include/portfolio/`, `cpp/tests/`, `tests/fixtures/` and `notebooks/` folders
with purpose/status guidance. Moved focused Python tests to `tests/unit/` and the
pipeline test to `tests/integration/`; updated documentation paths and the layout
in section 10. Grouped Python data modules under `portfolio_lab.data` (with the
provider adapter in `data.yahoo`) and statistics/optimization under
`portfolio_lab.research`. Updated source imports, test patches and API examples;
old flat module import paths are no longer supported. Calculations, CLI entry
points and CMake targets are unchanged.
Scoped the data/run ignore rules to the repository root so the new Python
`data/` package is tracked while local snapshots and generated runs stay ignored.
Verification: all 181 Python tests, Ruff lint/format checks and diff whitespace
checks pass. C++ checks were not rerun because its sources and build configuration
did not change. Scheduling was subsequently completed as described below.

Earlier implementation checkpoint: 2026-10-21, independent Python reference replay,
with 284 Python tests passing (28 reference cases), Ruff lint/format checks
passing and diff whitespace checks passing. Every field of the three golden
ledgers matches within the declared currency tolerance. Synthetic tests exercise
1, 2, 4, 5 and 20 assets, changing membership, zero targets, high costs, currency
scales, accepted target residuals, failure diagnostics and future-return equity
isolation. Each scheduled strategy also exports, loads and replays 46 sessions
and four signals with five synthetic assets. No dependencies changed. C++ checks
were not rerun because its sources and build configuration did not change.
Recheck the current code and rerun checks when continuing; this checkpoint is
historical evidence, not a guarantee about later changes.

| Implemented | Owning code |
|---|---|
| CLI parser construction and command-handler dispatch | `src/portfolio_lab/cli.py`, `src/portfolio_lab/commands/` |
| Explicit common-stock classification, training-window price/activity checks, deterministic pilot ranking and complete cached audits | `src/portfolio_lab/data/screening.py`, `src/portfolio_lab/research/pilot.py` |
| Public-source acquisition, source replay and offline 30-stock pilot demonstration and frozen-membership evaluation validation | `src/portfolio_lab/data/market_pilot.py`, `examples/prepare_market_pilot.py`, `examples/prepare_pilot_demo.py`, `tests/unit/test_market_pilot.py` |
| Exploratory fixed-pilot six-run baseline comparison and descriptive metrics | `examples/run_pilot_baselines.py`, `src/portfolio_lab/research/comparison.py`, `configs/pilot-baselines-2024.json` |
| Native replay, versioned status/ledgers, Python invocation and accounting reconciliation | `cpp/src/replay.cpp`, `cpp/src/replay_io.cpp`, `src/portfolio_lab/replay.py`, `tests/integration/test_cpp_replay.py` |
| As-of eligibility events, deterministic stock sets, audited monthly selection and frozen-evaluation guards | `src/portfolio_lab/research/eligibility.py`, `selection.py`, `selection_schedule.py`, `evaluation.py` |
| Guarded one-command offline experiment/cost matrix and revalidated summaries | `src/portfolio_lab/experiment.py`, `src/portfolio_lab/commands/experiment.py`, `examples/prepare_experiment_demo.py`, `tests/integration/test_experiment.py` |
| Current Nasdaq/other-exchange directory discovery, deterministic raw/normalized snapshots and independent hash/reparse validation | `src/portfolio_lab/data/discovery.py`, `tests/unit/test_discovery.py` |
| Yahoo daily downloads, calendar/currency validation and snapshots with provenance/checksums | `src/portfolio_lab/data/yahoo.py` |
| Shared exchange-session ranges for downloads and preparation | `src/portfolio_lab/data/calendar.py` |
| Verified snapshot loading and decimal daily returns, without filling gaps or reapplying dividends | `src/portfolio_lab/data/preparation.py` |
| Training-window Pearson correlation, N−1 sample covariance, Ledoit–Wolf covariance and shrinkage coefficient, with preserved asset order and daily units | `src/portfolio_lab/research/statistics.py` |
| Complete-input and labelled-matrix validation, scale-aware symmetry/eigenvalue checks, zero-variance rejection and covariance condition numbers | `src/portfolio_lab/research/statistics.py` |
| SLSQP minimum variance with scaled objective, explicit gradient, long-only budget/cap constraints, independent output checks and solver/constraint diagnostics | `src/portfolio_lab/research/optimization.py` |
| Calendar-validated initial/month-end signals, fixed 252-return windows, next-session execution dates and matched Ledoit–Wolf/sample/equal-weight targets with diagnostics | `src/portfolio_lab/research/walk_forward.py` |
| Version-1 manifest/CSV/diagnostic validation, scheduled strategy export, file/configuration hashes and explicit source/software/universe/holdout records | `src/portfolio_lab/run_bundle.py`, `contracts/run-bundle-v1.md` |
| Two-asset fixed input bundle and hand-calculated equity, holdings and trades covering delayed entry, drift and self-financing costs | `tests/fixtures/tiny_accounting/` |
| Independent tests-only reference replay with cash/holdings continuity, bracketed self-financing fees, complete ledgers and explicit numerical checks | `tests/reference_replay.py`, `tests/test_reference_replay.py` |
| Offline tests for the CLI, downloads, preparation, hand-calculated statistics and analytic optimizer solutions/failures | `tests/unit/test_cli.py`, `tests/unit/test_data.py`, `tests/unit/test_preparation.py`, `tests/unit/test_statistics.py`, `tests/unit/test_optimization.py`, `tests/integration/test_pipeline.py` |
| Offline scheduling tests for exact windows, exchange timing, common universe/cap, validation failures and future-data mutation isolation | `tests/unit/test_walk_forward.py` |
| Offline bundle round trips for all three scheduled strategies, invalid contracts and hand-worked ledger reconciliation | `tests/unit/test_run_bundle.py` |

Usage is documented in [README.md](README.md), [docs/pilot-selection.md](docs/pilot-selection.md), [docs/market-discovery.md](docs/market-discovery.md), [docs/market-data.md](docs/market-data.md), [docs/statistics.md](docs/statistics.md), [docs/optimization.md](docs/optimization.md), [docs/walk-forward.md](docs/walk-forward.md), [docs/run-bundles.md](docs/run-bundles.md), [docs/reference-replay.md](docs/reference-replay.md) and [docs/cpp-replay.md](docs/cpp-replay.md). The `prepare` and `report` CLI commands do not exist yet. The Python `replay` CLI validates research bundles and invokes the implemented C++ request CLI.

**Completed statistics task:** `estimate_statistics(training_returns)` uses only the supplied chronological return window. Sample covariance uses N−1; Ledoit–Wolf uses scikit-learn's centered N-denominator empirical covariance, with common scaling before shrinkage and restoration to daily units to keep fourth moments representable. `validate_covariance` checks labelled matrices and returns the 2-norm condition number. Symmetry errors and negative eigenvalues are tolerated only up to `1e-10 * max(diagonal variance)`; no matrix repair is performed. Singular sample covariance is accepted as a diagnostic, with infinite or very large finite condition numbers. Tests cover known Pearson/sample results, independently hand-calculated partial shrinkage, preparation integration, return-scale invariance, singular inputs and distinct validation failures.

**Completed optimization task:** `minimum_variance(covariance, max_weight=1.0)` accepts either daily covariance estimator, preserves labels and solves the fully invested long-only problem. The real finite cap must be in `(0, 1]`; `asset_count * max_weight < 1` fails before solving. SLSQP starts from equal weights with an objective scaled by the largest variance, an explicit gradient, `ftol=1e-12` and a 1000-iteration limit. Independent output checks enforce dimensions, real finite weights and budget/bound residuals within `1e-8`. Results include recomputed daily variance, solver diagnostics, iteration count, condition number and residuals. Singular PSD inputs are accepted without jitter or a uniqueness guarantee. Accepted roundoff, including tiny near-zero negative quadratic values within the covariance tolerance, is reported without repair. Failed solves and invalid outputs raise `OptimizationError`; no fallback is substituted. Tests cover analytic optima, active bounds, infeasibility, false-success invalid output, both estimators, label order, gradients and common positive scale invariance. See the API documentation for numerical limitations.

**Completed scheduling task:** `generate_target_schedule` accepts daily returns, an exchange calendar, explicit Python-date valuation/evaluation boundaries and a common cap. It validates the whole panel, calendar continuity, boundary sessions and the immediately following first evaluation session. Initial and actual exchange month-end signals use exactly 252 returns through the signal close; an initial month end is deduplicated, and a truncated final month never becomes a false month end. Each `SignalTargets` holds shared signal/execution dates and training start, full statistics, both minimum-variance results and labelled equal weights in the declared asset order. Execution is at the next exchange-session close, including the final evaluation session when applicable; signals that would execute beyond the run are omitted. The first evaluation interval holds cash and new targets first earn the interval after execution. Estimation/solver failures include the signal date and return no partial schedule or fallback. Tests cover independent sample covariance checks, exactly 252/insufficient observations, holiday/month-end timing, matched strategies, run-end limits, validation and unchanged past estimates/weights after mutation of all future returns. The API performs no file I/O, holdings replay, costs or capital resets.

**Completed run-bundle task:** `write_run_bundle` exports one scheduled Ledoit–Wolf, sample or equal-weight strategy, evaluation returns and per-signal diagnostics. `load_run_bundle` also accepts explicit fixed targets for fixtures. Version 1 requires complete ordered calendars and target vectors, independently derived next-session executions, validated covariance/objective/residual diagnostics, exact file hashes, a configuration digest and declared source/software/universe/holdout records. The writer validates before creating files, refuses existing paths and writes the manifest last. It performs no network access, replay, weight repair or implicit target generation. External source hashes identify caller-retained snapshots; they do not authenticate those sources or prove holdout discipline. The normative contract is `contracts/run-bundle-v1.md`. `tests/fixtures/tiny_accounting/` supplies invented returns/targets and rationally derived expected equity, holdings and trades, including initial cash, entry costs, both sides of a rebalance, drift and no terminal liquidation. These are expected ledgers, not engine output or strategy-performance evidence.

**Completed reference replay task:** `tests.reference_replay.replay_bundle(Path)`
loads validated version-1 inputs and returns a separate initial valuation plus
ordered equity, holdings and trade DataFrames. Existing holdings earn each
session's returns before next-close execution; cash and drift persist across
signals, entry costs are charged, and no terminal liquidation occurs. Brent's
bracketed method solves the fee equation in normalized post/pre-equity units
with absolute/relative root tolerances `1e-14`. Actual trade costs, cash,
exposures and equity are independently reconciled within
`1e-8 + 1e-10 * max(abs(a), abs(b))`. Input target residuals are preserved, never
clipped or normalized; post-trade target matching uses absolute `1e-8`.
Accepted negative exposure/cash roundoff is limited to `1e-8 + 1e-8 * equity`,
separate from the stricter accounting equality tolerance. Invalid/nonfinite or
unreconciled state fails with the session, without a partial result or fallback.
All assets appear in daily holdings and scheduled trade vectors, including
zeros. This is an independent test oracle, not a production Python simulator.
See `docs/reference-replay.md` for the API, numerical limitations and evidence.

**Priority update (2026-10-21): market-sourced universe expansion.**
[UNIVERSE_EXPANSION_PLAN.md](UNIVERSE_EXPANSION_PLAN.md) defines the staged work.
Phases 1–3 are complete: directory discovery, a frozen real 30-security pilot,
and matched broader development baselines are verified above. The existing
Python reference supports exploratory runs; C++ replay is now implemented and verified on offline fixtures. Historical eligibility/selection mechanics are implemented on synthetic inputs;
real historical evidence and final evaluation remain separate gates.

**Implementation priority (user clarification, 2026-10-21):** build the reusable
backtesting/testing foundation before performance tuning. Keep the frozen 30
securities, existing AAPL/MSFT artifacts and reserved 2025 holdout unchanged.

**Next concrete task: select an accessible historical source and its format.**
The implementation checks and source-documentation assessment are recorded in
[historical-source feasibility](docs/historical-source-feasibility.md). Real
source access remains unconfirmed. After that decision, implement a development-only
adapter with explicit identities, availability, missing-code and payment timing
mappings; verify IPO, rename, suspension and terminal-event cases. Separate
supported cases from unknown/vendor-delayed records and unsupported corporate
actions. Do not acquire reserved observations, consume the actual final claim or
tune the frozen pilot during this work.
Real evaluation requires an explicit source/procedure decision after development;
synthetic correctness evidence does not resolve that research gate.

**Separate research gate: Phase 4 historical-source feasibility.**
As-of membership, permanent identities/symbol changes, listings/suspensions,
exits and delisting/terminal-return treatment remain required before historical
eligibility claims. Do not substitute survivors, fabricate returns or claim that
current-directory screening removes bias. This source decision need not block
offline engine/orchestration groundwork.

**Research direction clarification (2026-10-21):** the user wants to supply many
candidate stocks and investigate sets of stocks to combine, then optimize the
weights within those sets. AAPL/MSFT is a mechanics demonstration only; do not
generalize strategy quality or select a weight cap from that pair. Use the
long-only, fully invested `max_weight=1.0` baseline for the next experiment;
existing 60%-cap snapshots/runs remain historical artifacts and must not be
overwritten. This changes the next experiment's intended configuration, not the
already saved bundles. Defer cap comparison and procedure selection until a
broader research universe and evaluation protocol have been declared.

The reference replay must support arbitrary asset counts, including zero target
weights and trades out of assets when the selected set changes. Verify accounting
on small examples before evaluating a declared broader fixed-universe baseline.
The subsequent selection layer must choose candidate sets separately inside each
training window, then optimize their weights and evaluate the entire procedure
on subsequent sessions after costs. Compare against equal weighting and
minimum variance over the full candidate universe on matched dates; low training
correlation alone is not an out-of-sample success criterion. Record all searches,
avoid choosing sets using future outcomes, and keep final holdout data separate.
A deterministic subset selector is now implemented and synthetically verified;
a broadly validated investment strategy is not established.
The fixed broader universe and development protocol are verified above;
real historical source/terminal-outcome support and any new subset procedures
remain to be established; do not freeze a strategy from the two-stock diagnostics.

**Remaining work and blockers:** the market pilot is frozen and source-replay
verified, and the Phase 3 broader baseline comparison is complete. Historical
source evidence and supported vendor/outcome coverage remain gates for real retrospective
eligibility; the mechanics and synthetic selection/freeze integration are implemented. Current directory data cannot support historical
membership or delisting claims; broader data usage rights need separate review.
Offline orchestration, explicit lifecycle accounting and lifecycle-aware research
adapters are implemented; real source feasibility is the next research gate.
The reference's continuous accounting and future-return isolation are verified
on synthetic inputs; native accounting, output parsing/status and the replay CLI
are now implemented, along with guarded offline orchestration and descriptive
summaries. Plotting and richer reporting remain planned. The low-level
statistics and optimizer APIs remain caller-controlled; the scheduler enforces
252-return windows and calendar completeness. Section 5 defines the methods, and
section 12 lists broader test requirements. No broadly validated investment
strategy has been established. The original preparation/diagnostic artifacts
remain unchanged; their development bundles have now been replayed as described
below. The final holdout remains reserved.

**Exploratory development reference replay (2026-10-21):** replayed the existing
AAPL/MSFT bundles over 2021-01-04 through 2024-12-31: 1,005 sessions and 48 signals
per strategy, USD 100,000 initial cash, the saved 60% cap and 10 bps per side.
No targets were regenerated or parameters selected. Final net equity is
USD 194,681.85 for Ledoit–Wolf, 194,395.72 for sample covariance and 202,736.49 for
equal weighting (net total returns 94.68%, 94.40% and 102.74%). Annualized net
volatility is respectively 24.1173%, 24.1248% and 24.1146%, using sample daily
standard deviation times sqrt(252). Maximum drawdowns including initial capital
are 32.7987%, 32.8493% and 31.8991%; currency fees paid are 404.28, 414.67 and
255.14. Equal weighting ended higher with essentially identical volatility;
this selected pair supplies no broader strategy or cap conclusion.

Saved the reproducible script, settings, hashes, summaries, complete ledgers
and matched zero-cost replays under the Git-ignored
`runs/reference-replay-aapl-msft-development-v1/`; use `results-verified/` for
continuation. Source snapshot/bundle hashes, exact development return agreement,
all six replays' ledger reconciliation, saved-result verification and unchanged
original inputs were checked. The script's lint/format checks pass. No production
code changed; the last application-suite checkpoint remains 284 passing tests.
The 2025 holdout was not replayed or used for tuning. C++ parity remains
unimplemented; these reference results do not establish production-engine
correctness or a successful investment strategy.

**Exploratory optimization diagnostic (2026-10-21):** ran the verified local
`data/yahoo/smoke-2024-01` AAPL/MSFT snapshot through statistics and both optimizers
with a 60% cap. Its 21 prices yield only 20 daily returns (2024-01-03 through
2024-01-31), so this is a same-window diagnostic, not the 252-observation rolling
strategy or an out-of-sample result. Ledoit–Wolf targets approximately
40.94%/59.06%, sample targets 40%/60%, versus equal weights 50%/50%; correlation is
approximately 0.6274. Saved the rerun script, source identity, return window,
matrices, solver diagnostics and results under the Git-ignored
`runs/optimization-smoke-2024-01-v1/`. Source verification and script lint/format
checks passed. This does not evaluate replay, execution costs, a holdout or
investment performance; reference replay remains the next implementation.

**Accepted development scope:** Yahoo Finance, a declared fixed universe, one calendar/currency, and survivorship/selection bias accepted and labelled. Keep downloaded data out of Git. Permanent asset IDs, point-in-time membership and delisting treatment are still future work.

**Longer-history preparation (2026-10-21):** retained AAPL/MSFT and declared the
protocol before acquisition in
`runs/history-aapl-msft-2020-2025-v1/protocol.json`. Downloaded the inclusive
2020-01-01 / exclusive 2026-01-01 request to
`data/yahoo/aapl-msft-2020-2025-v1/`: 1,508 complete price sessions from 2020-01-02
through 2025-12-31, producing 1,507 daily return observations. Initial training is
2020 (252 returns through the 2020-12-31 valuation); development evaluation is
2021-01-04 through 2024-12-31 (1,005 sessions). Reserved 2025-01-02 through
2025-12-31 (250 sessions) as the final holdout before downloading. Holdout schema
and calendar coverage were validated; no holdout strategy performance was
inspected or used for tuning. A final evaluation still requires a frozen,
verified procedure.

Generated and reloaded Ledoit–Wolf, sample and equal-weight development bundles
under `runs/history-aapl-msft-2020-2025-v1/{ledoit_wolf,sample,equal_weight}/`, each
with 48 initial/month-end signals and 252-return training windows. Common settings
are a 60% target cap, USD 100,000 initial capital and 10 bps per side; costs are
recorded inputs, not simulated results. Snapshot checksums, full exchange calendar,
return validation, actual development scheduling and all three bundle round trips
passed; `validation.json` records counts and verification. Data and generated
bundles remain Git-ignored local artifacts. This two-stock development case does
not replace the intended broader MVP universe. No source code changed in this
preparation task; reference replay remains the next implementation needed before
measuring net performance.

**252-return optimization rerun (2026-10-21):** reran the single-window comparison
on the initial declared training window, 2020-01-03 through 2020-12-31, keeping
the 60% cap and the 2025 holdout reserved. Both Ledoit–Wolf and sample solutions
allocate approximately 40% AAPL / 60% MSFT, versus the equal-weight 50% / 50%.
Under the common Ledoit–Wolf covariance model, estimated daily volatility is
approximately 2.6764% for the optimized allocations and 2.6867% for equal weights.
These are fitted risk estimates on the training window, not future realized risk
or net performance; the previous 20-return diagnostic covers a different period.
Saved the rerun script, full input provenance, 252 returns, matrices and solver
results in `runs/optimization-252-aapl-msft-2020-v1/`. The saved CSVs reproduce
exactly; allocations match the initial targets in the development bundles and
the analytic capped two-asset solution. Sample covariance and reported risk
values were independently checked. Script lint/format and diff whitespace checks
pass. Reference replay remains the next implementation.

For a new agent: read `AGENTS.md`, this progress section and the relevant methodology sections, then inspect the owning modules and tests before changing code. The milestone table in section 11 is the broader roadmap; partial data-preparation work does not mean its full simulation milestones are complete.

## Getting started (available now)

Prerequisites: [uv](https://docs.astral.sh/uv/getting-started/installation/), Python 3.13, CMake 3.20+, and a C++17 compiler. The `.python-version` file selects Python 3.13; uv can install it if needed.

```bash
uv sync --locked
uv run portfolio-lab --help
uv run portfolio-lab --version
uv run pytest
uv run ruff check .
uv run ruff format --check .

cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build
./build/portfolio_sim --version
ctest --test-dir build --output-on-failure
```

`uv sync` creates the local `.venv` and installs NumPy, pandas, SciPy, scikit-learn, matplotlib, yfinance, and exchange-calendars, plus pytest and Ruff for development. `uv.lock` records the resolved versions; commit it when updating dependencies. To add a dependency, use `uv add PACKAGE` (or `uv add --dev PACKAGE` for development tools).

The Python package lives in `src/portfolio_lab/`, and the C++ executable starts in `cpp/src/main.cpp`. The Python CLI supports `download`, `replay`, `experiment`, help and version output; preparation, statistics, optimization and scheduling APIs are used directly from Python. The C++ CLI supports help/version and versioned native replay requests. Its numerical library, separate file adapter and offline tests are implemented; pinned vendored parser/hash headers support offline builds. Keep local market data in `data/` and generated run bundles in `runs/`; both are ignored by Git, along with environments, builds, and credentials. Offline test fixtures belong in `tests/fixtures/` so they can be committed.

## 1. Project idea

Given historical data for a defined universe of stocks, the system will:

1. Validate and align market data.
2. Measure return correlations and estimate covariance.
3. Calculate portfolio weights using only information available at each decision date.
4. Pass those weights to a C++ engine that simulates holdings, rebalancing, and costs.
5. Compare the resulting portfolios with simple baselines in Python.

The central research question is:

> Can a constrained, covariance-based portfolio reduce out-of-sample risk relative to equal weighting, without excessive concentration or trading costs?

Success means building a reproducible, correct experiment and explaining its results. Beating a benchmark is an empirical outcome, not a completion requirement.

### Why correlation matters

For two assets, portfolio variance is:

```text
Var(portfolio) = w1² × σ1² + w2² × σ2² + 2 × w1 × w2 × ρ12 × σ1 × σ2
```

Here, `w` is portfolio weight, `σ` is return volatility, and `ρ` is return correlation. Lower correlation can improve diversification, but asset volatility and portfolio weights still matter. The lowest-correlation pair is not automatically the lowest-risk portfolio.

Analyze **returns**, not correlations between raw price levels. Correlation measures co-movement; it does not establish causation, predict profitability, or demonstrate cointegration. This project constructs portfolios rather than assuming that two price series will converge.

## 2. Goals and boundaries

### Goals

- Learn practical financial statistics, constrained optimization, and experimental design.
- Build a useful C++17 project around accounting, state transitions, numerical precision, and tests.
- Keep a clear boundary between Python research and C++ simulation.
- Make every reported result reproducible from a saved configuration and data snapshot.
- Explain diversification through correlation plots, risk contributions, and observed portfolio behavior.

### MVP scope

| Item | Initial choice |
|---|---|
| Universe | Planned 30-stock pilot selected from a market directory by declared rules; fixed membership for the first broader baseline; see `UNIVERSE_EXPANSION_PLAN.md` |
| Market | One exchange calendar and one currency |
| Data | Daily close-to-close total returns derived from consistently adjusted closing prices |
| Portfolio | Long only, fully invested after deployment, fractional exposures |
| Main strategy | Constrained minimum variance using shrinkage covariance |
| Rebalancing | Monthly; signal at month-end close, execution at the next trading session's close |
| Estimation window | Trailing 252 daily returns; require 253 price observations |
| Constraints | Weights sum to 1; initial expansion baseline uses `max_weight=1.0`; additional concentration caps remain deferred |
| Costs | Configurable proportional cost on both purchases and sales; initial illustrative case: 10 basis points per traded notional |
| Starting capital | 100,000 units of the selected currency |
| Evaluation | Chronological development period followed by a locked final holdout |
| Outputs | Net equity, returns, allocations, trade ledger, risk metrics, comparison report |

These values are starting experiment settings, not calibrated investment recommendations. The cap must be feasible: with `N` assets and a common cap `u`, require `N × u >= 1`. A two-asset demonstration therefore needs a different cap, such as 100%.

### Outside the MVP

Live trading, brokerage integration, short selling, leverage, taxes, integer share quantities, limit orders, intraday execution, machine learning forecasts, and searching thousands of assets for the best historical result.

## 3. Architecture and language responsibilities

```text
Market data provider / local files
                 |
                 v
PYTHON: download -> immutable snapshot -> validation -> return panel
                 |
                 v
PYTHON: walk-forward scheduler -> statistics -> optimization -> target weights
                 |
          versioned run bundle
      JSON manifest + CSV inputs
                 |
                 v
C++: validate -> replay daily returns -> rebalance -> charge costs -> ledgers
                 |
          CSV outputs + JSON status
                 |
                 v
PYTHON: reconcile -> calculate metrics -> visualize -> write report
```

| Responsibility | Owner | Reason |
|---|---|---|
| Data access and cleaning | Python | Convenient data tooling and provider adapters |
| Correlation and covariance | Python | NumPy, pandas, and scikit-learn |
| Optimization and scheduling | Python | SciPy and fast research iteration |
| Holdings, drift, fills, costs, daily replay | C++ | A focused systems-programming component with explicit state |
| Metrics and reports | Python | Easier analysis and visualization |
| Small reference simulator | Python, tests only | Independent oracle for C++ accounting and timing |

The C++ engine does not estimate covariance, select stocks, or choose weights. It consumes a deterministic schedule. Python does not silently replace C++ results when a simulation fails.

For this small daily-data MVP, Python may already be fast enough. The C++ component is justified by learning and a reusable simulation boundary. Any performance claim must be supported by a measured benchmark.

## 4. Data contract and quality policy

### Source data

Retain provider data unchanged in an immutable local snapshot. Store provider name, retrieval timestamp in UTC, requested dates, field definitions, currency, calendar, adjustment convention, and checksums. Keep credentials outside the repository.

Use one provider adapter initially; confirm its coverage, adjusted-price definition, usage rights, and redistribution rules before implementation. Tests and the public demo should run on synthetic or redistributable fixtures without network access.

### Canonical data rules

- Use stable internal asset IDs, with provider symbols mapped separately.
- Interpret dates as exchange trading-session labels, not UTC timestamps.
- Sort observations by session; reject duplicates, non-finite values, and nonpositive adjusted prices.
- Calculate simple returns: `r[t, i] = adjusted_close[t, i] / adjusted_close[t-1, i] - 1`.
- Store returns as decimals: `0.01` means 1%. Use simple returns for portfolio accounting; do not sum asset log returns as portfolio returns.
- Do not forward-fill missing prices or replace missing returns with zero.
- Establish the expected session calendar and requested date range before evaluation. A missing required asset/session is a validation error, not permission to silently drop that date.
- For the MVP, select a universe with adequate data before the evaluation begins. Reject incomplete evaluation data and explain why; do not remove assets based on their later outcomes.
- Fit covariance on the same complete observation matrix for all assets. Avoid pairwise deletion, which can produce an inconsistent covariance matrix.

Adjusted prices are used only to derive total-return series. The engine tracks synthetic fractional **total-return exposures**, not literal exchange shares. Dividends are represented through the adjusted return series; do not add them again as cash payments. This approximation does not model dividend taxes or reinvestment timing.

A universe chosen from today's surviving companies has survivorship and selection bias. Label it a **fixed-universe demonstration**. Claims about historical stock selection require point-in-time membership, delistings, symbol changes, and appropriate terminal returns. Vendor adjustments can also be revised: saved snapshots provide reproducibility, not a guarantee of point-in-time data availability.

## 5. Statistical and optimization methods

### Correlation analysis

Pearson correlation of daily returns over a supplied training window is available through the statistics API. Heatmaps, rolling correlations for selected pairs, and a table of low-correlation pairs with their individual volatilities remain planned.

Pair rankings are exploratory outputs, not an extra selection stage in the MVP. The optimizer uses the whole declared universe. If pair or subset selection is introduced later, rerun that selection inside every training window and validate the entire selection procedure out of sample.

### Covariance estimation

The statistics API implements sample covariance as a transparent diagnostic and **Ledoit–Wolf shrinkage** as the main estimator. Sample covariance uses N−1; shrinkage blends N-denominator empirical covariance with a scaled identity target. The official [LedoitWolf documentation](https://scikit-learn.org/stable/modules/generated/sklearn.covariance.LedoitWolf.html) defines the estimator and its shrinkage formula. See [docs/statistics.md](docs/statistics.md) for the available API and numerical validation policy.

All estimates use training data only. Check dimensions, finite values, symmetry, diagonal variances, and eigenvalues within numerical tolerance. Log the condition number. A zero-variance asset or materially indefinite covariance matrix requires an explicit error or documented policy, not an unnoticed repair.

Use daily covariance consistently. Annualize volatility for reporting with the declared convention of 252 trading sessions per year. Multiplying the complete covariance matrix by a common factor does not change pure minimum-variance weights.

### Primary objective

```text
minimize       wᵀ Σ w
subject to     Σ_i w_i = 1
               0 <= w_i <= max_weight
```

This avoids requiring an expected-return forecast in the MVP. It can still concentrate in historically quiet assets or lose money when correlations and volatility change.

The Python optimization API implements SciPy's constrained minimizer with `method="SLSQP"`, explicit bounds, and the budget equality. SLSQP supports these constraint types; see the [official SciPy minimize documentation](https://docs.scipy.org/doc/scipy/reference/generated/scipy.optimize.minimize.html). It supplies the analytic gradient and scales the covariance by its largest diagonal variance to avoid stopping on tiny daily variance values. See [docs/optimization.md](docs/optimization.md) for the available API, singular-input policy and numerical tolerances.

The API returns solver status, recomputed objective value, iteration count and constraint residuals; the run-bundle writer saves these with selected covariance estimates and input hashes. Returned weights are validated independently of the solver's success flag: absolute budget residual at most `1e-8`, bounds violated by no more than `1e-8`. Weights are never clipped or renormalized into a different solution.

An infeasible configuration or failed solve stops the run with its date and diagnostic. No implicit fallback to yesterday's weights. A future fallback policy must be specified, logged, and tested as part of the strategy.

### Comparisons

| Portfolio | Purpose |
|---|---|
| Monthly equal weight, `1/N` | Main baseline for the same universe |
| Equal-weight buy and hold | Shows the effect of rebalancing; weights drift after initial deployment |
| Sample-covariance minimum variance | Isolates the impact of shrinkage |
| Optional inverse-volatility weighting | Simple risk-aware comparator, subject to a defined cap policy |
| Optional broad-market total-return benchmark | External context; obtain consistent currency and calendar data |

All simulated portfolios use the same evaluation dates, starting cash, execution lag, and cost rules. Apply entry costs to buy and hold too. Optional baselines must satisfy their declared constraints; label differences rather than implying identical mandates.

## 6. Python/C++ interface: versioned files first

### Decision

Start with a standalone C++ executable invoked by Python through `subprocess.run(..., check=True)`. Exchange a JSON manifest and UTF-8 CSV files. This keeps the boundary inspectable and avoids Python extension packaging while the engine is being learned.

The engine should expose an ordinary C++ library function beneath its CLI:

```cpp
SimulationResult run_backtest(
    const ReturnPanel& returns,
    const TargetSchedule& targets,
    const SimulationConfig& config);
```

A later pybind11 adapter can call the same function. Do not duplicate the engine when changing transport.

### Run bundle

```text
runs/<run_id>/
  manifest.json
  returns.csv
  targets.csv
  estimates/             # Python diagnostics for each signal date
  results/               # Written by C++; new directory for each run
    status.json
    equity.csv
    holdings.csv
    trades.csv
  report/                # Written by Python after reconciliation
```

The input portion is implemented in Python. Native requests and results are
implemented in a new replay workspace; reusable reporting remains planned.
See [contracts/replay-v1.md](contracts/replay-v1.md) for its exact layout.
The normative [version-1 contract](contracts/run-bundle-v1.md) defines every
required manifest, CSV and diagnostic field and its validation. The complete
[tiny fixture manifest](tests/fixtures/tiny_accounting/input/manifest.json) is an
executable example with explicit fixed targets and a feasible two-asset cap.

The manifest records valuation/inclusive evaluation boundaries, ordered assets,
calendar/currency, capital, one-session execution lag, per-side costs, zero cash
return, cap, strategy/training/signal rules, file paths and hashes. Source snapshot
identity/metadata, configuration hash, software revision/source/lockfile hashes
and universe/holdout policy are required. Compiler/build details are recorded in native
engine results. Relative paths resolve against the manifest directory, not the
caller's working directory. The writer validates before writing, refuses existing
paths and writes the manifest last; incomplete runs cannot be loaded.

`returns.csv` — wide panel; row `d` contains the return from the preceding session's close to close `d`:

```csv
session,ASSET_A,ASSET_B
2024-01-31,0.01000000000000000,-0.00500000000000000
2024-02-01,-0.00200000000000000,0.00400000000000000
2024-02-02,0.00300000000000000,0.00100000000000000
```

`targets.csv` — one complete set of weights per signal date:

```csv
signal_session,asset_id,target_weight
2024-01-30,ASSET_A,0.60000000000000000
2024-01-30,ASSET_B,0.40000000000000000
```

The engine derives execution dates using the ordered validated session calendar, including the initial valuation session. It must reject unknown dates or assets, duplicate rows, incomplete weight vectors, non-finite numbers, infeasible weights, and signals whose execution falls beyond the run. It must not infer weights for omitted assets. Signal dates and execution dates are separate fields in output records.

Use an explicit CSV dialect: header required, comma delimiter, decimal point, no thousands separators, ISO `YYYY-MM-DD` dates, and standard CSV quoting. Use locale-independent parsing and round-trip double serialization, such as 17 significant digits. Asset IDs must be unique and match the manifest's column order exactly.

### Output contract (implemented native replay v1)

The normative [native replay contract](contracts/replay-v1.md) refines these
fields and the Python/calendar/C++ boundary. Python emits a validated request;
native code does not consume an unvalidated research manifest directly.

| File | Required fields |
|---|---|
| `status.json` | Schema/run IDs, success or failure, error code/message, processed sessions, input hashes |
| `equity.csv` | Session, equity before trades, costs, equity after trades, net daily return, gross traded notional, cash |
| `holdings.csv` | Session, asset ID, end-of-session exposure value, realized weight |
| `trades.csv` | Signal session, execution session, asset ID, pre/post exposure, signed traded notional, allocated cost |

`gross_traded_notional` means purchases plus sales, without halving. Allocate the common proportional fee to trades by absolute traded notional. Results use the same currency and asset order as the inputs. Keep the initial capital as a separate starting valuation so the first daily return includes entry costs.

Unknown schema versions and invalid input produce a nonzero process exit and structured error. Write a success status only after all output files are complete. Python refuses incomplete outputs, mismatched hashes, or a failed status. The engine must never overwrite an existing completed run.

## 7. Simulation semantics and accounting

### Daily event order

For session `d`:

1. Apply that session's close-to-close asset returns to exposures held after the preceding close. Cash earns the configured daily return, zero in the MVP.
2. Record equity before trades.
3. Execute targets generated at the close of the preceding trading session, if scheduled.
4. Deduct transaction costs and record end-of-session holdings and equity.
5. Calculate `net_return[d] = equity_after[d] / equity_after[d-1] - 1`.

A signal calculated using close `t` executes at close `t+1`. Its new holdings first earn asset returns over `t+1 → t+2`. Existing holdings earn the `t → t+1` interval. This conservative delay must be covered by a hand-calculated test.

At initialization, all capital is cash at the valuation-start close. The initial signal executes on the first evaluation session. The first evaluation interval therefore holds cash and incurs deployment costs at its end. All baselines follow the same convention; do not retroactively give them exposure before execution.

### Holdings drift

Between rebalances, update each exposure `h_i` by `h_i × (1 + r_i)`. Derive actual weights from the updated exposures and total equity. Do not reset weights every day unless a strategy explicitly requests daily rebalancing.

The weight cap constrains target allocations at execution. Market moves may push realized weights above the cap between rebalances. Show that drift in the report.

### Self-financing costs

Let `E_pre` be equity after returns but before trades, `h_i` the current exposure, `w_i` the new target, and `c = cost_bps_per_side / 10000`.

```text
post-trade exposure_i = w_i × E_post
trade_i               = post-trade exposure_i - h_i
cost                  = c × Σ_i |trade_i|
E_post                = E_pre - cost
```

Solve this scalar equation for `E_post` within `[0, E_pre]`, using a bracketed method and a scale-aware tolerance. This pays fees from available capital while attaining the fully invested target. Simply allocating 100% of pre-fee equity and then deducting costs would create a cash deficit.

Require `0 <= c < 1`, positive starting equity, and valid return inputs greater than `-1` for this adjusted-price MVP. Reject insolvency or material negative balances with a clear status. Permit only tiny numerical residuals; record reconciliation tolerances.

Costs apply to initial deployment and every rebalance. A flat market with no trades must preserve equity; a flat market with trades and positive costs must reduce it. The engine records marked-to-market terminal equity and does **not** liquidate at the end; label this convention in reports.

The proportional cost combines an assumed fee/slippage allowance. It does not model spread dynamics, liquidity, market impact, partial fills, or executable adjusted prices. Run cost sensitivity cases such as 0, 10, and 25 basis points per side without choosing the strategy from its final holdout result.

## 8. Time-series-safe walk-forward validation

### Separate estimation from evaluation

Use chronological data only. Do not shuffle observations or apply random train/test splits. [TimeSeriesSplit](https://scikit-learn.org/stable/modules/generated/sklearn.model_selection.TimeSeriesSplit.html) documents the future-to-past leakage problem and provides ordered splits. The project's calendar-aware signal/execution scheduler is available through [docs/walk-forward.md](docs/walk-forward.md); continuous holdings replay is available in C++ with Python input/output validation, while the independent Python reference remains tests-only.

1. **Define the universe and protocol.** Record the calendar, return convention, training window, cap, rebalancing rule, cost cases, baselines, and primary evaluation measure before the final evaluation.
2. **Reserve the final holdout by date.** A practical starting plan is at least five years of data with the final 12 months reserved, provided sufficient training history remains. Choose explicit boundaries once, before inspecting holdout results.
3. **Develop on the earlier period.** Use chronological rolling evaluations within development data. Keep the initial parameter set small; record every configuration tried, including disappointing results.
4. **Freeze the procedure.** Lock code, configuration, universe policy, metrics, and data snapshot before running the final holdout.
5. **Run the holdout once.** Apply the locked procedure sequentially and report it alongside development results. Any subsequent tuning turns that holdout into development data and requires new unseen data for a fresh final claim.

### At each monthly signal close `t`

```text
training returns:      t-251, ..., t       (252 observations)
fit covariance:        training returns only
optimize target:       using that covariance and fixed constraints
execute:               close of next trading session t+1
new holdings earn:     returns beginning with t+1 -> t+2
```

Every transformation that learns from data—including scaling, asset filtering, clustering, and covariance estimation—belongs inside the training window. Do not compute a full-history matrix and slice its optimized weights afterward.

Later holdout signals may use **already observed earlier holdout returns** in their rolling window. That is valid sequential refitting under a frozen rule; manually changing parameters after seeing holdout performance is not.

Adjacent walk-forward windows may share training observations. Evaluation sessions must appear exactly once in the stitched equity curve. Carry holdings and cash continuously between evaluation blocks; do not reset capital or grant a free rebalance at each boundary. Build block summaries from the same continuous ledger.

If hyperparameter tuning is added, perform inner chronological validation using data available before each outer evaluation block. Forward-looking labels or overlapping multi-session targets require purging overlapping samples and an appropriate gap. One-day realized returns and backward-looking covariance do not automatically need an arbitrary gap, but execution lag remains mandatory.

### Leakage acceptance test

Change every observation after a chosen signal date. The weights generated on or before that date must remain identical within tolerance. Separately verify that changing a return cannot affect portfolio equity before that return's session.

## 9. Risk metrics and reporting

Calculate headline metrics from **net** daily returns over identical evaluation dates. Include the initial capital when computing growth and drawdown. Also show costs and a matched zero-cost simulation so their effect is visible.

Let `T` be the number of evaluated daily returns, `E_0` initial capital, `E_T` final equity, `r_t` net simple returns, and `x_t = r_t - rf_t`. Use `252` sessions/year consistently and disclose it as an approximation.

| Metric | Definition / convention |
|---|---|
| Total return | `E_T / E_0 - 1` |
| Annualized compound growth | `(E_T / E_0)^(252/T) - 1`; label the session-based annualization |
| Annualized volatility | Sample standard deviation of daily net returns × `sqrt(252)` |
| Sharpe ratio | `sqrt(252) × mean(x) / sample_std(x)` |
| Sortino ratio | `sqrt(252) × mean(x) / sqrt(mean(min(x, 0)^2))`; zero-excess-return target |
| Maximum drawdown | Maximum of `1 - E_t / running_peak(E)`; report as a positive loss magnitude |
| Drawdown duration | Longest observed spell below the prior peak; report unrecovered spells as ongoing |
| Historical 95% VaR | 95th percentile of daily losses `-r_t`, using a documented nearest-rank convention |
| Historical 95% expected shortfall | Mean loss across the worst `ceil(0.05 × T)` sessions; report tail sample size |
| Gross traded fraction | Per rebalance: `Σ abs(trade_i) / E_pre`; report sum and average |
| Trading costs | Currency total, plus sum of `cost / E_pre` in basis points; distinct from a return difference |
| Concentration | Maximum weight and effective holdings `1 / Σ w_i²` |
| Estimated risk contributions | `RC_i = w_i × (Σw)_i / sqrt(wᵀΣw)` at each signal; shares are `RC_i / estimated_volatility` |

Risk contributions use the training covariance and target weights; label them as estimates. They sum to estimated portfolio volatility and may include negative contributions. They are distinct from realized out-of-sample risk.

For the MVP set `rf_t = 0` explicitly and label Sharpe/Sortino as using a zero risk-free assumption. A later rate series must be converted to the correct daily accrual convention and aligned without future information. Cash yield and the reporting risk-free rate are separate settings.

Undefined ratios, insufficient observations, or zero denominators produce `N/A` with a reason. Do not turn them into zero or infinity. Tail metrics are descriptive historical estimates; show the small number of tail observations. Annualized ratios do not establish statistical significance or account automatically for serial dependence.

### Required report

- Run ID, data provenance, universe, dates, model settings, and cost assumptions.
- One comparable strategy table with net growth, volatility, Sharpe, maximum drawdown, concentration, and traded fraction.
- Net equity curves and drawdown curves.
- Target and realized weight history, including cap drift.
- Training-window correlation heatmap and selected rolling correlations.
- Estimated versus subsequently realized volatility, with their respective windows clearly labeled.
- Results by chronological evaluation block, plus the final holdout separately.
- Cost sensitivity and weight stability; no ranking solely by the best Sharpe ratio.
- A short interpretation explaining where diversification helped, where it failed, and which assumptions limit the result.

Primary evaluation: final-holdout annualized volatility relative to the monthly equal-weight baseline. Always interpret that alongside net growth, drawdown, and concentration so a quieter but economically poor portfolio is visible. Avoid declaring success from one ratio or one short period.

## 10. Repository structure

The current layout is below. Folders marked reserved contain guidance README
files; native replay and guarded orchestration are implemented; richer reporting remains planned.

```text
corr-aware-portfolio-optimizer/
├── AGENTS.md
├── README.md
├── PROJECT_PLAN.md
├── pyproject.toml
├── uv.lock
├── CMakeLists.txt
├── .gitignore
├── configs/                   # Declared baseline experiment configuration
├── contracts/                 # Version-1 manifest/CSV/diagnostic specification
├── src/portfolio_lab/
│   ├── __init__.py
│   ├── cli.py
│   ├── run_bundle.py          # Versioned input writing/loading and validation
│   ├── replay.py              # Native invocation and result reconciliation
│   ├── commands/
│   │   ├── __init__.py
│   │   ├── download.py
│   │   └── replay.py
│   ├── data/
│   │   ├── __init__.py
│   │   ├── calendar.py
│   │   ├── discovery.py        # Current directories and validated snapshots
│   │   ├── preparation.py
│   │   ├── screening.py       # Classification evidence and activity validation
│   │   └── yahoo.py
│   └── research/
│       ├── __init__.py
│       ├── statistics.py
│       ├── optimization.py
│       ├── walk_forward.py
│       └── pilot.py           # Eligibility, ranking, snapshots and evaluation audit
├── cpp/
│   ├── include/portfolio/     # Typed replay inputs, ledgers and file adapter
│   ├── src/
│   │   ├── main.cpp
│   │   ├── replay.cpp
│   │   └── replay_io.cpp
│   ├── third_party/           # Pinned JSON/SHA headers and licenses
│   └── tests/                 # Pure numerical accounting/validation tests
├── tests/
│   ├── __init__.py
│   ├── reference_replay.py    # Independent tests-only accounting oracle
│   ├── test_reference_replay.py
│   ├── unit/                  # Focused module and CLI tests
│   ├── integration/           # Provider-to-portfolio pipeline tests
│   └── fixtures/              # Tiny accounting inputs and expected ledgers
├── examples/                  # Runnable invented pilot demonstration
├── notebooks/                 # Reserved: exploration, not production logic
├── data/                      # Local snapshots; ignored by Git
├── runs/                      # Generated run bundles; ignored by Git
└── docs/
    ├── pilot-selection.md
    ├── market-discovery.md
    ├── market-data.md
    ├── statistics.md
    ├── optimization.md
    ├── walk-forward.md
    ├── run-bundles.md
    ├── reference-replay.md
    └── cpp-replay.md
```

Git does not retain the ignored `data/` and `runs/` directories; create them locally
when needed. Import Python APIs from their owning `data` or `research` module;
CLI entry points are unchanged. Pytest discovers all tests under `tests/`
without additional configuration.

Planned additions include `engine_client.py`, `metrics.py`,
`reporting.py`, engine/cost headers and sources,
engine output contracts, demo/research configurations, and methodology and
experiment-log documents. Add these with their implementing task rather than
creating empty source files now.

Keep dependencies small: Python with NumPy, pandas, SciPy, scikit-learn, matplotlib, and pytest; C++17 with CMake, a maintained JSON parser, a small CSV reader, and Catch2 or another single test framework. Pin resolved versions when implementing. Keep the numerical engine independent of file parsing and visualization.

Use a Python environment/lockfile and pinned C++ dependencies. Do not commit API keys, licensed market-data dumps, generated build directories, or private run artifacts.

### Intended local workflow

These commands are a proposed developer interface and will become runnable as their milestones are implemented:

```bash
uv sync --locked
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build
uv run portfolio-lab prepare --config configs/demo.json --run-dir runs/demo-001
build/portfolio_sim --manifest runs/demo-001/manifest.json
uv run portfolio-lab report --run-dir runs/demo-001
uv run pytest
ctest --test-dir build --output-on-failure
```

The `prepare` command snapshots/validates inputs and generates signals. The C++ command runs only the simulation. The report command validates and reconciles outputs before calculating statistics. Demo configuration must use a local fixture, making this workflow possible without credentials.

## 11. Incremental milestones

Build a thin end-to-end path early, then improve the statistics. Each milestone should end in a demonstrable result.

| Milestone | Work | Exit criterion |
|---|---|---|
| 1. Contracts and tiny data | Define manifest/CSV schemas; create a two-asset synthetic panel and hand-worked accounting example | Invalid schemas are rejected; the timing and cost example is documented |
| 2. Python reference | Load fixtures, compute returns and a fixed target schedule, implement a deliberately simple reference replay | Hand-calculated equity, drift, and costs match |
| 3. First C++ vertical slice | CLI, typed state, daily replay, delayed rebalancing, cost solver, output ledgers | Python invokes C++; all ledgers match the reference on deterministic fixtures |
| 4. Research methods | Training-window statistics, covariance estimators, constrained optimizer, equal-weight baselines | Known covariance examples solve correctly; all weights satisfy constraints |
| 5. Sequential evaluation | Monthly scheduling, rolling estimation, continuous out-of-sample replay | Future-data mutation tests pass; each evaluation date appears once |
| 6. Real data adapter | Provider integration, provenance, calendar checks, immutable snapshots | Clean data bundle is reproducible; missing data fails explicitly |
| 7. Reporting and final experiment | Metrics, plots, experiment log, frozen holdout run, conclusions | A saved run reproduces the report and includes limitations |

Start with two assets and a few dozen artificial sessions. Expand to the declared 10–30 asset universe only after accounting and timing agree. Do not begin with a large stock screener or dashboard.

## 12. Testing and verification

### Python unit tests

- Returns from known prices, including adjustment-related fixtures.
- Calendar validation, duplicates, missing sessions, and symbol-to-ID mapping.
- Correlation/covariance shapes and basic known values.
- Optimizer feasibility, failure reporting, and independent output validation.
- Diagonal covariance with inactive bounds: weights proportional to inverse variance.
- Symmetric covariance with equal asset risk: equal weights are optimal.
- Metrics on flat, monotonic, and drawdown/recovery paths.
- Date-specific training windows and month-end scheduling across holidays.

### C++ accounting tests

- No trades and zero returns preserve initial wealth.
- A single funded asset matches its return path after the defined execution lag.
- Unequal asset returns produce weight drift between rebalances.
- A target cannot capture the interval ending at its execution close.
- Initial deployment and both sides of a rebalance incur the correct costs.
- The fee solver reconciles exposures, cash, equity, and target weights.
- Rebalancing to the current realized weights produces no trades or fees.
- Invalid assets, dates, weights, returns, and unsupported schemas fail clearly.
- End-of-run equity includes no unrequested liquidation.

### Integration and invariants

- Compare C++ and the independent Python reference on small deterministic and seeded randomized cases. Use the same contract but avoid sharing implementation logic that could reproduce the same bug.
- Compare daily equity, positions, trades, fees, and cash—not just final wealth.
- Proposed numerical rule: `abs(a-b) <= 1e-8 + 1e-10 × max(abs(a), abs(b))`; document any justified relaxation.
- Assert `equity = cash + sum(exposures)` and `E_post = E_pre - costs` at every step.
- Assert long-only exposures, finite state, and correct target weights after scheduled fills.
- Test that mutating future data cannot change prior signals or equity.
- Test that replaying one continuous run matches replaying adjacent chunks with complete state carried across the boundary.
- Verify that costs never increase same-day post-trade equity for a fixed pre-trade state.
- Check that the same saved inputs and build reproduce results within declared tolerance; do not require bit-for-bit identity across all compilers.

Run Python tests and CTest in CI, with compiler warnings enabled. Use address/undefined-behavior sanitizers in a development C++ build. CI uses local fixtures and does not require an API token.

Performance profiling comes after parity. Measure C++ replay separately from data loading, file exchange, Python optimization, and reporting; include an end-to-end measurement. A faster loop alone is not proof of a faster workflow.

## 13. Main tradeoffs

| Choice | Benefit | Cost or limitation |
|---|---|---|
| Python + C++ | Scientific workflow plus a substantial C++ learning project | More build, interface, and verification work |
| File-based interface | Easy debugging, reproducible bundles, independent processes | Serialization overhead and more disk I/O |
| Minimum variance | No expected-return forecast needed | Can favor low-volatility sectors and ignore return potential |
| Shrinkage covariance | Better-conditioned estimate | Introduces estimator assumptions; does not eliminate regime risk |
| Long-only capped weights | Clear, interpretable constraints | Can exclude useful hedges and force allocations |
| Fixed universe | Manageable first implementation | Cannot establish historical stock-selection performance |
| Daily total-return exposures | Simple portfolio accounting and dividend treatment | Does not model literal share-level execution |
| Monthly rebalance and delayed close | Clear timing and limited trading frequency | Trades react slowly and rely on simplified close fills |
| Complete-data policy | Avoids hidden imputations | Can make real datasets unusable until their gaps are resolved |

Historical correlations can rise during stressed periods, and covariance estimates are uncertain. Report deterioration and instability directly rather than treating the optimizer's objective value as a guarantee.

## 14. Future extensions, in priority order

1. **More reliable research data:** point-in-time universes, delisting treatment, multiple data checks, and explicitly handled corporate actions.
2. **Weight stability:** turnover penalties such as `λ × ||w - w_reference||₁`, sector caps, and rebalance thresholds. Define the reference weights and forecast trade timing before implementation.
3. **Alternative risk allocation:** risk parity, clustering, hierarchical risk parity, robust covariance, and downside-risk objectives, each evaluated with the same protocol.
4. **Train-only subset selection:** the user's intended research direction is to supply many candidate stocks and find sets to combine. After replay correctness and broader full-universe baselines, add an explicit selection layer inside each training window, followed by weight optimization. Candidate approaches such as low-correlation screening or clustering remain to be chosen and evaluated. Account for repeated searches, save chosen sets and zero weights for excluded assets, and compare with full-universe baselines. Do not generalize from the two-stock mechanics example or choose sets from later outcomes; defer cap tuning until this broader evaluation protocol is declared.
5. **Richer execution:** separate fees/spreads, integer shares, cash residuals, liquidity limits, and realistic prices. Add explicit dividend cash flows only when moving away from the synthetic total-return model.
6. **Multi-currency portfolios:** FX returns, base-currency accounting, and currency exposure reporting.
7. **Uncertainty analysis:** block-bootstrap intervals, regime breakdowns, sensitivity to training length, and an explicit record of all tested strategies.
8. **Faster integration:** pybind11 with contiguous arrays, explicit ownership/lifetime rules, and schema-equivalent parity tests. Profile before making this change.
9. **Expected-return models:** regularized mean–variance or other forecasts, introduced only with nested chronological validation and strong baselines.
10. **Interactive presentation:** a small dashboard over saved reports after the pipeline is reliable.

## 15. Definition of done

The MVP is complete when:

- A fresh checkout can build the C++ engine and run an offline synthetic-data demonstration.
- Python generates a valid walk-forward target schedule without using future observations.
- C++ simulates that schedule with documented holdings drift, execution delay, and self-financing costs.
- C++ matches hand calculations and the independent Python reference within tolerance.
- The declared universe can be evaluated against equal-weight and buy-and-hold baselines over identical dates.
- A saved run contains enough provenance to reproduce its inputs, weights, accounting, metrics, and plots.
- The final report separates development results from the locked holdout and states the data and execution limitations.

The final deliverable is a readable research repository with a reliable simulation engine and an honest result—even if equal weighting performs better.
