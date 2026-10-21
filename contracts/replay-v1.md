# Native replay request and result contracts, version 1

The research bundle remains [run-bundle-v1](run-bundle-v1.md). A new, deliberately
smaller **native replay request** is the execution boundary. This is an explicit
refinement of the earlier plan's direct C++ research-manifest reader: Python
validates the complete bundle, exchange calendar, schedule/holdout rules and
estimator diagnostics; C++ consumes the resulting dated schedule. It does not
reimplement exchange calendars or covariance validation. The raw executable's
request interface alone cannot establish those research/calendar guarantees.
Use `portfolio-lab replay` or `portfolio_lab.replay.run_cpp` for that full boundary.

## Workspace

```text
NEW_OUTPUT/
  bundle/                 # Complete copied research bundle, verified again
  input/
    replay-request.json   # Native manifest
    bundle-manifest.json  # Exact original manifest bytes, for identity
    returns.csv           # Exact research bundle CSV bytes
    targets.csv           # Exact research bundle CSV bytes
  invocation.json         # Executable path/hash, request hash, timeout, returncode
  stdout.txt
  stderr.txt
  failure.json            # Only on orchestration, native or validation failure
  results/
    status.json
    equity.csv
    holdings.csv
    trades.csv
```

Python validates before creating the workspace, refuses any existing destination,
snapshots all inputs and verifies the copy before native execution. A copy failure
can leave an incomplete workspace, never a successful result. C++ independently
refuses any existing result directory, including incomplete ones. No source
bundle or earlier result is overwritten. Missing files/status, failed processes,
timeouts and partial outputs cannot become success or trigger a Python replay
fallback. Copy/invocation failures require a new destination for another attempt.

## Native request

`replay-request.json` contains exactly:

| Field | Contents |
|---|---|
| `schema_version` | Integer 1 (not boolean) |
| `kind` | `portfolio-replay-request` |
| `run_id` | Original nonempty research run ID |
| `assets` | Exact ordered unique asset IDs |
| `sessions` | Ordered ISO dates: initial valuation followed by every evaluation session |
| `calendar` | Nonempty calendar identifier, validated in Python |
| `initial_capital` | Finite positive currency amount |
| `cost_bps_per_side` | Finite number in [0, 10000) |
| `max_weight` | Finite feasible target cap in (0, 1] |
| `source_manifest_sha256` | Exact original research manifest digest |
| `source_configuration_sha256` | Original validated research configuration digest |
| `sha256` | Exactly returns.csv, targets.csv and bundle-manifest.json digests |

All digests are lowercase 64-hex SHA-256 of exact bytes. The copied original
manifest is hashed by C++, not interpreted as a second replay configuration.
Unknown fields, duplicate JSON keys, unsupported versions, booleans as numbers,
nonfinite numbers, invalid Gregorian dates, duplicate/out-of-order sessions,
missing/extra return rows, asset order mismatches and malformed target vectors
fail. Each consumed input file is limited to 64 MiB and must resolve inside the
request directory; only the three fixed filenames above are consumed. Paths are
resolved relative to the request, independently of the working directory.

Python also limits each loaded replay file, including output ledgers, to 64 MiB.
Larger workloads require an explicit contract/implementation change.

CSV retains the research contract: LF or CRLF, comma delimiter, standard double
quote escaping, locale-independent finite decimal numbers, exact ordered IDs.
Control characters and embedded newlines in IDs are forbidden. Returns must be
finite and greater than -1. Initial deployment is mandatory. Each full target
vector has a signal index in the supplied session sequence; execution is derived
as the immediately following session and must fit within evaluation. Signals
must be chronological. Weight bounds and budget tolerances are absolute 1e-8;
weights are never normalized, clipped or completed with inferred zeros.

The session list is verified against the actual exchange calendar and monthly
schedule by Python's complete bundle loader. C++ verifies consistency with that
list, not the truth of a caller-supplied holiday calendar. Neither hashes nor
validation authenticate a provider or establish point-in-time research evidence.

## Result status

`status.json` contains exactly:

| Field | Contents |
|---|---|
| `schema_version`, `kind` | Integer 1, `portfolio-replay-result` |
| `success` | Boolean; only true after all ledgers are closed successfully |
| `error`, `error_code` | Both null on success; message and input_validation/accounting/output_io on failure |
| `processed_sessions` | Full evaluation count on success; 0 on failed all-or-nothing replay |
| `request_sha256` | Exact native request digest, or null if unreadable |
| `run_id`, `source_manifest_sha256` | Request identities, or null before valid parsing |
| `sha256` | Exactly the three output ledger digests on success; empty on failure |
| `engine_version` | Built project version |
| `compiler` | CMake compiler ID and version |
| `build_type` | CMake build configuration (use the documented Release/Debug builds) |
| `engine_source_sha256` | Build-time source inventory digest |

The engine inventory is sorted relative source path + colon + file SHA-256 + LF,
covering cpp/src, cpp/include, cpp/third_party and CMakeLists.txt. CMake tracks
these inputs and regenerates the compiled digest when they change. The Python
invocation also records the exact executable SHA-256. Hashes identify bytes,
not reproducible compilation across toolchains.

An existing/uncreatable output directory cannot receive a failure status; the
process exits nonzero and reports stderr. Once a new output is created, errors
produce failed status when filesystem writes remain possible. Partial files may
remain after I/O failures; success status is written last. Failed orchestration
is retained in failure.json and is always rejected on subsequent loading.

## Ledgers and numerical policy

Headers and ordering match the independent hand-calculated fixture:

- equity.csv: session,equity_before_trades,costs,equity_after_trades,
  net_daily_return,gross_traded_notional,cash
- holdings.csv: session,asset_id,exposure,weight
- trades.csv: signal_session,execution_session,asset_id,pre_exposure,
  post_exposure,signed_traded_notional,allocated_cost

Equity has one row per evaluation date. Holdings have all assets in authoritative
order every day, including zero exposure. Trades have all assets at each scheduled
execution, including zero trades. Numbers use classic locale and 17 significant
digits. Initial capital is recorded in the input separately from daily equity;
no initial valuation row or terminal liquidation is inserted.

C++ starts in cash, applies returns to old holdings, executes next-session-close
targets, charges proportional fees on both buys and sells, and carries exposures
and cash continuously. The normalized self-financing equation is:

```text
z + c * sum(abs(w_i*z - h_i/E_before)) - 1 = 0
```

Bisection uses [0,1], absolute fraction interval tolerance 1e-14 and at most 100
iterations. Actual trades/fees/cash are independently reconciled after solving.
Nonoverlapping partial sums preserve cash cancellation residuals. The root is
never replaced with zero-cost assumptions and cash is never clipped to zero.
Nonfinite/nonpositive equity, insolvency or failed reconciliation aborts the run
with its session. No daily target reset, capital reset or separate dividends.

Internal currency equalities use `1e-8 + 1e-10*max(abs(actual),abs(expected))`.
Accepted negative balance roundoff is separately bounded by
`1e-8 + 1e-8*current_equity`; realized target/weight checks use absolute 1e-8.
These match the reference policies; targets and residual cash remain explicit.
Cross-engine parity uses the same currency/weight tolerances and absolute 1e-12
for net returns. Because different valid fee roots can leave different near-zero
cash residuals at large capital, cross-engine **cash only** allows an additional
`2e-14 * max(pretrade_equity)` (the two normalized root tolerances). Internal
cash reconciliation is not relaxed. No ledger values are repaired for parity.

Python reloads the complete research snapshot, verifies native request identity,
checks zero process exit, status and output hashes, exact row order/counts, and
reconciles every daily return, exposure transition, trade, fee, cash and target
weight algebraically. It does not invoke the Python reference in production.
