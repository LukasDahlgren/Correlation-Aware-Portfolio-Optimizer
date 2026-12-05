# Python–C++ file contracts

[run-bundle-v1.md](run-bundle-v1.md) defines the research manifest, CSV and
per-signal diagnostic contract. Python writing/loading and complete validation
live in `portfolio_lab.run_bundle`; see [usage](../docs/run-bundles.md).

[replay-v1.md](replay-v1.md) defines the implemented native replay request and
result/status contract. Python validates the research bundle and generates the
request; C++ checks its numerical inputs/hashes and replays it. Python then
verifies the complete ledgers. See [usage](../docs/cpp-replay.md).

[historical-eligibility-v1.md](historical-eligibility-v1.md) defines the implemented
stable-ID, known-at/effective event model and held-position safety policy. Real
historical sources and research integration of terminal accounting remain gates.

[lifecycle-replay-v2.md](lifecycle-replay-v2.md) defines explicit prelisting,
suspension valuation, terminal cash payouts/losses and absorbing bankruptcy.
Python validates the separate lifecycle bundle, C++ replays it and Python checks
all four ledgers. V1 research experiments remain complete-panel workflows. See
[usage](../docs/lifecycle-replay.md).

Frozen procedure/claim fields and usage are documented in
[the frozen-evaluation guide](../docs/frozen-evaluation.md); selection export
uses fixed replay-v1 targets with separately retained research audits.

[lifecycle-research-v1.md](lifecycle-research-v1.md) defines ragged training history,
as-of history eligibility, audited native-v2 export and explicit accounting/history
freeze policies. The normal experiment command supports this through a schema-2
request and schema-3 freeze/result. See
[lifecycle experiments](../docs/lifecycle-experiments.md).
