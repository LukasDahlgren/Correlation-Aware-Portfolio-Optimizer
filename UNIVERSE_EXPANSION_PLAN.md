# Market universe expansion plan

Date: 2026-10-21

Status: Phases 1–3 are complete and verified on 2026-10-21.
A real 30-stock pilot is frozen for 2023-12-29, with retained classification,
mapping/activity evidence and raw-source replay. It accepts current-list bias.
Matched 2024 broader baselines are verified with the Python reference; historical
source/terminal-outcome data coverage remains pending. Historical event mechanics,
bounded stock-set selection and freeze safeguards are implemented on synthetic data.
C++ replay and Python output validation are now implemented and verified on
offline fixtures; the Phase 3 market comparison remains its recorded reference run. See
[docs/market-discovery.md](docs/market-discovery.md) and
[docs/pilot-selection.md](docs/pilot-selection.md) for contracts and limitations.

## Objective

Build portfolios from a market-sourced candidate list instead of manually chosen
stock names. Separate three decisions:

1. **Discovery:** which securities does the source list?
2. **Eligibility:** which stocks meet the declared research and data rules?
3. **Portfolio construction:** which eligible stocks should be combined, and
   with what weights?

The user supplies the market, rules and research objective. The system produces
the stock names and allocations, with a record explaining every inclusion and
exclusion. A good backtest on AAPL/MSFT does not establish those rules.

```text
Market directory snapshot
        -> security classification and training-only eligibility
        -> mechanically selected broader pilot universe
        -> equal-weight and full-universe minimum-variance baselines
        -> train-only stock-set selection and weight optimization
        -> delayed execution, holdings drift and costs
        -> chronological comparison and a separately reserved final holdout
```

## Current foundation and limits

Available now: explicit-symbol Yahoo downloads, immutable snapshots with hashes,
validated adjusted returns, sample/Ledoit–Wolf covariance, minimum variance,
252-return monthly schedules, version-1 input bundles and a tests-only Python
reference replay. Reference ledgers match the hand-calculated fixture. Phase 1
adds validated Nasdaq Trader directory snapshots. Phase 2 adds classification,
training-only eligibility/ranking, frozen pilot snapshots and evaluation-data
audits. Phase 3 adds matched 2024 baseline comparisons and full reference ledgers.
The latest checkpoint is 917 passing tests, including the guarded experiment
command, eligibility, selection, freeze safeguards and native replay parity. Real pilot inputs, selection replay
and exploratory baseline accounting are verified; market performance of
correlation-based stock-set selection remains untested.

Lifecycle histories now integrate with all three strategies and guarded native
experiments. See [source feasibility](docs/historical-source-feasibility.md) for
the remaining real-data access, availability and terminal-payment requirements.

Matched dynamic-eligibility baseline groundwork is now implemented: an explicit
schema-2 freeze declares subset selection, equal weighting and full-eligible
Ledoit–Wolf minimum variance across all costs. Every cell shares candidate
eligibility, dates, training history and accounting assumptions, with independent
audits and complete native ledgers. Synthetic comparisons establish machinery,
not market performance. Original subset-only schema-1 records stay supported.

The Yahoo price downloader takes a supplied symbol list. It does not itself classify
ordinary shares, screen liquidity or reconstruct historical membership. The new
directory adapter discovers current listings only. The scheduler uses every column of a fixed, complete return panel.
It does not choose subsets or vary the eligible universe over time.

Version 1 can represent changing selected sets through zero target weights in
that complete panel. It cannot represent missing pre-listing prices or unknown
delisting returns. Returns must be greater than -1, so a total-loss terminal
return also requires an explicit contract change. Do not work around these
limits by filling missing returns with zero or silently deleting assets.

A separate lifecycle replay v2 now supports explicit prelisting nulls, source-
supported suspended marks, terminal cash payouts/losses and exact-zero absorbing
bankruptcy. All four native ledgers reconcile against independent hand examples
and the Python oracle. Lifecycle-aware training/selection and guarded experiment
integration are also implemented through explicit schema-2 requests and schema-3
accounting/history freezes. IPO history availability, monthly matched strategies,
terminal payouts, complete source regeneration and bankrupt metrics are audited.
Neither this contract nor synthetic evidence supplies real historical coverage.
See [docs/lifecycle-replay.md](docs/lifecycle-replay.md).

## Initial working settings

These are proposed engineering defaults for a pilot, not calibrated investment
rules. Record the final values before inspecting the broader experiment's
performance.

| Setting | Initial plan |
|---|---|
| Market | US-listed ordinary common shares, USD; start with supported NYSE/Nasdaq listings |
| Calendar | One declared calendar, initially XNYS; verify supported listings' session compatibility |
| Discovery source | Official Nasdaq Trader directory files for Nasdaq and other exchange listings |
| Pilot size | 30 eligible stocks, chosen mechanically rather than by names or future returns |
| Pilot ranking | Descending trailing median daily traded-value proxy over 60 sessions, through the initial decision close |
| Ties | Deterministic exchange/symbol ordering, recorded with the ranking |
| Price history | At least 253 consecutive valid price observations for 252 training returns |
| Statistical window | 252 daily returns through each signal close |
| Rebalancing | Initial allocation, then exchange month ends; execution at next session's close |
| Weight baseline | Long only, fully invested, `max_weight=1.0`; no additional concentration cap |
| Costs | Matched 0 and 10 bps per side, including initial deployment |
| Replay | C++ replay with verified offline ledger parity; Python reference remains the independent oracle |

The directory source is a discovery input, not proof of ordinary-share status or
historical availability. The traded-value proxy needs compatible price/volume
definitions before use. A minimum liquidity threshold, if added, must be fixed
in the protocol before performance inspection. Do not tune it to this pilot.

## Phase 1: market discovery and snapshot validation — completed

Read the official directory formats and confirm access/usage conditions. Save
the exact downloaded bytes, retrieval time in UTC, source timestamp, URLs,
parser version and file checksums in a new local `data/` snapshot. A timestamp
in a current directory is not historical membership evidence.

Normalize exchange, source symbol, security name, ETF/test flags and all other
classification evidence actually supplied. Keep provider-symbol mapping
separate from source identifiers. Record unknown fields explicitly; do not
pretend that a ticker is a permanent security identifier.

Validate headers, required values, duplicate/conflicting identities and source
timestamps. Recognize documented footer rows explicitly. Reject malformed
content and incomplete snapshots, with file/row context. Do not silently skip
unparseable securities or repair symbols through guessed substitutions.

Deliverables:

- A focused discovery adapter and loader, following the existing `data/` layout.
- A documented snapshot format with raw sources, normalized records and hashes.
- Offline synthetic fixtures for both directory formats; no credentials needed.
- Tests for parsing, footer handling, duplicate/conflicting rows, malformed
  fields, timestamp handling, deterministic order and checksum validation.

Completion: an invented directory fixture round-trips deterministically; changed
source bytes fail validation; unknown classifications are preserved. Document a
real-source smoke check when access is available. Do not download a large price
universe, rank stocks or create a new CLI command in this first task.

Implemented by `src/portfolio_lab/data/discovery.py` with invented fixtures in
`tests/fixtures/directories/` and tests in `tests/unit/test_discovery.py`.
Deterministic round trips, raw-byte changes, malformed/conflicting inputs and
unknown classification evidence are verified. The live source smoke check
saved and reloaded 13,293 records; this does not establish eligibility or
historical membership. Source metadata keeps the footer timezone unknown.
No new CLI, ranking or price acquisition was added. Usage scope and remaining
rights questions are documented in the discovery guide.

## Phase 2: training-only eligibility and a reproducible pilot — complete

First establish a classification source/policy. ETF=false alone does not prove
ordinary common shares. Exclude test securities and unsupported types such as
funds, preferred shares, warrants, units and depositary receipts under explicit
rules. If the source cannot establish a required classification, record it as
unknown and ineligible, with the reason.

For each classification-eligible candidate, obtain only the history needed at
the initial decision date for screening. Check currency, calendar, finite
positive prices, sufficient consecutive training history and usable activity
data. Log data-fetch failures separately from rule-based exclusions. Declare
retry/batching limits and cache source responses; never quietly substitute a
different provider or drop failures from the candidate audit.

Compute the 60-session median traded-value measure using data through that
decision close. Use provider traded value if available, or a documented
price-times-volume proxy with verified compatible adjustment conventions.
Do not assume adjusted close times an arbitrary volume series is consistent.
Require a finite positive ranking value. Select the top 30 eligible candidates
using the declared tie rule; fail clearly if fewer than 30 qualify.

Freeze that pilot's membership before evaluating it. Only then obtain its
evaluation data. Missing later data must fail the run and be recorded; do not
replace the affected company with the next-ranked survivor. A failed download
is not a zero return or permission to remove a difficult historical outcome.

Completion: save all discovered candidates, classification evidence, each
eligibility decision/reason, ranking values, selected IDs, decision dates, source
hashes and configuration. Rerunning the same inputs selects the same stocks.
Mutating observations after a decision must not alter its eligibility/ranking.
This phase needs an explicit eligibility API and activity-data support; these
are now available through the separate screening/pilot APIs. The adjusted-price
loader alone still does not satisfy that activity contract.

Implemented in `data/screening.py` and `research/pilot.py`: conservative explicit
OpenFIGI classification, source-to-provider mapping evidence, 253 consecutive
prices, 60-session activity median, deterministic ranking, cached source/audit
snapshots and frozen-membership evaluation-data failures. The offline example
audits 40 invented records and freezes 30, with reproducible hashes and future-data
isolation tests. Fetch errors block the whole pilot; rule exclusions remain
distinct and audited. No minimum liquidity threshold was introduced.

The real pilot is complete: `data/market_pilot.py` acquired and verified the
current directory's OpenFIGI v2 classifications and Yahoo identities/activity.
A protocol saved before bulk prices fixed decision 2023-12-29, 253 training
prices and 60 activity sessions, ranking/ties, request limits and accepted
current-list bias. The frozen 30 names and every candidate audit replay from
retained source bytes. One failed batch was preserved and recovered separately;
there are no unresolved acquisition failures. No evaluation performance or
reserved 2025 daily observations were used. See
[the acquisition guide](docs/market-pilot-acquisition.md) for actual counts,
local artifact paths, source evidence and reproducible commands.

## Phase 3: broader fixed-universe baselines — complete

Declare a fresh experiment protocol before inspecting results: source identity,
dates, universe policy, eligibility/ranking rules, settings, primary metrics and
final holdout boundaries. Keep the existing AAPL/MSFT artifacts unchanged.

Use the same 30-stock complete panel, evaluation dates and accounting rules for:

- Monthly equal weighting of the entire pilot universe.
- Ledoit–Wolf minimum variance over the entire pilot universe.
- Sample-covariance minimum variance as a diagnostic comparator.

Keep the frozen 30 securities throughout baseline development. The pilot contains
29 companies, including both Alphabet share classes. Its size is an engineering
scope decision, not a performance finding. Test larger universes later under a
separately declared protocol; do not change membership to improve these results.

Use `max_weight=1.0` as the initial baseline. Record concentration rather than
assuming that more candidate stocks automatically creates diversified weights.
Continue to defer cap tuning.

Replay each strategy at the declared costs and at zero cost. Compare net growth,
realized volatility, drawdown, fees, turnover and concentration. Save target and
realized weights, full ledgers, source/configuration/code hashes and failures.
Annualized metrics use the project's documented 252-session convention.

Completion: reproducible matched-date comparisons and verified accounting, with
limitations stated. A successful investment result is not an exit criterion.
The reference remains a tests-only oracle; experiment scripts may invoke it
without turning it into the production Python simulation architecture.

Implemented checkpoint: a predeclared 2024 experiment over the frozen 30 securities
completed all six strategy/cost combinations across 252 sessions and 12 signals.
At 10 bps/side, equal weight / Ledoit–Wolf / sample had net growth of 37.85% /
18.11% / 17.00%, annualized volatility of 16.76% / 8.99% / 8.92%, and drawdowns
of -12.26% / -5.54% / -4.88%. Minimum-variance weights were more concentrated.
Raw-source, target and full-ledger/metric replay are verified. These results
remain a current-list-biased development observation, not a strategy-success
claim. No cap/subset tuning or reserved 2025 daily observations were used.
See [docs/pilot-baselines.md](docs/pilot-baselines.md) for protocol, metrics,
provenance, limitations and reproducible stages. C++ parity is now independently
verified on offline fixtures; the recorded market outputs were not rerun.

## Phase 4: historical eligibility and data-contract requirements — mechanics verified; real source gate pending

Separate a current-list demonstration from historical stock-selection evidence.
For credible retrospective selection, establish membership, security identity,
listings, symbol changes and delisting treatment as of every decision date.

Current-directory data may bootstrap the mechanics, but that retrospective pilot
must be labelled as having survivorship/selection bias. Do not claim that
training-only calculations remove a future-informed starting universe.

Before a historical test with changing eligibility, resolve unavailable returns
for held assets, tradability, terminal outcomes and newly listed securities.
Define state transitions and any versioned data-contract changes with tests.
Do not remove held stocks when data disappears, grant a free exit or fabricate
returns for dates before listing. If adequate historical data cannot be sourced,
keep historical claims blocked and use a clearly labelled demonstration or
collect dated snapshots for future prospective evaluation.

Completion: an explicit supported data policy, tested synthetic listing/exit
cases and a source that supports the intended claim. Do not infer historical
membership from today's directory or a full-period successful-download list.

Implemented mechanics: versioned as-of events and held-position guards now cover
synthetic listings, renames, suspensions, membership changes and exits. Stable IDs
are separate from ticker attributes; effective and known-at dates remain distinct.
Unknowns/conflicts and unsupported held outcomes fail. No real historical source
coverage is claimed. The separate lifecycle-v2 accounting contract now defines
nullable prelisting observations, explicit suspension marks, net settlements and
absorbing bankruptcy with native/Python ledger parity. Ragged training-history
eligibility and frozen experiment integration are now implemented and tested on
invented histories; v1 research guards continue rejecting unsupported cases.
See [docs/historical-eligibility.md](docs/historical-eligibility.md).

## Phase 5: choose stock sets inside each training window — implementation verified on synthetic data

After broader baselines, define the subset size `K`, objective, candidate method,
tie rules and search budget before comparison. Correlation screening,
clustering or a greedy risk-based method are candidates; the first implementation now uses the declared greedy mean-absolute-Pearson
method described below, without market-driven selection or tuning. Avoid exhaustive searches for the best historical outcome.

At each signal, determine eligible candidates from available information, select
the subset, estimate its covariance and optimize its weights. Expand the target
back to the declared asset order, including zero weights for excluded assets.
When the set changes, sell removed holdings at the normal execution date and
charge their costs. Selecting a subset within a complete fixed panel is
supported by the bundle format; dynamic eligibility still needs Phase 4's work.

Keep two decisions separate: expanding the candidate pool and restricting the
number of holdings. Minimizing fitted variance alone does not establish a need
for a smaller set. Evaluate the selection procedure against equal weighting and
minimum variance over the full eligible candidate universe on matched dates.
Log every tried method/configuration, including failures and disappointing runs.

Completion: selection, estimates and targets are unchanged by future-data
mutation; repeated runs are deterministic; membership changes reconcile through
the trade ledger; all comparisons include costs and declared universe limits.

Implemented checkpoint: `greedy_mean_absolute_pearson_v1` requires caller-declared
K and score budget, records every greedy candidate score, breaks exact ties by
stable ID and fits 252-return windows through each decision. It optimizes the
selected Ledoit–Wolf covariance and expands weights with zeros. Initial/true
month-end schedules query decision-known eligibility, export audited fixed-v1
bundles and reconcile changing sets through C++ at zero/10bps on synthetic panels.
Future-data mutation leaves earlier decisions unchanged. Absolute correlation is
an engineering choice, not proof of an optimal subset or superior performance.
The complete-panel v1 limit remains; real historical eligibility requires Phase 4.
See [stock selection](docs/stock-selection.md) and
[selection schedules](docs/selection-schedules.md).

## Phase 6: frozen evaluation and C++ parity — safeguards/parity verified; actual final evaluation deferred

Develop on earlier data, then freeze universe rules, selection, weights, costs,
code and metrics before a final holdout run. The existing reserved 2025 data
remains reserved; do not run it during discovery or method development. The
already inspected 2021–2024 results cannot be relabelled as an untouched test.
A new protocol must explicitly decide which holdout and data history support
its claims; do not assume current listings make a 2025 test unbiased.

The separate C++ replay vertical slice is now implemented and matches the
reference's complete ledgers and hand calculations on offline fixtures. Python
validates the complete research bundle/calendar, invokes the engine through a
versioned native request and reconciles every output field. See
[docs/cpp-replay.md](docs/cpp-replay.md). This does not execute a final holdout or
rerun the market comparison. Guarded C++ experiment orchestration is now implemented as `portfolio-lab
experiment`, with all source/audit/phase/accounting/held-safety checks required. Historical-source feasibility
and subset research remain separate gates.

Frozen-procedure groundwork is also implemented: explicit settings/metrics and
code/config/development artifacts are snapshotted and checked for drift; one
atomic whole-period claim gates final observation loading; partial periods and
configuration changes fail. The complete synthetic pipeline covers eligibility,
selection, freeze checks, native accounting and entering-held-asset guards.
No real 2025 claim was created or reserved observations accessed. Actual final
evaluation must wait for supported data, completed development and a frozen
procedure. See [docs/frozen-evaluation.md](docs/frozen-evaluation.md).

The normal offline command executes the frozen strategy × cost matrix, retaining
research inputs/audits, native outputs, full file hashes
and validated descriptive summaries. Saved results can be revalidated without
reopening a claim or invoking C++. Synthetic tests cover failed/partial matrices,
source/configuration drift, held exits, phase gates and repeated claims. This
includes matched all-eligible equal-weight and minimum-variance baselines when
explicitly declared, and rejects substituting another strategy or altered raw
panel even when local audits/native accounting are internally consistent. This
adds no market tuning or real holdout use. Complete fixed panels, return >-1 and
real historical-source/vendor-outcome gates remain. See
[docs/experiments.md](docs/experiments.md).

## Completion checks and open decisions

- Phases 1–3 discovery, frozen real pilot and broader baselines are verified.
- Classification/activity conventions, dates, ranking and bounded requests were
  declared and retained; unknown coverage and current-list bias remain explicit.
- Phase 3 protocol and 2024 panel are complete; reserved 2025 remains unused.
- Establish Phase 4 historical-source feasibility before retrospective eligibility.
- Keep baselines fixed; the first subset method is declared and synthetically
  verified, with no cap/K/market-outcome tuning or real holdout opening.
- Update `PROJECT_PLAN.md`, usage docs and verification evidence at each stage.
  Follow the repository's offline-test, no-silent-repair and accounting rules.

## Source references

- [Nasdaq Trader symbol directory](https://www.nasdaqtrader.com/trader.aspx?id=symbollookup):
  identifies its lookup information as current-trading-day information.
- [Nasdaq Trader directory definitions](https://www.nasdaqtrader.com/trader.aspx?id=symboldirdefs):
  documents the Nasdaq/other-exchange formats and their available flags.

These sources support discovery. They do not establish historical completeness,
ordinary-share classification for every record or permission to redistribute a
downloaded dataset. Verify those separately for the implementation and experiment.
