# Run input contract, version 1

This is the normative input contract implemented by
`portfolio_lab.run_bundle.load_run_bundle` and `write_run_bundle`. The implemented
[native replay boundary](replay-v1.md) uses a derived request after Python validates
this complete research contract. Invalid bundles raise `ValueError` with the
failed field, file or invariant. No weights, missing observations or diagnostics
are inferred or repaired. An existing writer destination raises `FileExistsError`.

## Layout and encoding

```text
manifest.json
returns.csv
targets.csv
estimates/YYYY-MM-DD.json   # Exactly one per signal, in chronological order
```

All files are UTF-8. JSON objects reject duplicate keys, unknown contract fields,
NaN and Infinity. JSON numbers are finite binary64-compatible real values;
booleans do not count as numbers. Arbitrary source `metadata` is finite JSON.
Singular covariance condition numbers use the JSON string `"infinite"`; this
exception applies only to the two condition-number fields in estimate records.

CSV has a required header, comma delimiter, decimal point, standard double-quote
escaping, no thousands separator and no index column. Writers use LF line endings
and 17 significant digits for round-trip binary64 values. Readers also accept
CRLF. Dates are exactly `YYYY-MM-DD`, timezone-free exchange session labels.
Asset IDs are nonempty unique strings without control characters; `session` is
reserved. CSV quoting supports IDs containing commas or quotes.

## Manifest

All fields below are required; additional fields require a new contract version.

| Field | Meaning and validation |
|---|---|
| `schema_version` | Integer `1`; reject unknown versions |
| `run_id` | Nonempty experiment identifier |
| `assets` | Nonempty ordered list of unique IDs; authoritative order everywhere |
| `currency` | Three uppercase letters; one currency for all exposures and fees |
| `calendar` | Installed exchange calendar identifier, e.g. `XNYS` |
| `valuation_start_session` | Initial close; all capital is cash here |
| `first_evaluation_session` | Immediately following exchange session |
| `last_evaluation_session` | Inclusive evaluation end, on/after first evaluation |
| `initial_capital` | Finite positive currency amount |
| `execution_lag_sessions` | Integer `1` |
| `cost_bps_per_side` | Finite number in `[0, 10000)`; 10 means 0.1% per purchase/sale |
| `cash_daily_return` | Number `0` in version 1 |
| `max_weight` | Finite target cap in `(0, 1]`; `N * cap >= 1` |
| `strategy` | `ledoit_wolf`, `sample`, `equal_weight` or `fixed` |
| `training_observations` | Integer `252` for scheduled strategies; `null` for fixed |
| `signal_rule` | `initial_then_exchange_month_end` for scheduled strategies; `explicit` for fixed |
| `returns_file` | Exactly `returns.csv` |
| `targets_file` | Exactly `targets.csv` |
| `estimates_files` | Ordered `estimates/<signal_session>.json` paths, one per signal |
| `provenance` | Source record described below |
| `software` | Software record described below |
| `experiment` | Universe and holdout record described below |
| `sha256` | Object mapping every returns/targets/estimate filename to its lowercase 64-hex digest; no omitted or extra entries |
| `configuration_sha256` | Digest of the canonical configuration described below |

Paths resolve against the manifest directory, independently of the process's
working directory. Only normalized relative POSIX paths are allowed: no absolute
paths, `..`, backslashes, or symlinks escaping the bundle. Unlisted files are not
consumed. The writer never overwrites any existing directory, even an incomplete
one. It validates all content first and writes the manifest last. A missing
manifest or missing referenced file is an incomplete run, not a usable bundle.

`configuration_sha256` hashes the manifest after removing `sha256` and
`configuration_sha256`. Canonical bytes are Python's `json.dumps` with
`sort_keys=True, indent=2, allow_nan=False` and default ASCII escaping, followed
by one LF, encoded as UTF-8. Configuration numbers retain their JSON int/float
distinction. The C++ reader can validate this digest against the saved canonical
bytes by following this serialization convention; input file digests always
refer to exact on-disk bytes. Neither digest authenticates a source.

### Provenance and experimental records

`provenance` contains exactly:

- `description`: nonempty source/convention description.
- `source_sha256`: nonempty object mapping source filenames or explicit labels to
  SHA-256 digests. Identify the full immutable snapshot, including training data.
- `metadata`: object containing original source metadata, date requests,
  adjustment convention and other source-specific information.

External sources are identified, not copied or fetched by the bundle API. Their
hashes cannot be checked without those source bytes. The caller must retain them
and provide truthful records. The API checks the format, not their authenticity.

`software` contains exactly `revision` (nonempty revision string),
`working_tree_dirty` (boolean), `source_sha256` and `lockfile_sha256` (digests).
Record the actual code used, including uncommitted edits, and define the source
hash recipe in source metadata. Compiler/build identity belongs to the
[native result contract](replay-v1.md), since no engine has run when inputs are written.

`experiment` contains exactly:

- `phase`: `demonstration`, `development` or `final_holdout`.
- `universe_policy`: nonempty statement of selection and accepted biases.
- `procedure_frozen`: boolean; required true for a final-holdout run.
- `holdout`: object with exactly `start_session`, `end_session` and `policy`.
  Policy is a nonempty explanation of reservation/tuning rules. Dates are ordered
  inclusive ISO boundaries. Both may be null only for a demonstration. Development
  evaluation must finish strictly before the holdout starts. Final-holdout
  evaluation must be inside the declared holdout.

These records make the protocol reviewable. They cannot prove that a person has
not inspected a holdout or changed a source before recording its hash.

## Returns and targets

`returns.csv` header is `session,<assets in manifest order>`. It contains exactly
one complete row per evaluation session, including both boundaries, in calendar
order. It excludes the initial valuation row and all training rows. Return at
session `d` is the decimal total return from the preceding close to close `d`.
Every value must be finite and greater than `-1`. No reordering, dropping,
forward filling or duplicate session is allowed. Adjusted dividends must not be
added again by replay.

`targets.csv` header is `signal_session,asset_id,target_weight`. Each signal has
one contiguous complete vector in manifest asset order, including zero weights.
Signals are strictly chronological, on exchange sessions, with initial deployment
at the valuation close. Every signal must execute at the next validated session
inside the evaluation range. Scheduled strategies additionally require exactly
the true exchange month ends whose next-session executions fit inside the run;
an initial month end is not duplicated. A truncated final month is not a month end.
Explicit fixed schedules may omit later rebalances, supporting tiny fixtures and
future buy-and-hold comparisons.

Targets must sum to one within absolute `1e-8`, and each must lie within
`[-1e-8, max_weight + 1e-8]`, matching the optimizer's numerical contract. Equal
weight targets must also equal `1/N` within that tolerance. Accepted numerical
residuals are preserved. Target caps do not constrain later realized holdings.

Execution dates are absent from targets CSV. Readers independently derive them
from the complete exchange calendar and check the dates in each estimate record.
No execution can be assumed from a truncated or missing return calendar.

## Per-signal estimates

Every estimate has exactly these fields:

| Field | Contents |
|---|---|
| `signal_session`, `execution_session` | ISO dates; must agree with targets and independently derived execution |
| `training_start_session` | First of exactly 252 consecutive exchange observations through the signal; null for fixed |
| `training_observations` | Matches the manifest |
| `covariance` | Selected estimator's daily asset-by-asset matrix in manifest order; null for equal/fixed |
| `condition_number` | Selected matrix's 2-norm diagnostic, >= 1 or `"infinite"`; null for equal/fixed |
| `shrinkage` | Finite Ledoit–Wolf coefficient in `[0, 1]`; null for other strategies |
| `optimizer` | Selected solver result below; null for equal/fixed |

The covariance is validated using the statistics API's symmetry/PSD tolerance,
without repair. Optimizer fields are exactly `daily_variance`, `solver_status`,
`solver_message`, `iterations`, `scaled_objective`, `objective_scale`,
`covariance_condition_number`, `budget_residual`, `lower_bound_violation` and
`upper_bound_violation`. Status must be integer zero, message nonempty and
iterations a nonnegative integer. Condition numbers in the two locations must
agree. Numeric objective, scale and residual diagnostics are recomputed against
the saved covariance/weights. Roundoff tolerance is relative `1e-8` plus an
absolute tolerance of `1e-10 * max(diagonal covariance)` for variance/scale,
or `1e-14` for dimensionless diagnostics. The solver is not rerun by loading a
bundle. A condition number is
recorded as a diagnostic, not used as an asset filter or proof of optimality.

## Replay boundary

The input APIs do not implement replay. The implemented C++ engine starts in cash,
applies existing holdings' returns before each close's trades, charges both buys and
sells using the self-financing equation in `PROJECT_PLAN.md` section 7, carries
drift between signals and avoids terminal liquidation. It consumes a
[validated native request](replay-v1.md), rejecting unsupported versions. Calendar,
strategy, estimator and research policy validation remain in Python.

The committed `tests/fixtures/tiny_accounting/` example supplies independent
hand-calculated accounting expectations. The tests-only Python reference now
matches those ledgers; see [docs/reference-replay.md](../docs/reference-replay.md)
for its API and numerical policy. C++ replay/output files and Python reconciliation
are now implemented and verified against that independent reference.
