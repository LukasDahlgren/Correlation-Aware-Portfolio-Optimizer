# Engine headers

`replay.hpp` defines explicit return panels, target vectors, configuration and
ledger values, plus `run_backtest`. The numerical implementation in
`cpp/src/replay.cpp` has no CLI, parsing, statistics or third-party dependencies.

It also defines `LifecyclePanel`, explicit nullable lifecycle observations,
settlement rows and `run_lifecycle_backtest`. V2 shares the numerical fee solver
but preserves its own declared cash/bankruptcy conventions. V1 callers and ledger
headers remain supported. See `contracts/lifecycle-replay-v2.md`.

`replay_io.hpp` exposes the native file adapter separately. Python owns full
research/calendar validation; see `contracts/replay-v1.md` and `docs/cpp-replay.md`.
