# Python–C++ file contracts

[run-bundle-v1.md](run-bundle-v1.md) defines the research manifest, CSV and
per-signal diagnostic contract. Python writing/loading and complete validation
live in `portfolio_lab.run_bundle`; see [usage](../docs/run-bundles.md).

[replay-v1.md](replay-v1.md) defines the implemented native replay request and
result/status contract. Python validates the research bundle and generates the
request; C++ checks its numerical inputs/hashes and replays it. Python then
verifies the complete ledgers. See [usage](../docs/cpp-replay.md).
