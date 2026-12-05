# Offline C++ replay

The native engine is now available beneath a Python validation/invocation layer.
It implements holdings, drift, delayed target execution and self-financing costs.
It does not choose stocks, estimate statistics, optimize weights or download data.

The separate [lifecycle v2 interface](lifecycle-replay.md) adds explicit listing,
suspension marks, terminal cash payouts/losses and absorbing bankruptcy through
the same `replay` command. The v1 research workflow described below keeps its
original input requirements and ledger headers.

## Build and run

```bash
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build
ctest --test-dir build --output-on-failure

uv run portfolio-lab replay \
  --bundle tests/fixtures/tiny_accounting/input \
  --engine build/portfolio_sim \
  --output runs/cpp-tiny-accounting-v2
```

The output must be new. This single command validates and snapshots the full
bundle, generates a native request, runs C++, then validates all output ledgers.
It never substitutes a Python simulator. It is suitable for deterministic offline
fixtures before any new market experiment. The default process timeout is 60
seconds; `--timeout` changes it explicitly.

```python
from pathlib import Path
from portfolio_lab.replay import load_cpp_result, run_cpp

result = load_cpp_result(Path("runs/cpp-tiny-accounting-v2"))
print(result.equity)
print(result.holdings)
print(result.trades)
# For another run, use a new output directory:
# result = run_cpp(bundle_path, executable=Path("build/portfolio_sim"), output=new_path)
```

All three result tables retain every asset/session, including zeros. Read loaded
DataFrames as immutable records. Full accounting failures and nonzero process
exits are errors; loading also rejects a prior failure.json, partial status,
checksum drift, missing dates/assets/trades, invalid target matching and failed
cash/fee/equity reconciliation.

## Interface responsibilities

Python owns complete research-bundle, exchange-calendar, estimator and experiment
policy validation. The C++ numerical library has explicit typed values and no
CLI, file parsing or statistical dependencies. Its separate file adapter consumes
a versioned replay request with the validated calendar session list and original
CSV bytes, verifies hashes, checks dimensions/numbers/order and derives each
execution from its signal's next session.

This explicitly refines the earlier direct-manifest design: native code does
not claim to validate research calendars or diagnostics independently. Direct
`portfolio_sim --request ... --output ...` is a lower-level interface; the
Python front door establishes the full research contract. See
[contracts/replay-v1.md](../contracts/replay-v1.md) for every request/status field,
file limit, numerical tolerance and failure rule. The original
[run bundle contract](../contracts/run-bundle-v1.md) is unchanged.

Native output records engine source/build/compiler identity; invocation records
executable identity. Raw input snapshots, requests, invocation logs and ledgers
remain together. Existing destinations are never overwritten.

The adapter vendors pinned JSON for Modern C++ 3.12.0 and PicoSHA2 v1.0.1 headers,
with original MIT licenses and checksums in `cpp/third_party/`. This avoids a
custom JSON/hash implementation and network/system dependency installation at
build time. The numerical library itself uses only standard C++17.

## Verification

```bash
uv run pytest tests/integration/test_cpp_replay.py

cmake -S . -B build-sanitized -DCMAKE_BUILD_TYPE=Debug -DPORTFOLIO_SANITIZERS=ON
cmake --build build-sanitized
ctest --test-dir build-sanitized --output-on-failure
PORTFOLIO_SIM=build-sanitized/portfolio_sim uv run pytest tests/integration/test_cpp_replay.py
```

The Python integration tests build a fresh Release engine offline by default.
Set `PORTFOLIO_SIM` to test an existing or sanitizer binary. Address/undefined
sanitizers require a supported Clang/GCC toolchain. Tests compare every ledger
field against hand calculations and the independent Python reference, with
seeded 1/5/20-asset cases, all three scheduled strategies over 30 assets and four
signals, currency scales, zero/high costs, changing holdings, accepted residuals,
future-return isolation, UTF-8/quoted IDs and CRLF input.

Failure tests cover native hashes/schema/duplicate keys, incomplete vectors,
nonfinite returns or weights, invalid schedules, failed accounting, missing or
tampered outputs, timeout/no fallback and existing destinations. CTest exercises
the pure C++ accounting API and CLI version. The normalized bisection fee solver
is independent of the Python oracle's Brent implementation.

No performance tuning, new market acquisition, subset search or holdout use is
part of this implementation. Historical membership/delisting support remains
separate work, and live execution/integer shares are outside this engine.


## Verified implementation checkpoint (2026-10-21)

The full Python suite passes 552 tests; the native integration subset passes
41 tests against both Release and sanitizer binaries. Both CTest suites pass,
alongside Ruff and diff checks. The documented local fixture output is
`runs/cpp-tiny-accounting-v2/`; loading it reproduces every independent reference
ledger field within the declared tolerances. Build/invocation/source identities
and exact file checksums are retained there. No market runs or holdout data were
used for this implementation checkpoint.

The next groundwork task is reusable offline experiment orchestration: compose
schedule generation, bundle export, native invocation and validated summaries
for matched strategy/cost configurations, tested first on synthetic inputs.
Historical eligibility and performance tuning remain separate work.
