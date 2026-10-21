# Engine headers

`replay.hpp` defines explicit return panels, target vectors, configuration and
ledger values, plus `run_backtest`. The numerical implementation in
`cpp/src/replay.cpp` has no CLI, parsing, statistics or third-party dependencies.

`replay_io.hpp` exposes the native file adapter separately. Python owns full
research/calendar validation; see `contracts/replay-v1.md` and `docs/cpp-replay.md`.
