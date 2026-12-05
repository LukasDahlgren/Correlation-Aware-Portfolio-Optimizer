# Native replay tests

`replay_tests.cpp` exercises the pure C++ numerical API with hand-calculated
entry delay, drift, changing holdings, fee accounting and invalid inputs.
Run through CTest after building the root CMake project.

The typed lifecycle cases also cover first listings, explicit suspended marks,
blocked suspended trades, net settlement payouts/losses, unheld event rows,
large-capital fee-bearing bankruptcy, cancelled targets and retained budget cash.
`tests/integration/test_lifecycle_replay.py` checks all four v2 ledgers against
the independent Python oracle and exercises raw native validation/tampering.

`tests/integration/test_cpp_replay.py` additionally compiles/runs the engine,
compares complete ledgers with the independent Python reference, and tests
native parsing, output validation and process failures. It also accepts an
existing sanitizer binary via PORTFOLIO_SIM. See `docs/cpp-replay.md`.
